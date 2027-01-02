"""The assistant speaks first: what is worth telling the owner now (plan step 7, 12.1).

Between one morning briefing and the next, nothing looked at the businesses:
a drop of the traffic, a goal left behind, a write waiting an hour for the
owner or a CEO gone quiet were only seen by opening the app. The heartbeat
(a system job, every 15 minutes) looks for them and keeps what is new.

Three rules shape it:

**Only what is new, and each thing once.** Every candidate has a stable key
(the anomaly of a business on its day, a goal in its week, a write by its id,
an event by its start). A key already kept is never told again: a second
beat with nothing new says nothing.

**The night waits for the morning.** Between 22:00 and 08:00 (the owner's
clock) what is not urgent is kept and told at the first beat after 08:00. A
write waiting for the owner and an event about to start are urgent: they do
not wait.

**Unattended work that needs the owner is told.** A task of a goal that ran by
itself and now waits for the owner's approval, or failed, is told once; work
that was simply done is left to the morning briefing.

**It decides, it does not send.** ``beat`` returns what is to be told now and
marks it told; the app shows it. Sending it to a chat channel is a separate
step (12.2) that waits for the owner's choice of channel.
"""
from __future__ import annotations

import datetime as dt
import logging
import time

from . import db

log = logging.getLogger(__name__)

# How long a write may wait for the owner before the assistant says so.
WRITE_WAIT = 10 * 60
# How far ahead an event is announced.
EVENT_AHEAD = 30 * 60
# The night of the owner: from QUIET_FROM to QUIET_TO, only urgent things.
QUIET_FROM = 22
QUIET_TO = 8
# The kinds that do not wait for the morning.
URGENT_KINDS = ("write", "event")
# What the work of a goal came to that the owner must hear before the next
# morning, and how far back it is looked for. Done work is the briefing's.
GOAL_WORK_STATUSES = ("needs_approval", "error")
GOAL_WORK_SINCE = 2 * 86400
# The anomalies that are not about a business: checks that failed, and the
# total of every business together (each business has its own).
_SKIPPED_PROJECTS = ("", "all", "—")

_WORDS = {
    "en": {
        "goal_behind": "{business}: {label} is at {current} of {target}, behind, and nobody is working on it.",
        "dormant": "{business}: its CEO has done nothing for {days} days.",
        "dormant_named": "{business}: its CEO, {ceo}, has done nothing for {days} days.",
        "write_waits": "A write waits for your confirmation since {time}: {summary}",
        "write_waits_by": "A write of {who} waits for your confirmation since {time}: {summary}",
        "event_soon": "In {minutes} min: {title}",
        "goal_work_needs_approval": "{business}: the work of a goal waits for your approval: {title}",
        "goal_work_error": "{business}: a task of a goal failed: {title}",
    },
    "es": {
        "goal_behind": "{business}: {label} va por {current} de {target}, por detrás, y nadie trabaja en ello.",
        "dormant": "{business}: su director lleva {days} días sin hacer nada.",
        "dormant_named": "{business}: su director, {ceo}, lleva {days} días sin hacer nada.",
        "write_waits": "Una escritura espera tu confirmación desde las {time}: {summary}",
        "write_waits_by": "Una escritura de {who} espera tu confirmación desde las {time}: {summary}",
        "event_soon": "En {minutes} min: {title}",
        "goal_work_needs_approval": "{business}: un trabajo de un objetivo espera tu aprobación: {title}",
        "goal_work_error": "{business}: falló una tarea de un objetivo: {title}",
    },
}


def _words() -> dict[str, str]:
    """The words of the nudges, in the language of the person."""
    from . import i18n

    try:
        return _WORDS[i18n.current_locale()]
    except Exception:
        return _WORDS["en"]


def _local(ts: int) -> dt.datetime:
    """The owner's clock at ``ts``."""
    return dt.datetime.fromtimestamp(ts)


def quiet(ts: int) -> bool:
    """Whether ``ts`` is in the owner's night."""
    hour = _local(ts).hour
    return hour >= QUIET_FROM or hour < QUIET_TO


def _anomalies(ts: int) -> list[dict]:
    from .indexers import anomalies

    out = []
    for a in anomalies.detect_recent_anomalies().get("anomalies") or []:
        if a.get("severity") == "info":
            continue
        project = str(a.get("project") or "")
        if a.get("kind") == "url_health":
            key = "url:" + str(a.get("url") or a.get("name") or "") + ":" + _local(ts).date().isoformat()
        elif project in _SKIPPED_PROJECTS:
            continue
        else:
            key = "anomaly:" + project + ":" + str(a.get("kind") or "") + ":" + str(a.get("date") or "")
        out.append({"key": key, "kind": "anomaly", "project_key": project or None,
                    "text": str(a.get("message") or "")})
    return out


def _portfolio(ts: int) -> list[dict]:
    from . import boardroom, business_goals

    w = _words()
    year, week, _ = _local(ts).isocalendar()
    out = []
    for row in boardroom.portfolio().get("projects") or []:
        key = str(row.get("key") or "")
        name = str(row.get("name") or key)
        for goal in row.get("goals") or []:
            if goal.get("status") != "behind" or goal.get("tasks"):
                continue
            metric = str(goal.get("metric"))
            out.append({
                "key": f"goal:{key}:{metric}:{year}-W{week:02d}", "kind": "goal", "project_key": key,
                "text": w["goal_behind"].format(
                    business=name, label=goal.get("label") or metric,
                    current=business_goals.shown(metric, goal.get("current")),
                    target=business_goals.shown(metric, goal.get("target"))),
            })
        ceo = row.get("ceo") or {}
        if ceo.get("status") == "dormant":
            last = max(int(ceo.get("last_active_at") or 0), int(ceo.get("last_msg_at") or 0))
            ceo_name = str(ceo.get("name") or "").strip()
            # A CEO named after its business ("Acme Shop CEO") says nothing the
            # business does not: its name is left out rather than read twice.
            named = bool(ceo_name) and ceo_name.casefold() != "ceo" \
                and name.casefold() not in ceo_name.casefold()
            out.append({
                "key": f"dormant:{ceo.get('id')}:{_local(last).date().isoformat()}", "kind": "dormant",
                "project_key": key,
                "text": w["dormant_named" if named else "dormant"].format(
                    business=name, ceo=ceo_name, days=max(1, (ts - last) // 86400)),
            })
    return out


def _writes(ts: int) -> list[dict]:
    from . import connector_actions

    w = _words()
    out = []
    for a in connector_actions.list_actions("pending", now=ts):
        created = int(a.get("created_at") or ts)
        if ts - created < WRITE_WAIT:
            continue
        who = a.get("seat_name")
        if who and a.get("seat_role"):
            who = f"{who} ({a['seat_role']})"
        at = _local(created).strftime("%H:%M")
        summary = str(a.get("summary") or "")
        text = (w["write_waits_by"].format(who=who, time=at, summary=summary) if who
                else w["write_waits"].format(time=at, summary=summary))
        out.append({"key": f"write:{a['id']}", "kind": "write", "project_key": None, "text": text})
    return out


def _events(ts: int) -> list[dict]:
    w = _words()
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT uid, title, starts_at FROM calendar_events"
            " WHERE all_day = 0 AND starts_at > ? AND starts_at <= ? ORDER BY starts_at",
            (ts, ts + EVENT_AHEAD),
        ).fetchall()
    return [{"key": f"event:{r['uid']}:{int(r['starts_at'])}", "kind": "event", "project_key": None,
             "text": w["event_soon"].format(minutes=max(1, (int(r["starts_at"]) - ts) // 60),
                                            title=r["title"] or "")} for r in rows]


def _goal_work(ts: int) -> list[dict]:
    """The tasks of the goals that wait for the owner's approval or failed, each status once."""
    from . import business_goals, projects

    w = _words()
    out = []
    for t in business_goals.finished_since(ts - GOAL_WORK_SINCE):
        status = str(t.get("status") or "")
        if status not in GOAL_WORK_STATUSES:
            continue
        key = str(t.get("project_key") or "")
        found = projects.find_project(key)
        out.append({"key": f"goal_task:{t['task_id']}:{status}", "kind": "goal_work",
                    "project_key": key or None,
                    "text": w["goal_work_" + status].format(business=found.name if found else key,
                                                            title=t.get("title") or "")})
    return out


def collect(now: float | None = None) -> list[dict]:
    """Everything worth telling the owner at ``now``, new or not.

    A source that cannot be read is skipped (and logged): one broken source
    does not silence the others.
    """
    ts = int(time.time() if now is None else now)
    out: list[dict] = []
    for name, source in (("anomalies", lambda: _anomalies(ts)), ("portfolio", lambda: _portfolio(ts)),
                         ("writes", lambda: _writes(ts)), ("events", lambda: _events(ts)),
                         ("goal work", lambda: _goal_work(ts))):
        try:
            out.extend(source())
        except Exception:
            log.warning("the heartbeat could not read %s", name, exc_info=True)
    for n in out:
        n["urgent"] = n["kind"] in URGENT_KINDS
    return out


def _view(row: dict) -> dict:
    return {"id": int(row["id"]), "key": row["key"], "kind": row["kind"], "project_key": row["project_key"],
            "text": row["text"], "urgent": bool(row["urgent"]), "created_at": int(row["created_at"]),
            "told_at": int(row["told_at"]) if row["told_at"] is not None else None}


def beat(now: float | None = None) -> list[dict]:
    """One heartbeat: keep what is new, and return what is to be told now.

    What is returned is marked told and never returned again. At night only
    the urgent things are returned; the rest waits for the first beat of the
    morning.
    """
    ts = int(time.time() if now is None else now)
    found = collect(ts)
    with db.get_connection() as conn:
        for n in found:
            conn.execute(
                "INSERT OR IGNORE INTO nudges (key, kind, project_key, text, urgent, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (n["key"], n["kind"], n["project_key"], n["text"], 1 if n["urgent"] else 0, ts),
            )
        sql = "SELECT * FROM nudges WHERE told_at IS NULL"
        if quiet(ts):
            sql += " AND urgent = 1"
        rows = [dict(r) for r in conn.execute(sql + " ORDER BY urgent DESC, id").fetchall()]
        conn.executemany("UPDATE nudges SET told_at = ? WHERE id = ?", [(ts, r["id"]) for r in rows])
        conn.commit()
    return [_view(r | {"told_at": ts}) for r in rows]


def recent(limit: int = 20) -> list[dict]:
    """The last nudges told, newest first."""
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM nudges WHERE told_at IS NOT NULL ORDER BY told_at DESC, id DESC LIMIT ?",
            (max(1, min(int(limit), 100)),),
        ).fetchall()
    return [_view(dict(r)) for r in rows]

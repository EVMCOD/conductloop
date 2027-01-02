"""Morning briefing.

Two things live here, and they do not cost a single call to a model:

* ``compose()`` / ``deliver()`` — the written brief: open TODOs, recent
  decisions, anomalies, the goals of each business and what their work came
  to, open captures and today's agenda, delivered to the
  Obsidian daily note (and, if configured, chat channels). Wire it to a
  schedule (launchd / cron / the app scheduler) to get it every morning.
* ``build_daily_briefing()`` — the numbers of the day, read from the local
  database: the sessions that are up, the leads of the pipeline and the
  lessons that wait for a review. It is what the API
  ``/api/briefing/daily`` answers and what the page of the workflows shows
  at the top.

    from . import briefing
    briefing.deliver()          # compose + write to <vault>/daily/YYYY-MM-DD.md
    briefing.build_daily_briefing()   # the counts, as a dict

The note lands in the person's own vault and the panel shows it, so it is
written in the language the person chose — not in ours.

CLI: `ops briefing`.
"""
from __future__ import annotations

import email.utils
import logging
import sqlite3
import time
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from datetime import time as dtime
from typing import Any

from . import db

log = logging.getLogger("conductloop.briefing")

# The part of the marker that does not change with the language. It is what
# finds the previous block of the day, so somebody who switches language gets
# their note replaced instead of ending up with two briefings in it.
_MARKER = "## 🌅 ConductLoop"

# The words of the briefing, in the language the person chose.
_WORDS: dict[str, dict[str, str]] = {
    "en": {
        "title": "Briefing",
        "todos": "Open TODOs",
        "tasks": "Your open tasks",
        "due_today": "Due today",
        "overdue": "Overdue ({n})",
        "mail": "Mail waiting for you ({n})",
        "mail_noise": "+{n} newsletters and notifications left out",
        "mail_failed": "Mail could not be read: {reason}",
        "urgent": "urgent",
        "client": "client",
        "invoice": "invoice",
        "captures": "Inbox to triage",
        "decisions": "Recent decisions",
        "anomalies": "⚠️ Anomalies ({n})",
        "agenda": "Today's agenda",
        "goals": "Your goals",
        "goal": "{business} — {label}: {current} of {target} ({status})",
        "goal_met": "met",
        "goal_behind": "behind",
        "goal_no_data": "no data",
        "goal_done": "Done since yesterday: {title}",
        "goal_needs_approval": "Waiting for you: {title}",
        "goal_error": "Failed: {title}",
        "metric_revenue_7d": "Revenue, last 7 days",
        "metric_sessions_7d": "Sessions, last 7 days",
        "generated": "Generated {ts}",
    },
    "es": {
        "title": "Resumen",
        "todos": "TODOs abiertos",
        "tasks": "Tus tareas abiertas",
        "due_today": "Vence hoy",
        "overdue": "Atrasadas ({n})",
        "mail": "Correo que te espera ({n})",
        "mail_noise": "+{n} boletines y avisos fuera",
        "mail_failed": "No se pudo leer el correo: {reason}",
        "urgent": "urgente",
        "client": "cliente",
        "invoice": "factura",
        "captures": "Bandeja por revisar",
        "decisions": "Decisiones recientes",
        "anomalies": "⚠️ Anomalías ({n})",
        "agenda": "Agenda de hoy",
        "goals": "Tus objetivos",
        "goal": "{business} — {label}: {current} de {target} ({status})",
        "goal_met": "cumplido",
        "goal_behind": "por detrás",
        "goal_no_data": "sin datos",
        "goal_done": "Hecho desde ayer: {title}",
        "goal_needs_approval": "Te espera: {title}",
        "goal_error": "Falló: {title}",
        "metric_revenue_7d": "Ingresos, últimos 7 días",
        "metric_sessions_7d": "Sesiones, últimos 7 días",
        "generated": "Generado {ts}",
    },
}


def _words() -> dict[str, str]:
    """The words of the briefing, in the language of the person."""
    from . import i18n

    try:
        return _WORDS[i18n.current_locale()]
    except Exception:
        return _WORDS["en"]


def _section(title: str, fn) -> str:
    try:
        return fn()
    except Exception as e:
        log.debug("briefing section %s failed: %s", title, e)
        return ""


def compose(today: date | None = None) -> str:
    today = today or date.today()
    w = _words()
    lines = [f"{_MARKER} {w['title']} — {today.isoformat()}", ""]

    def _todos():
        s = db.todo_summary()
        return f"- **{w['todos']}:** {s.get('open', s.get('total', 0))}"

    def _open_tasks() -> list[dict]:
        with db.get_connection() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT content, priority, due_date FROM user_todos WHERE status = 'open' "
                "ORDER BY priority DESC, id").fetchall()]

    start_of_today = int(datetime.combine(today, dtime.min).astimezone().timestamp())
    start_of_tomorrow = int(datetime.combine(today + timedelta(days=1), dtime.min).astimezone().timestamp())

    def _tasks():
        n = len(_open_tasks())
        return f"- **{w['tasks']}:** {n}" if n else ""

    def _due_today():
        due = [t for t in _open_tasks()
               if t["due_date"] is not None and start_of_today <= t["due_date"] < start_of_tomorrow]
        if not due:
            return ""
        out = [f"- **{w['due_today']}:**"]
        out += [f"  - {t['content']}" for t in due[:5]]
        return "\n".join(out)

    def _overdue():
        late = [t for t in _open_tasks()
                if t["due_date"] is not None and t["due_date"] < start_of_today]
        if not late:
            return ""
        out = [f"- **{w['overdue'].format(n=len(late))}:**"]
        out += [f"  - {t['content']}" for t in late[:5]]
        return "\n".join(out)

    def _mail():
        from . import email_inbox
        if not email_inbox.is_configured():
            return ""
        result = email_inbox.fetch_inbox(email_inbox.MAX_LIMIT)
        if not result.get("ok"):
            return f"- **{w['mail_failed'].format(reason=result.get('message') or result.get('error'))}**"
        order = (email_inbox.URGENT, email_inbox.CLIENT, email_inbox.INVOICE)
        messages = [m for m in result.get("messages") or [] if m.get("category") in order]
        if not messages:
            return ""
        messages.sort(key=lambda m: order.index(m["category"]))
        out = [f"- **{w['mail'].format(n=len(messages))}:**"]
        for m in messages[:5]:
            name, address = email.utils.parseaddr(str(m.get("from") or ""))
            out.append(f"  - [{w[m['category']]}] {m.get('subject')} — {name or address}")
        noise = (result.get("counts") or {}).get(email_inbox.NOISE, 0)
        if noise:
            out.append(f"  - _{w['mail_noise'].format(n=noise)}_")
        return "\n".join(out)

    def _captures():
        from . import capture
        st = capture.stats()
        return f"- **{w['captures']}:** {st['open']}" if st["open"] else ""

    def _decisions():
        recent = db.list_decisions(limit=3)
        if not recent:
            return ""
        out = [f"- **{w['decisions']}:**"]
        out += [f"  - {d.get('title')}" for d in recent]
        return "\n".join(out)

    def _anomalies():
        from .indexers import anomalies as anom
        a = anom.detect_recent_anomalies()
        hi = [x for x in a.get("anomalies", []) if x.get("severity") in ("high", "medium")]
        if not hi:
            return ""
        out = [f"- **{w['anomalies'].format(n=len(hi))}:**"]
        out += [f"  - {x.get('message', x.get('kind'))}" for x in hi[:5]]
        return "\n".join(out)

    def _goals():
        # Where each goal of each business stands, and what its work came to
        # since yesterday: done, waiting for the owner, or failed (plan step 5).
        from . import business_goals, projects
        keys = sorted({str(g["project_key"]) for g in business_goals.list_goals()})
        if not keys:
            return ""
        out = [f"- **{w['goals']}:**"]
        for key in keys:
            found = projects.find_project(key)
            name = found.name if found else key
            for g in business_goals.progress(key):
                metric = g["metric"]
                current = "—" if g["current"] is None else business_goals.shown(metric, g["current"])
                out.append("  - " + w["goal"].format(
                    business=name, label=w.get("metric_" + metric, g["label"]), current=current,
                    target=business_goals.shown(metric, g["target"]), status=w["goal_" + g["status"]]))
        for t in business_goals.finished_since(start_of_today - 86400)[:5]:
            out.append("  - " + w["goal_" + t["status"]].format(title=t["title"]))
        return "\n".join(out)

    def _agenda():
        from . import calendar_sync
        items = calendar_sync.agenda(today)
        if not items:
            return ""
        out = [f"- **{w['agenda']}:**"]
        out += [f"  - {i['time']} {i['title']}" if i.get("time") else f"  - {i['title']}" for i in items]
        return "\n".join(out)

    for title, fn in [("due_today", _due_today), ("overdue", _overdue), ("mail", _mail), ("tasks", _tasks),
                      ("todos", _todos), ("agenda", _agenda), ("anomalies", _anomalies),
                      ("goals", _goals), ("decisions", _decisions), ("captures", _captures)]:
        s = _section(title, fn)
        if s:
            lines.append(s)
    lines.append("")
    lines.append(f"_{w['generated'].format(ts=datetime.now().isoformat(timespec='minutes'))}_")
    return "\n".join(lines)


def to_daily_note(today: date | None = None) -> dict:
    """Write the briefing into <vault>/daily/YYYY-MM-DD.md, replacing any prior
    briefing block for the day (idempotent)."""
    today = today or date.today()
    daily_dir = db.vault_root() / "daily"
    daily_dir.mkdir(parents=True, exist_ok=True)
    note = daily_dir / f"{today.isoformat()}.md"
    brief = compose(today)
    existing = note.read_text(encoding="utf-8") if note.exists() else ""
    # Drop a previous briefing block (from this marker to the next top-level "## ")
    if _MARKER in existing:
        import re
        existing = re.sub(rf"{re.escape(_MARKER)}.*?(?=\n## |\Z)", "", existing, flags=re.S).rstrip() + "\n"
    body = (existing + "\n" + brief + "\n") if existing.strip() else (brief + "\n")
    note.write_text(body, encoding="utf-8")
    return {"note": str(note), "chars": len(brief)}


def deliver(channels: list[str] | None = None, today: date | None = None) -> dict:
    """Compose + write the daily note; optionally push to chat channels."""
    out: dict[str, object] = {"daily_note": to_daily_note(today)}
    brief = compose(today)
    for ch in (channels or []):
        try:
            if ch == "telegram":
                # The Telegram channel sends only run results (2026-11-06);
                # the old broadcast bridge was removed.
                out[ch] = "skipped: Telegram sends only run results (Channels)"
                continue
            if ch == "discord":
                from . import discord_bridge
                discord_bridge.send_message(brief)
            out[ch] = "sent"
        except Exception as e:
            out[ch] = f"failed: {e}"
    return out


# ── The instant briefing: the numbers of the day, without a model ─────────
#
# The written brief above asks a model to write the morning. This one does
# not: it reads the counts of the local database and gives them back. It is
# instant, it is free, and it is the same every time it is asked — the
# numbers of the day, not a story about them.
#
# Every number is read defensively. A table that is not there (a database
# from before the feature, a half-installed app, a table that was dropped)
# is a zero, never an error: the briefing is a convenience, and a
# convenience is never the reason a page answers 500.

# The tables the briefing reads. They are constants of the code, never
# anything a request carries.
_SESSIONS_TABLE = "agent_sessions"
_LEADS_TABLE = "leads"
_LESSONS_TABLE = "lessons"

# The states of the workflow of a lead that the briefing counts.
LEAD_STATES: tuple[str, ...] = ("new", "draft_ready", "approved", "sent", "replied")

# A lead that was written to more than this many days ago and got no
# answer is a lead to follow up.
FOLLOWUP_AFTER_DAYS = 3

# The states of a session that the briefing counts.
SESSION_STATES: tuple[str, ...] = ("running", "idle", "waiting_human")


def _count(conn: sqlite3.Connection, sql: str, params: Sequence[Any] = ()) -> int:
    """One number of the local database, or zero when it cannot be read.

    The query is the developer's, never the caller's: the values travel as
    ``?`` parameters. A table that is missing is a zero — the briefing
    still answers.
    """
    try:
        row = conn.execute(sql, params).fetchone()
    except Exception as e:
        log.debug("briefing count failed: %s", e)
        return 0
    if not row:
        return 0
    try:
        return int(row[0] or 0)
    except (TypeError, ValueError):
        return 0


def _counts_by_status(conn: sqlite3.Connection, table: str,
                      states: tuple[str, ...]) -> dict[str, int]:
    """How many rows of a table there are in each state.

    The name of the table is a constant of the code (see the constants
    above); the states are the keys of the answer, and a state nobody
    asked about is ignored.
    """
    counts = {state: 0 for state in states}
    try:
        rows = conn.execute(f"SELECT status, COUNT(*) FROM {table} GROUP BY status").fetchall()
    except Exception as e:
        log.debug("briefing counts of %s failed: %s", table, e)
        return counts
    for row in rows:
        state = str(row[0] or "")
        try:
            counts[state] = int(row[1] or 0)
        except (TypeError, ValueError):
            continue
    return counts


def _start_of_day(now: float) -> int:
    """The local midnight of the day of ``now``, as a unix timestamp."""
    moment = datetime.fromtimestamp(now)
    return int(datetime(moment.year, moment.month, moment.day).timestamp())


def _sessions(conn: sqlite3.Connection, now: float) -> dict[str, int]:
    """The sessions of the machine: the ones that work, the ones that are
    free, the ones that wait for a person, and the ones opened today."""
    counts = {state: 0 for state in SESSION_STATES}
    for state in SESSION_STATES:
        counts[state] = _count(
            conn,
            f"SELECT COUNT(*) FROM {_SESSIONS_TABLE} WHERE status = ?",
            (state,),
        )
    counts["total_today"] = _count(
        conn,
        f"SELECT COUNT(*) FROM {_SESSIONS_TABLE} WHERE created_at >= ?",
        (_start_of_day(now),),
    )
    return counts


def _leads(conn: sqlite3.Connection, now: float) -> dict[str, int]:
    """The pipeline of the CRM: how many leads there are, how many are in
    each state, and how many wait for a follow-up.

    A lead to follow up is a lead that was written to (``sent``) more than
    ``FOLLOWUP_AFTER_DAYS`` days ago and got no answer: the outreach went
    out and nobody said anything since.
    """
    counts = _counts_by_status(conn, _LEADS_TABLE, LEAD_STATES)
    out: dict[str, int] = {"total": 0}
    for state in LEAD_STATES:
        out[state] = counts.get(state, 0)
    out["total"] = _count(conn, f"SELECT COUNT(*) FROM {_LEADS_TABLE}")
    cutoff = int(now) - FOLLOWUP_AFTER_DAYS * 86400
    out["needs_followup_3d"] = _count(
        conn,
        f"SELECT COUNT(*) FROM {_LEADS_TABLE} WHERE status = ? AND updated_at <= ?",
        ("sent", cutoff),
    )
    return out


def _learning(conn: sqlite3.Connection) -> dict[str, int]:
    """The lessons: how many wait for a review, and how many are approved."""
    return {
        "pending_review": _count(
            conn, f"SELECT COUNT(*) FROM {_LESSONS_TABLE} WHERE status = ?", ("proposed",)),
        "approved_total": _count(
            conn, f"SELECT COUNT(*) FROM {_LESSONS_TABLE} WHERE status = ?", ("active",)),
    }


def build_daily_briefing(now: float | None = None) -> dict[str, object]:
    """The numbers of the day, read from the local database.

    The answer has three parts and a timestamp:

    * ``sessions`` — how many sessions are running, idle and waiting for a
      person, and how many were opened today;
    * ``leads`` — how many leads there are, how many in each state of the
      workflow, and how many wait for a follow-up;
    * ``learning`` — how many lessons wait for a review and how many are
      approved;
    * ``generated_at`` — the unix timestamp of the answer.

    It never raises: a database that cannot be read is a briefing of
    zeros, because a page that shows nothing is better than a page that
    answers 500.
    """
    moment = float(now) if now is not None else time.time()
    answer: dict[str, object] = {
        "sessions": {state: 0 for state in SESSION_STATES} | {"total_today": 0},
        "leads": {state: 0 for state in LEAD_STATES} | {
            "total": 0, "needs_followup_3d": 0},
        "learning": {"pending_review": 0, "approved_total": 0},
        "generated_at": int(moment),
    }
    try:
        with db.db() as conn:
            answer["sessions"] = _sessions(conn, moment)
            answer["leads"] = _leads(conn, moment)
            answer["learning"] = _learning(conn)
    except Exception as e:
        log.warning("daily briefing could not be read: %s", e)
    return answer

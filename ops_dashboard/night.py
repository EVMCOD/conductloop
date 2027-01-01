"""The report of the night: what the loop did while the person was asleep.

The loop works without the person: a session keeps working until its gate is
green, a job of the agent runs at its hour, the scheduler is a daemon and the
rules that never help are retired. All of that happens at night — which is
the point — and nothing told the person about it. The panel of the jobs said
what a job did the last time it ran, the page of the learning said what the
rules are worth and the page of the sessions said which sessions exist. The
night itself was in none of them.

So this module writes the night down: **one report**, with the numbers of the
loop (not of the product):

* the sessions that ran;
* the tasks that closed, and how many of them had to be carried by a hand;
* the rules that were retired, with the numbers that said so;
* the jobs that ran, and the ones that failed;
* what the night cost.

**The report is honest (task #177).**

* A night with nothing is a night with nothing: the report says so
  (``empty``), it does not dress the silence up.
* A failure of the night is a failure: it is named, with what it was.
* A task that was rescued by hand is **not** a success of the loop: the
  tasks the loop carried on its own and the tasks a hand carried are two
  numbers, never one.
* A rule that was never measured is not a good rule: the report says how
  many verdicts each rule was read from.

**The report never reuses yesterday's numbers.** It is built from the
database for the night it is about, every time it is asked for: there is no
copy of it that can go stale, and the night of the 12th is never the night
of the 13th with another name.

**The report does not become a new chore that fails.** It is built out of
what the loop already wrote down, so it cannot fail on its own; and if a
part of it cannot be read (a database that will not answer), the report says
so — in the report, in the page and in the digest — and the rest of the
night still counts.

Where the numbers come from:

* ``ops_dashboard/sessions/store.py`` — the sessions, their events, the
  tasks and the verdicts of the tasks;
* ``ops_dashboard/learning/impact.py`` — the rules and their verdicts (and
  the retirements, with the numbers that said so), and the tasks a hand
  carried (``learning_outcomes.rescued``);
* ``ops_dashboard/db_jobs.py`` — the runs of the jobs of the app;
* ``ops_dashboard/agent_jobs.py`` — the runs of the jobs of the agent.

Nothing leaves the machine: no text of a task, no path and no secret — only
ids, codes and numbers.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import time

from .sessions import reconcile
from .sessions.store import SessionStore

log = logging.getLogger("conductloop.night")

# The statuses of a task that say the work did not come through.
FAILED_TASK_STATUSES = ("failed", "blocked")
# The statuses of a task that say the work came through.
CLOSED_TASK_STATUSES = ("done",)
# The status of a task whose work is done and waits for a person.
WAITING_TASK_STATUSES = ("needs_review",)
# How many tasks the report reads at a time.
_PAGE = 500
# How many events of a session the report reads at a time.
_EVENT_PAGE = 1000

# The words of the report, in the language of the person. The module that
# owns the words owns the dictionary.
_WORDS: dict[str, dict[str, str]] = {
    "en": {
        "title": "# The night of {date}",
        "section_title": "## 🌙 The night of {date}",
        "generated": "_Written at {ts}_",
        "window": "_The night of {date} (00:00–24:00, the clock of this machine)._",
        "empty": "Nothing happened: no session ran, no task closed, no job ran.",
        "could_not_write": "The report of the night could not be written: {error}. "
                           "The night still counts.",
        "sessions_title": "## Sessions",
        "sessions_ran": "{n} session(s) ran",
        "sessions_closed": "{n} closed",
        "sessions_failed": "{n} failed",
        "tasks_title": "## Tasks",
        "tasks_closed": "{n} task(s) closed",
        "tasks_rescued": "{n} of them had to be carried by hand",
        "tasks_failed": "{n} failed",
        "tasks_waiting": "{n} wait for a person",
        "tasks_already_applied": "{n} of them were already applied in the repository "
                                 "when the queue was reconciled",
        "rules_title": "## Rules",
        "rules_retired": "{n} rule(s) retired",
        "rules_measured": "{n} verdict(s) written",
        "rules_none": "No rule was retired and no verdict was written.",
        "rule_retired_line": "- a rule was retired: {rate} % of {n} task(s) came through "
                             "on their own ({rescued} rescued by hand)",
        "jobs_title": "## Jobs",
        "jobs_ran": "{n} run(s)",
        "jobs_failed": "{n} failed",
        "jobs_none": "No job ran that night.",
        "cost_title": "## What it cost",
        "cost": "{amount}",
        "failures_title": "## What failed",
        "no_failures": "Nothing failed.",
        "failure_line": "- {what}: {why}",
        "sources": "_Sources: agent_sessions · session_tasks · session_events · "
                   "learning_outcomes · learning_rule_events · system_job_runs · agent_job_runs_",
    },
    "es": {
        "title": "# La noche del {date}",
        "section_title": "## 🌙 La noche del {date}",
        "generated": "_Escrito el {ts}_",
        "window": "_La noche del {date} (00:00–24:00, el reloj de esta máquina)._",
        "empty": "No pasó nada: ninguna sesión corrió, ninguna tarea se cerró, ningún trabajo corrió.",
        "could_not_write": "El informe de la noche no se pudo escribir: {error}. "
                           "La noche sigue contando.",
        "sessions_title": "## Sesiones",
        "sessions_ran": "{n} sesión(es) corriendo",
        "sessions_closed": "{n} cerradas",
        "sessions_failed": "{n} fallidas",
        "tasks_title": "## Tareas",
        "tasks_closed": "{n} tarea(s) cerradas",
        "tasks_rescued": "{n} de ellas las tuvo que llevar una mano",
        "tasks_failed": "{n} fallidas",
        "tasks_waiting": "{n} esperan a una persona",
        "tasks_already_applied": "{n} de ellas ya estaban aplicadas en el repositorio "
                                 "cuando se reconcilió la cola",
        "rules_title": "## Reglas",
        "rules_retired": "{n} regla(s) retiradas",
        "rules_measured": "{n} veredicto(s) escritos",
        "rules_none": "No se retiró ninguna regla y no se escribió ningún veredicto.",
        "rule_retired_line": "- se retiró una regla: el {rate} % de {n} tarea(s) "
                             "salieron por su cuenta ({rescued} rescuadas a mano)",
        "jobs_title": "## Trabajos",
        "jobs_ran": "{n} corrida(s)",
        "jobs_failed": "{n} fallidas",
        "jobs_none": "Ningún trabajo corrió esa noche.",
        "cost_title": "## Lo que costó",
        "cost": "{amount}",
        "failures_title": "## Lo que falló",
        "no_failures": "No falló nada.",
        "failure_line": "- {what}: {why}",
        "sources": "_Fuentes: agent_sessions · session_tasks · session_events · "
                   "learning_outcomes · learning_rule_events · system_job_runs · agent_job_runs_",
    },
}


def _words() -> dict[str, str]:
    """The words of the report, in the language of the person."""
    from . import i18n

    try:
        return _WORDS[i18n.current_locale()]
    except Exception:
        return _WORDS["en"]


def _eur(cents: float | None) -> str:
    if cents is None:
        return "—"
    return f"€{float(cents) / 100:,.2f}"


def window_of(target: dt.date) -> tuple[int, int]:
    """The night of a day: the day itself, in the clock of this machine.

    The night is the day the morning of the person follows: the report of
    the 12th is about the 12th, from its first minute to its last, and it
    says so — it never shows the numbers of another day.
    """
    start = int(dt.datetime.combine(target, dt.time.min).timestamp())
    return start, start + 86400


def last_night(today: dt.date | None = None) -> dt.date:
    """The night that is over: the day before the day of the person."""
    return (today or dt.date.today()) - dt.timedelta(days=1)


# ── the reading of the database ────────────────────────────────────────────

def _all_tasks(store: SessionStore) -> list[dict]:
    """Every task of the loop, page after page."""
    out: list[dict] = []
    after = 0
    while True:
        rows = store.list_tasks(after_id=after, limit=_PAGE)
        if not rows:
            return out
        out.extend(rows)
        after = int(rows[-1]["id"])


def _events_of(store: SessionStore, session_id: int,
               start: int, end: int) -> list[dict]:
    """The events of a session that belong to the night.

    The events are read by id, page after page, and the reading stops as
    soon as the events are past the night: they are written in order.
    """
    out: list[dict] = []
    after = 0
    while True:
        rows = store.list_events(session_id, after_id=after, limit=_EVENT_PAGE)
        if not rows:
            return out
        after = int(rows[-1]["id"])
        for row in rows:
            created = int(row.get("created_at") or 0)
            if created < start:
                continue
            if created >= end:
                return out
            out.append(row)
        if len(rows) < _EVENT_PAGE:
            return out


def _payload(row: dict) -> dict:
    """The payload of an event, as a dict (empty when it is not one)."""
    raw = row.get("payload")
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _carried_by_hand(events: list[dict], task: dict) -> bool:
    """Did somebody finish this task by hand after its session failed?

    The same two marks the loop itself uses (see ``migrations
    ._carried_by_hand``): the events of the session say how the session left
    the task (``task_status``), and the review of the person says that it
    was accepted afterwards. The mark the store leaves on the summary of the
    task ("accepted by user") says it too.

    A task that came through on its own is not a rescue: the loop carried
    it, and the report says so.
    """
    failed_at: int | None = None
    accepted_at: int | None = None
    for i, ev in enumerate(events):
        payload = _payload(ev)
        status = payload.get("task_status")
        if status in FAILED_TASK_STATUSES:
            failed_at = i
        elif status in CLOSED_TASK_STATUSES or status in WAITING_TASK_STATUSES:
            failed_at = None      # the session carried the task after all
        if str(ev.get("kind") or "") == "task.reviewed" \
                and str(payload.get("decision") or "") == "accept":
            accepted_at = i
    if failed_at is not None and accepted_at is not None and accepted_at > failed_at:
        return True
    summary = str(task.get("result_summary") or "")
    if "[accepted by user" not in summary:
        return False
    # The summary alone is not enough: the review only means a rescue when
    # the session had left the task in a failure before it.
    return failed_at is not None


# ── the report ──────────────────────────────────────────────────────────────

def _empty_report(target: dt.date) -> dict:
    """A night with nothing in it: the shape of the report, empty."""
    return {
        "date": target.isoformat(),
        "generated_at": int(time.time()),
        "ok": True,
        "errors": [],
        "empty": True,
        "sessions": {"ran": 0, "closed": 0, "failed": 0, "items": []},
        "tasks": {"closed": 0, "rescued": 0, "failed": 0, "waiting": 0,
                  "already_applied": 0, "items": []},
        "rules": {"retired": 0, "measured": 0, "items": []},
        "jobs": {"ran": 0, "failed": 0, "items": []},
        "cost_cents": 0.0,
        "failures": [],
    }


def _sessions_of(store: SessionStore, start: int, end: int,
                 errors: list[str]) -> tuple[list[dict], float]:
    """The sessions that ran during the night, and what they cost.

    A session ran when it wrote something down during the night: its events
    are the only trace it leaves.
    """
    items: list[dict] = []
    cost = 0.0
    try:
        sessions = store.list_sessions()
    except Exception as e:
        errors.append(f"the sessions could not be read: {e}")
        return items, cost
    for session in sessions:
        sid = int(session.get("id") or 0)
        try:
            events = _events_of(store, sid, start, end)
        except Exception as e:
            errors.append(f"the events of the session {sid} could not be read: {e}")
            continue
        if not events:
            continue
        session_cost = sum(float(e.get("cost_cents_est") or 0.0) for e in events)
        cost += session_cost
        items.append({
            "id": sid,
            "name": str(session.get("name") or ""),
            "role": str(session.get("role") or ""),
            "status": str(session.get("status") or ""),
            "events": len(events),
            "iterations": int(session.get("iterations") or 0),
            "tokens_in": int(session.get("tokens_in") or 0),
            "tokens_out": int(session.get("tokens_out") or 0),
            "cost_cents": round(session_cost, 4),
            "last_error": str(session.get("last_error") or "") or None,
        })
    return items, cost


def _tasks_of(store: SessionStore, start: int, end: int,
              errors: list[str]) -> tuple[list[dict], int, int, int, int]:
    """The tasks that ended during the night, and the rescues.

    Returns the tasks, how many closed, how many of those had to be carried
    by a hand, how many failed and how many were already applied in the
    repository when the queue was reconciled.

    A task that the reconciliation closed is not a task the loop closed that
    night: its work had landed days before, and the queue was only saying so
    now. It is counted apart, so the trend of the loop does not read a night
    of bookkeeping as a night of work.
    """
    items: list[dict] = []
    closed = rescued = failed = applied = 0
    try:
        tasks = _all_tasks(store)
    except Exception as e:
        errors.append(f"the tasks could not be read: {e}")
        return items, closed, rescued, failed, applied
    # The tasks a hand carried, as the learning says it.
    rescued_ids = _rescued_tasks(errors)
    # The events of the sessions, read once: they say how each task ended.
    events_by_task: dict[int, list[dict]] = {}
    try:
        for session in store.list_sessions():
            sid = int(session.get("id") or 0)
            for ev in _events_of(store, sid, start, end):
                tid = ev.get("task_id")
                if tid:
                    events_by_task.setdefault(int(tid), []).append(ev)
    except Exception as e:
        errors.append(f"the events of the tasks could not be read: {e}")
    for task in tasks:
        status = str(task.get("status") or "")
        updated = int(task.get("updated_at") or 0)
        if not (start <= updated < end):
            continue
        if status not in CLOSED_TASK_STATUSES + FAILED_TASK_STATUSES + WAITING_TASK_STATUSES:
            continue
        tid = int(task.get("id") or 0)
        summary_text = str(task.get("result_summary") or "")
        was_applied = reconcile.APPLIED_MARKER in summary_text
        hand = status in CLOSED_TASK_STATUSES and (
            _carried_by_hand(events_by_task.get(tid, []), task) or tid in rescued_ids)
        if status in CLOSED_TASK_STATUSES:
            if was_applied:
                # The work of the task was already in the repository: the
                # queue was corrected, the loop did not close a task that
                # night (task #305).
                applied += 1
            else:
                closed += 1
                if hand:
                    rescued += 1
        elif status in FAILED_TASK_STATUSES:
            failed += 1
        items.append({
            "id": tid,
            "title": str(task.get("title") or ""),
            "status": status,
            "session_id": task.get("owner_session_id"),
            "metric": str(task.get("metric") or "") or None,
            "rescued": hand,
            "already_applied": was_applied,
        })
    return items, closed, rescued, failed, applied


def _rescued_tasks(errors: list[str]) -> set[int]:
    """The tasks the learning says a hand carried.

    The learning owns that fact (``learning_outcomes.rescued``): when the
    owner accepted the work of a task whose session had failed, the rules
    did not carry it. The report reads the same fact, so the night and the
    page of the learning never disagree about what was carried by a hand.
    """
    try:
        from . import db

        with db.db() as conn:
            rows = conn.execute(
                "SELECT DISTINCT task_id FROM learning_outcomes "
                "WHERE rescued = 1 AND task_id > 0").fetchall()
        return {int(r["task_id"]) for r in rows}
    except Exception as e:
        errors.append(f"the tasks that were carried by hand could not be read: {e}")
        return set()


def _rules_of(start: int, end: int, errors: list[str]) -> tuple[list[dict], int]:
    """The rules that were retired during the night, and the verdicts.

    The retired rules come from the report of the learning (the module that
    owns the verdicts), and it carries the numbers that said so: how many
    tasks the rule was in and how many of them came through on their own.
    """
    retired: list[dict] = []
    measured = 0
    try:
        from .learning import impact

        rep = impact.report(limit=200)
        for item in rep.get("items", []):
            stamp = item.get("retired_at")
            if not stamp or not (start <= int(stamp) < end):
                continue
            retired.append({
                "id": int(item.get("id") or 0),
                "text": str(item.get("text") or ""),
                "total": int(item.get("total") or 0),
                "helpful": int(item.get("helpful") or 0),
                "neutral": int(item.get("neutral") or 0),
                "rescued": int(item.get("rescued") or 0),
                "rate": item.get("rate"),
                "sample": int(item.get("sample") or 0),
            })
    except Exception as e:
        errors.append(f"the rules could not be read: {e}")
    try:
        from . import db

        with db.db() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM learning_outcomes "
                "WHERE created_at >= ? AND created_at < ?", (start, end)).fetchone()
        measured = int(row["n"] if row else 0)
    except Exception as e:
        errors.append(f"the verdicts of the rules could not be read: {e}")
    return retired, measured


def _jobs_of(start: int, end: int, errors: list[str]) -> tuple[list[dict], float]:
    """The jobs that ran during the night: the app's own and the agent's.

    A job that failed is a failure of the night and it is named.
    """
    items: list[dict] = []
    cost = 0.0
    try:
        from . import db_jobs

        for row in db_jobs.recent_system_job_runs(limit=1000):
            ran_at = int(row.get("ran_at") or 0)
            if not (start <= ran_at < end):
                continue
            items.append({
                "name": str(row.get("job") or ""),
                "kind": "app",
                "status": str(row.get("status") or ""),
                "error": str(row.get("error") or "") or None,
                "ran_at": ran_at,
            })
    except Exception as e:
        errors.append(f"the jobs of the app could not be read: {e}")
    try:
        from . import agent_jobs

        for row in agent_jobs.runs(None, limit=1000):
            ran_at = int(row.get("ran_at") or 0)
            if not (start <= ran_at < end):
                continue
            cost += float(row.get("cost_cents") or 0.0)
            items.append({
                "name": str(row.get("job_name") or ""),
                "kind": "agent",
                "status": str(row.get("status") or ""),
                "error": str(row.get("error") or "") or None,
                "ran_at": ran_at,
            })
    except Exception as e:
        errors.append(f"the jobs of the agent could not be read: {e}")
    return items, cost


def build_report(target_date: dt.date | None = None, *,
                 store: SessionStore | None = None) -> dict:
    """The report of the night of ``target_date`` (the last night by default).

    The report is built from what the loop already wrote down, so it cannot
    fail on its own. When a part of it cannot be read the report says so
    (``errors``) and the rest of the night still counts: a report that
    cannot be written is not a reason to lose the night.
    """
    target = target_date or last_night()
    report = _empty_report(target)
    errors: list[str] = report["errors"]
    start, end = window_of(target)
    st = store if store is not None else SessionStore()

    sessions, session_cost = _sessions_of(st, start, end, errors)
    report["sessions"] = {
        "ran": len(sessions),
        "closed": sum(1 for s in sessions if s["status"] == "closed"),
        "failed": sum(1 for s in sessions if s["status"] == "failed"),
        "items": sessions,
    }

    tasks, closed, rescued, failed, applied = _tasks_of(st, start, end, errors)
    report["tasks"] = {
        "closed": closed,
        "rescued": rescued,
        "failed": failed,
        "waiting": sum(1 for t in tasks if t["status"] in WAITING_TASK_STATUSES),
        "already_applied": applied,
        "items": tasks,
    }

    retired, measured = _rules_of(start, end, errors)
    report["rules"] = {"retired": len(retired), "measured": measured, "items": retired}

    jobs, job_cost = _jobs_of(start, end, errors)
    report["jobs"] = {
        "ran": len(jobs),
        "failed": sum(1 for j in jobs if j["status"] == "error"),
        "items": jobs,
    }

    report["cost_cents"] = round(session_cost + job_cost, 4)

    # What failed during the night: the sessions that died, the tasks that
    # did not come through and the jobs that answered an error. A failure
    # of the night is a failure, and it is named.
    failures: list[dict] = []
    for session in sessions:
        if session["status"] == "failed":
            failures.append({
                "kind": "session",
                "what": f"session {session['id']} ({session['name']})",
                "why": session.get("last_error") or "the session failed",
            })
    for task in tasks:
        if task["status"] in FAILED_TASK_STATUSES:
            failures.append({
                "kind": "task",
                "what": f"task {task['id']} ({task['title']})",
                "why": f"the task ended {task['status']}",
            })
    for job in jobs:
        if job["status"] == "error":
            failures.append({
                "kind": "job",
                "what": f"job {job['name']}",
                "why": job.get("error") or "the job failed",
            })
    report["failures"] = failures

    report["empty"] = not (sessions or tasks or jobs or retired or measured or failures)
    report["ok"] = not errors
    return report


# ── the words of the report ────────────────────────────────────────────────

def render_markdown(report: dict, *, as_section: bool = False) -> str:
    """The report of the night, as the document the person reads.

    It says which night it is about and never shows the numbers of another
    one. With ``as_section`` it is a section of another document (the
    digest of the morning), which is how the report reaches the person
    without a webhook.
    """
    w = _words()
    target = str(report.get("date") or "")
    lines: list[str] = []
    lines.append((w["section_title"] if as_section else w["title"]).format(date=target))
    lines.append("")
    lines.append(w["generated"].format(
        ts=dt.datetime.fromtimestamp(int(report.get("generated_at") or 0)).isoformat(timespec="seconds")))
    lines.append(w["window"].format(date=target))
    lines.append("")

    errors = list(report.get("errors") or [])
    for error in errors:
        lines.append(f"> ⚠️ {w['could_not_write'].format(error=error)}")
    if errors:
        lines.append("")

    if report.get("empty"):
        lines.append(w["empty"])
        if not as_section:
            lines.append("")
            lines.append("---")
            lines.append(w["sources"])
            lines.append("")
        return "\n".join(lines)

    sessions = report.get("sessions") or {}
    lines.append(w["sessions_title"])
    lines.append(f"- {w['sessions_ran'].format(n=sessions.get('ran', 0))}")
    lines.append(f"- {w['sessions_closed'].format(n=sessions.get('closed', 0))}")
    if sessions.get("failed"):
        lines.append(f"- {w['sessions_failed'].format(n=sessions.get('failed', 0))}")
    lines.append("")

    tasks = report.get("tasks") or {}
    lines.append(w["tasks_title"])
    lines.append(f"- {w['tasks_closed'].format(n=tasks.get('closed', 0))}")
    if tasks.get("rescued"):
        lines.append(f"- {w['tasks_rescued'].format(n=tasks.get('rescued', 0))}")
    if tasks.get("failed"):
        lines.append(f"- {w['tasks_failed'].format(n=tasks.get('failed', 0))}")
    if tasks.get("waiting"):
        lines.append(f"- {w['tasks_waiting'].format(n=tasks.get('waiting', 0))}")
    if tasks.get("already_applied"):
        lines.append(f"- {w['tasks_already_applied'].format(n=tasks.get('already_applied', 0))}")
    lines.append("")

    rules = report.get("rules") or {}
    lines.append(w["rules_title"])
    if not rules.get("retired") and not rules.get("measured"):
        lines.append(f"- {w['rules_none']}")
    else:
        lines.append(f"- {w['rules_retired'].format(n=rules.get('retired', 0))}")
        lines.append(f"- {w['rules_measured'].format(n=rules.get('measured', 0))}")
        for rule in rules.get("items") or []:
            lines.append("  " + w["rule_retired_line"].format(
                rate=rule.get("rate") if rule.get("rate") is not None else "—",
                n=rule.get("total", 0),
                rescued=rule.get("rescued", 0)))
    lines.append("")

    jobs = report.get("jobs") or {}
    lines.append(w["jobs_title"])
    if not jobs.get("ran"):
        lines.append(f"- {w['jobs_none']}")
    else:
        lines.append(f"- {w['jobs_ran'].format(n=jobs.get('ran', 0))}")
        if jobs.get("failed"):
            lines.append(f"- {w['jobs_failed'].format(n=jobs.get('failed', 0))}")
    lines.append("")

    lines.append(w["cost_title"])
    lines.append(f"- {w['cost'].format(amount=_eur(report.get('cost_cents')))}")
    lines.append("")

    failures = list(report.get("failures") or [])
    lines.append(w["failures_title"])
    if not failures:
        lines.append(f"- {w['no_failures']}")
    else:
        for failure in failures:
            lines.append(w["failure_line"].format(what=failure.get("what"),
                                                  why=failure.get("why")))
    lines.append("")
    if not as_section:
        lines.append("---")
        lines.append(w["sources"])
        lines.append("")
    return "\n".join(lines)

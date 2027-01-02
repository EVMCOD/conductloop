"""The goals of a business: one to three numbers for the week, and how far each one is.

The Boardroom knew the numbers of a business (its traffic, its money) and
nothing about what those numbers should be. A CEO could read "320 EUR this
week" and not know whether that was good: nobody had said "500 a week". The
plan of the loop (step 5: objective -> work -> result) starts here: every
business can carry one to three numeric goals for the week, and the portfolio
of the Boardroom says where each one stands.

The metrics are the ones the product already reads for a business, with the
same rules the Boardroom uses, so a goal and the Boardroom can never disagree:

* ``revenue_7d`` -- the money of the last seven days, in cents: only the
  ``payment_succeeded`` events, as the Boardroom counts them;
* ``sessions_7d`` -- the GA4 sessions of the last seven days.

A goal whose number cannot be read (no revenue source, no GA4 property for the
business) is ``no_data``: it is not "behind", because nothing was measured.

A goal the business is behind on turns into work (``plan_work``): one task per
role, each one saying first the number it moves, and the number at that moment
is kept so a later pass can say whether it moved.

The queued work then runs by itself, a few tasks a day (``run_next``, called
every hour by the scheduler): one task per call, in the background, with the
agent of its seat. The tasks are analyses and drafts, and whatever would
leave the machine still waits for the owner. ``GOAL_RUNS_PER_DAY`` caps how
many start in one day (zero turns the runs off), and a task never runs on the
mock: with no model set up it stays queued.

Once a task of a goal is done, the goal says what its number did since that
work started (``work_result``): the number now against the number kept when
the oldest done task was planned -- up, flat or down, and by how much. It is
what the number did while the work happened, not proof that the work did it.
"""
from __future__ import annotations

import datetime as dt
import os
import time

from . import db

# The numbers a goal can be about, and how they are shown.
METRICS: dict[str, str] = {
    "revenue_7d": "Revenue, last 7 days",
    "sessions_7d": "Sessions, last 7 days",
}
MAX_GOALS_PER_BUSINESS = 3
WEEK_SECONDS = 7 * 86400

# What a business does about a goal it is behind on: one task per role. The
# role picks the seat of the business that gets the task (a member whose role
# names it); with no such seat the task is still queued, for any agent.
PLAYS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "revenue_7d": (
        ("researcher", "find where this week's money came from",
         "Call business_numbers for this business and read the payments and the traffic of the"
         " last 7 days and of the 7 days before. Say whether the money moved with the traffic,"
         " and which channel grew or shrank the most. End with the one change most likely to"
         " bring the next payment. Use only the numbers the tool returns: where it says a number"
         " is missing, say so and do not guess it."),
        ("writer", "write the offer for the people who came and did not buy",
         "Write one short offer for the people who visited or signed up this week and did not"
         " pay: a subject line, three sentences and one link. Do not send it: it waits for the"
         " owner's approval."),
    ),
    "sessions_7d": (
        ("researcher", "find the channels that lost visits",
         "Call business_numbers for this business and compare the sessions of the last 7 days"
         " with the 7 days before, channel by channel, and the Google search clicks and"
         " impressions of the same days. Say which channel lost the most visits and the most"
         " likely reason. Use only the numbers the tool returns: the app keeps no traffic page by"
         " page, so name no page you did not read."),
        ("writer", "write one page people search for and do not find",
         "Pick one question people search for that the site does not answer yet and write that"
         " page: a title, a first paragraph that answers it, and an outline. Do not publish it:"
         " it waits for the owner's approval."),
    ),
}
# A task in one of these states is still being worked on: the goal gets no
# second task for the same role while it is.
OPEN_TASK_STATUSES = ("queued", "running", "needs_approval")
# How many tasks of the goals may start by themselves in one day, unless
# GOAL_RUNS_PER_DAY says otherwise. Zero turns the runs off.
RUNS_PER_DAY = 3
# Why a queued task did not start: no provider is set up, and a goal's work
# must not come back "done" with the fake answer of the mock.
NO_MODEL = "no model is set up to run it"
# What the work of a goal can come to once it stops running: the morning
# briefing tells the owner about each one.
FINISHED_TASK_STATUSES = ("done", "needs_approval", "error")


def set_goal(project_key: str, metric: str, target: int) -> dict:
    """Set the goal of a business for a metric (one goal per metric).

    Raises ValueError for an unknown metric, a target that is not a positive
    whole number, or a fourth goal for the same business.
    """
    key = (project_key or "").strip()
    if not key:
        raise ValueError("project_key is required")
    if metric not in METRICS:
        raise ValueError("unknown metric " + repr(metric) + "; known: " + ", ".join(sorted(METRICS)))
    if isinstance(target, bool) or not isinstance(target, int) or target <= 0:
        raise ValueError("target must be a positive whole number")
    now = int(time.time())
    with db.get_connection() as conn:
        existing = conn.execute(
            "SELECT id FROM business_goals WHERE project_key = ? AND metric = ?",
            (key, metric),
        ).fetchone()
        if existing is None:
            count = conn.execute(
                "SELECT COUNT(*) FROM business_goals WHERE project_key = ?", (key,)
            ).fetchone()[0]
            if count >= MAX_GOALS_PER_BUSINESS:
                raise ValueError("a business has at most " + str(MAX_GOALS_PER_BUSINESS) + " goals")
            conn.execute(
                "INSERT INTO business_goals (project_key, metric, target, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (key, metric, target, now, now),
            )
        else:
            conn.execute(
                "UPDATE business_goals SET target = ?, updated_at = ? WHERE id = ?",
                (target, now, existing["id"]),
            )
        conn.commit()
    return {"project_key": key, "metric": metric, "target": target}


def remove_goal(project_key: str, metric: str) -> bool:
    """Remove the goal of a business for a metric. True when there was one."""
    with db.get_connection() as conn:
        cur = conn.execute(
            "DELETE FROM business_goals WHERE project_key = ? AND metric = ?",
            ((project_key or "").strip(), metric),
        )
        conn.commit()
        return cur.rowcount > 0


def list_goals(project_key: str | None = None) -> list[dict]:
    """The goals, of one business or of all of them, in the order they were set."""
    sql = "SELECT project_key, metric, target, created_at, updated_at FROM business_goals"
    params: tuple = ()
    if project_key:
        sql += " WHERE project_key = ?"
        params = (project_key,)
    with db.get_connection() as conn:
        rows = conn.execute(sql + " ORDER BY id", params).fetchall()
    return [dict(r) for r in rows]


def current_value(project_key: str, metric: str, *, now: int | None = None) -> int | None:
    """The number of the metric for the business now, or None when it cannot be read."""
    now = int(time.time()) if now is None else now
    with db.get_connection() as conn:
        if metric == "revenue_7d":
            if conn.execute("SELECT 1 FROM revenue_sources WHERE project_key = ? LIMIT 1",
                            (project_key,)).fetchone() is None:
                return None
            row = conn.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) FROM revenue_events"
                " WHERE event_type = 'payment_succeeded' AND project_key = ? AND occurred_at >= ?",
                (project_key, now - WEEK_SECONDS),
            ).fetchone()
            return int(row[0] or 0)
        if metric == "sessions_7d":
            if conn.execute("SELECT 1 FROM ga_sites WHERE project_key = ? LIMIT 1",
                            (project_key,)).fetchone() is None:
                return None
            since = (dt.datetime.fromtimestamp(now, dt.UTC).date() - dt.timedelta(days=7)).isoformat()
            row = conn.execute(
                "SELECT COALESCE(SUM(sessions), 0) FROM ga_metrics_daily"
                " WHERE project_key = ? AND date >= ?",
                (project_key, since),
            ).fetchone()
            return int(row[0] or 0)
    return None


def progress(project_key: str, *, now: int | None = None) -> list[dict]:
    """Where each goal of the business stands: met, behind or no_data."""
    out = []
    for goal in list_goals(project_key):
        metric = goal["metric"]
        target = int(goal["target"])
        current = current_value(project_key, metric, now=now)
        if current is None:
            status, share = "no_data", None
        else:
            share = int(current * 100 / target) if target else None
            status = "met" if current >= target else "behind"
        out.append({
            "metric": metric,
            "label": METRICS.get(metric, metric),
            "target": target,
            "current": current,
            "share": share,
            "status": status,
            "tasks": open_tasks(project_key, metric),
            "result": work_result(project_key, metric, current),
        })
    return out


def work_result(project_key: str, metric: str, current: int | None) -> dict | None:
    """What the number of a goal did since its work started, or None before any task is done.

    The start is the number kept when the oldest done task of the goal was
    planned. ``moved`` is up, flat or down; it is ``unknown`` when the number
    could not be read then or cannot be read now.
    """
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT g.start_value FROM goal_tasks g JOIN tasks t ON t.id = g.task_id"
            " WHERE g.project_key = ? AND g.metric = ? AND t.status = 'done' ORDER BY g.id",
            (project_key, metric),
        ).fetchall()
    if not rows:
        return None
    start = rows[0]["start_value"]
    if start is None or current is None:
        return {"done": len(rows), "start": start, "delta": None, "moved": "unknown"}
    delta = int(current) - int(start)
    moved = "up" if delta > 0 else ("down" if delta < 0 else "flat")
    return {"done": len(rows), "start": int(start), "delta": delta, "moved": moved}


def shown(metric: str, value: int | None) -> str:
    """A number of a metric as a person reads it: revenue in whole units, not cents."""
    if value is None:
        return "no data"
    return str(round(value / 100)) if metric == "revenue_7d" else str(value)


def open_tasks(project_key: str, metric: str) -> list[dict]:
    """The tasks a goal turned into that are still being worked on, oldest first."""
    marks = ", ".join("?" for _ in OPEN_TASK_STATUSES)
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT g.task_id, g.role, t.status FROM goal_tasks g JOIN tasks t ON t.id = g.task_id"
            " WHERE g.project_key = ? AND g.metric = ? AND t.status IN (" + marks + ")"
            " ORDER BY g.id",
            (project_key, metric, *OPEN_TASK_STATUSES),
        ).fetchall()
    return [dict(r) for r in rows]


def _seat_for(project_key: str, role: str) -> int | None:
    """The member of the business whose role names ``role``, or None when there is none."""
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT id FROM team_members WHERE project_slug = ? AND status != 'retired'"
            " AND LOWER(COALESCE(role, '')) LIKE ? ORDER BY id LIMIT 1",
            (project_key, "%" + role + "%"),
        ).fetchone()
    return int(row["id"]) if row else None


def plan_all(*, now: int | None = None) -> dict:
    """Plan the work of every business that has a goal: the weekly job.

    Nobody has to press "plan work" for a goal that is behind to become work.
    A business whose goals cannot be read is skipped, and the others still get
    their tasks; a goal that already has its open tasks gets no second ones.
    """
    keys = sorted({str(g["project_key"]) for g in list_goals()})
    created: dict[str, int] = {}
    skipped: list[str] = []
    for key in keys:
        try:
            made = plan_work(key, now=now)
        except Exception:                             # noqa: BLE001 - one business does not stop the rest
            skipped.append(key)
            continue
        if made:
            created[key] = len(made)
    return {"businesses": len(keys), "created": created, "skipped": skipped}


def plan_work(project_key: str, *, now: int | None = None) -> list[dict]:
    """Turn every goal the business is behind on into one task per role.

    A goal that is met, or has no data, gets no task; a goal that already has
    an open task for a role gets no second one. Each prompt starts with the
    number the task moves, and the number at that moment is kept in
    ``goal_tasks``. The tasks are queued, not run.
    """
    key = (project_key or "").strip()
    if not key:
        raise ValueError("project_key is required")
    now = int(time.time()) if now is None else now
    created: list[dict] = []
    for goal in progress(key, now=now):
        if goal["status"] != "behind":
            continue
        metric = goal["metric"]
        busy = {t["role"] for t in goal["tasks"]}
        for role, title, ask in PLAYS.get(metric, ()):
            if role in busy:
                continue
            prompt = (
                "The number this task moves: " + goal["label"] + " ("
                + shown(metric, goal["current"]) + " of " + shown(metric, goal["target"]) + ").\n\n"
                + ask + "\n\nBusiness: " + key + "."
            )
            full_title = goal["label"] + ": " + title
            task_id = db.create_task(key, full_title, prompt,
                                     agent_member_id=_seat_for(key, role), created_by="goal")
            with db.get_connection() as conn:
                conn.execute(
                    "INSERT INTO goal_tasks (project_key, metric, role, task_id, start_value, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (key, metric, role, task_id, goal["current"], now),
                )
                conn.commit()
            created.append({"task_id": task_id, "metric": metric, "role": role, "title": full_title})
    return created


def finished_since(since: int) -> list[dict]:
    """The tasks of the goals that finished since a moment, oldest first.

    Finished is done, waiting for the owner's approval, or failed: what the
    work came to, as the morning briefing tells it.
    """
    marks = ", ".join("?" for _ in FINISHED_TASK_STATUSES)
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT g.task_id, g.project_key, g.metric, t.title, t.status FROM goal_tasks g"
            " JOIN tasks t ON t.id = g.task_id"
            " WHERE t.status IN (" + marks + ") AND t.updated_at >= ?"
            " ORDER BY t.updated_at, g.id",
            (*FINISHED_TASK_STATUSES, int(since)),
        ).fetchall()
    return [dict(r) for r in rows]


def runs_per_day() -> int:
    """How many tasks of the goals may start by themselves in one day."""
    raw = (os.environ.get("GOAL_RUNS_PER_DAY") or "").strip()
    if not raw:
        return RUNS_PER_DAY
    try:
        return max(0, int(raw))
    except ValueError:
        return RUNS_PER_DAY


def runs_today(*, now: int | None = None) -> int:
    """How many runs of the tasks of the goals started since midnight, failed ones included."""
    stamp = int(time.time()) if now is None else now
    midnight = dt.datetime.fromtimestamp(stamp).replace(hour=0, minute=0, second=0, microsecond=0)
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM runs r JOIN goal_tasks g ON g.task_id = r.task_id"
            " WHERE r.started_at >= ?",
            (int(midnight.timestamp()),),
        ).fetchone()
    return int(row["n"])


def run_next(*, now: int | None = None) -> dict:
    """Start the oldest queued task of a goal, if the day still allows one.

    One task per call, and the run goes on in the background, so the
    scheduler is never held while an agent works. A task that cannot start at
    all is marked ``error``, so it does not block the ones behind it; a task
    whose provider would be the mock stays queued until a model is set up.
    """
    from . import orchestrator

    cap = runs_per_day()
    used = runs_today(now=now)
    out: dict = {"cap": cap, "used": used, "started": None, "reason": ""}
    if used >= cap:
        out["reason"] = "the runs of the day are used" if cap else "the runs are off"
        return out
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT g.task_id FROM goal_tasks g JOIN tasks t ON t.id = g.task_id"
            " WHERE t.status = 'queued' ORDER BY g.id LIMIT 1"
        ).fetchone()
    if row is None:
        out["reason"] = "no task is queued"
        return out
    task_id = int(row["task_id"])
    task = db.get_task(task_id) or {}
    try:
        provider = orchestrator._resolve_agent_ex(task)[0]
    except ValueError:
        provider = ""                                 # run_task says why, below
    if provider == "mock" and (os.environ.get("BRAIN_PROVIDER") or "").strip().lower() != "mock":
        out["reason"] = NO_MODEL
        return out
    result = orchestrator.run_task(task_id, sync=False)
    if not result.get("ok"):
        # Never over a run that another process claimed in the meantime.
        still = str((db.get_task(task_id) or {}).get("status") or "")
        if not result.get("run_id") and still == "queued":
            db.update_task(task_id, status="error")
        out["reason"] = str(result.get("error") or "the task did not start")[:200]
        return out
    out["started"] = task_id
    out["used"] = used + 1
    return out

"""The trend of the loop: the numbers of the loop, kept over time.

Every number of the loop used to be a snapshot: the share of the tasks that
came through on their own, the number of evals that pass, the rules that are
active, the tasks that are ``done``. Those numbers are true today and there
is no "last month" to compare them with, so nobody can say whether the loop
is getting better or worse — and a loop that cannot be measured over time
cannot be improved on purpose.

This module is the last piece of the loop's own bookkeeping: it **keeps** the
numbers of every night and puts the ones of today next to the ones of the
past.

**The numbers are the numbers the loop already keeps.** The unit is the
report of the night (``ops_dashboard/night.py``, task #177): the sessions
that ran, the tasks that closed, the ones a hand had to carry, the rules
that were retired, the jobs that ran and what the night cost. Nothing is
measured twice and nothing new is invented: the trend is the same numbers,
read again a week later.

**The past is not rewritten.** A night is written once, when it is over, and
the row of a night that is already there is never touched: a task that was
rescued by hand the week before last is still a rescue the week before last.
The write is an ``INSERT OR IGNORE`` on the day of the night, so a night
that is written twice keeps the numbers it had the first time.

**A week with nothing is a week with nothing.** It is not a week with a rate
of zero and it is not left out of the trend either: the week is in the trend
with its numbers at zero and without a rate, because there was nothing to
measure. A night that could not be written is not the same thing: it is said
out loud, and the week says which night is missing.

**The night does not become a chore that can fail.** The numbers are written
by the tick that already runs at night, and a night that cannot be written
says so (in the run of the job and in the trend) — the night still counts.

Where the numbers come from: the report of the night, which is built from the
database for the night it is about (``ops_dashboard/night.py``). Where they
are kept: ``loop_nights``, one row per night (see ``migrations.py``).
"""
from __future__ import annotations

import datetime as dt
import logging
import time
from typing import Any

from . import db

log = logging.getLogger("conductloop.trend")

# The table where the numbers of every night are kept.
TABLE = "loop_nights"

# How many nights one run writes down. A tick that was asleep for a while
# catches up, but it does not go back to the beginning of time.
MAX_CATCH_UP = 31

# How many weeks the trend shows by default.
DEFAULT_WEEKS = 8

# The numbers of the loop for one night. They are the numbers of the report
# of the night, one by one: nothing else is measured here.
_NUMBERS = (
    "sessions_ran",
    "sessions_closed",
    "sessions_failed",
    "tasks_closed",
    "tasks_rescued",
    "tasks_failed",
    "tasks_waiting",
    "rules_retired",
    "rules_measured",
    "jobs_ran",
    "jobs_failed",
    "cost_cents",
)

# The counters that say whether the night had anything in it. The cost is not
# one of them: a night that only cost something did not happen.
_COUNTERS = tuple(name for name in _NUMBERS if name != "cost_cents")


# ── the numbers of one night ───────────────────────────────────────────────

def _as_date(value: dt.date | str) -> dt.date:
    """The day of a night, as a date (a string of the day is accepted)."""
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str):
        return dt.date.fromisoformat(value.strip()[:10])
    raise ValueError("the night must be a date")


def numbers_of(report: dict) -> dict[str, float]:
    """The numbers of the loop for one night, out of the report of the night.

    The report is the unit: this only reads it, so the night and the trend
    never disagree about what a night was.
    """
    sessions = report.get("sessions") or {}
    tasks = report.get("tasks") or {}
    rules = report.get("rules") or {}
    jobs = report.get("jobs") or {}
    return {
        "sessions_ran": int(sessions.get("ran") or 0),
        "sessions_closed": int(sessions.get("closed") or 0),
        "sessions_failed": int(sessions.get("failed") or 0),
        "tasks_closed": int(tasks.get("closed") or 0),
        "tasks_rescued": int(tasks.get("rescued") or 0),
        "tasks_failed": int(tasks.get("failed") or 0),
        "tasks_waiting": int(tasks.get("waiting") or 0),
        "rules_retired": int(rules.get("retired") or 0),
        "rules_measured": int(rules.get("measured") or 0),
        "jobs_ran": int(jobs.get("ran") or 0),
        "jobs_failed": int(jobs.get("failed") or 0),
        "cost_cents": round(float(report.get("cost_cents") or 0.0), 4),
    }


def _is_empty(report: dict, numbers: dict[str, float]) -> bool:
    """Whether the night had nothing in it.

    The report says so itself (``empty``); when it does not say it, the
    counters say it: no session ran, no task ended, no job ran, no rule was
    measured or retired.
    """
    if "empty" in report:
        return bool(report.get("empty"))
    return not any(float(numbers.get(name) or 0) for name in _COUNTERS)


# ── keeping the numbers ────────────────────────────────────────────────────

def _ensure_table(conn) -> None:
    """The table of the nights, if the database has not run the migration.

    The migration is what creates it (``migrations.py``); this is only the
    net under it, for a database that is half installed (a copy of an old
    one, a test that did not run the migrations).
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS loop_nights ("
        "  night TEXT PRIMARY KEY,"
        "  sessions_ran INTEGER NOT NULL DEFAULT 0,"
        "  sessions_closed INTEGER NOT NULL DEFAULT 0,"
        "  sessions_failed INTEGER NOT NULL DEFAULT 0,"
        "  tasks_closed INTEGER NOT NULL DEFAULT 0,"
        "  tasks_rescued INTEGER NOT NULL DEFAULT 0,"
        "  tasks_failed INTEGER NOT NULL DEFAULT 0,"
        "  tasks_waiting INTEGER NOT NULL DEFAULT 0,"
        "  rules_retired INTEGER NOT NULL DEFAULT 0,"
        "  rules_measured INTEGER NOT NULL DEFAULT 0,"
        "  jobs_ran INTEGER NOT NULL DEFAULT 0,"
        "  jobs_failed INTEGER NOT NULL DEFAULT 0,"
        "  cost_cents REAL NOT NULL DEFAULT 0,"
        "  empty INTEGER NOT NULL DEFAULT 0,"
        "  created_at INTEGER NOT NULL)")


def record_night(night_date: dt.date | str, report: dict | None = None) -> dict:
    """Write down the numbers of one night.

    The report of the night is built when it is not given, so the numbers are
    the ones the night report shows.

    **A night is written once.** The row of a night that is already there is
    never rewritten: the numbers of a night that is over are the numbers it
    had, and a second write of the same night says so instead of changing
    them.
    """
    day = _as_date(night_date)
    if report is None:
        from . import night

        report = night.build_report(day)
    numbers = numbers_of(report)
    empty = _is_empty(report, numbers)
    now = int(time.time())
    columns = ", ".join(_NUMBERS)
    marks = ", ".join("?" for _ in _NUMBERS)
    values = [numbers[name] for name in _NUMBERS]
    try:
        with db.db() as conn:
            _ensure_table(conn)
            cur = conn.execute(
                "INSERT OR IGNORE INTO loop_nights (night, " + columns +
                ", empty, created_at) VALUES (?, " + marks + ", ?, ?)",
                [day.isoformat(), *values, 1 if empty else 0, now])
            written = cur.rowcount == 1
    except Exception as e:
        log.warning("the numbers of the night %s could not be written: %s", day, e)
        return {"night": day.isoformat(), "written": False, "note": str(e),
                **numbers}
    out: dict[str, Any] = {"night": day.isoformat(), "written": written,
                            "already_written": not written, "empty": empty,
                            **numbers}
    if not written:
        # The night was already written: the numbers it has are the ones on
        # the row, not the ones this call brought.
        stored = stored_nights(limit=1)
        if stored and stored[0]["night"] == day.isoformat():
            out.update({name: stored[0][name] for name in _NUMBERS})
    return out


def stored_nights(limit: int = 400) -> list[dict]:
    """The nights that are written down, the newest first."""
    numbers_sql = ", ".join(_NUMBERS)
    try:
        with db.db() as conn:
            _ensure_table(conn)
            rows = conn.execute(
                "SELECT night, " + numbers_sql + ", empty, created_at "
                "FROM loop_nights ORDER BY night DESC LIMIT ?", (int(limit),)).fetchall()
    except Exception as e:
        log.warning("the nights could not be read: %s", e)
        return []
    out: list[dict] = []
    for row in rows:
        item = {k: row[k] for k in ("night", *(_NUMBERS), "empty", "created_at")}
        item["empty"] = bool(item.get("empty"))
        out.append(item)
    return out


def last_recorded_night() -> dt.date | None:
    """The newest night that is written down (None when there is none)."""
    nights = stored_nights(limit=1)
    if not nights:
        return None
    try:
        return dt.date.fromisoformat(str(nights[0]["night"]))
    except ValueError:
        return None


def record_missing_nights(today: dt.date | None = None,
                           max_nights: int = MAX_CATCH_UP) -> dict:
    """Write down the nights that are over and are not written down yet.

    The tick of the night calls this. It writes the night of yesterday, and
    when the tick was late (the Mac was asleep, the app was closed) it
    catches up with the nights in between, one by one, so the trend has no
    hole where a night happened.

    A night that was already written is left alone: the past is not
    rewritten.
    """
    today = today or dt.date.today()
    last_night = today - dt.timedelta(days=1)      # the night that is over
    last = last_recorded_night()
    if last is None:
        # The loop starts keeping its numbers now: the first night it writes
        # down is the last one that is over.
        days = [last_night]
    else:
        days = []
        day = last + dt.timedelta(days=1)
        while day <= last_night and len(days) < max_nights:
            days.append(day)
            day += dt.timedelta(days=1)
        if len(days) >= max_nights:
            # Too far behind: the newest nights are the ones that count.
            days = days[-max_nights:]
    written: list[dict] = []
    for day in days:
        written.append(record_night(day))
    failed = [n for n in written
              if not n.get("written") and not n.get("already_written")]
    return {
        "nights": written,
        "written": sum(1 for n in written if n.get("written")),
        "already": sum(1 for n in written if n.get("already_written")),
        "failed": failed,
    }


# ── the trend ──────────────────────────────────────────────────────────────

def _week_of(day: dt.date) -> tuple[int, int, dt.date, dt.date]:
    """The week of a day: the ISO week and the Monday and Sunday of it."""
    iso = day.isocalendar()
    monday = day - dt.timedelta(days=day.weekday())
    return int(iso[0]), int(iso[1]), monday, monday + dt.timedelta(days=6)


def _share(closed: int, rescued: int) -> float | None:
    """The share of the tasks that came through on their own.

    ``None`` when no task closed: a week with nothing is not a week with a
    rate of zero.
    """
    if closed <= 0:
        return None
    return round(100.0 * (closed - rescued) / closed, 1)


def weekly_trend(weeks: int = DEFAULT_WEEKS, today: dt.date | None = None) -> dict:
    """The trend of the loop, week by week.

    Every week of the trend carries the numbers of the week (the tasks that
    closed, the ones a hand had to carry, the sessions, the jobs, the cost),
    the share of the tasks that came through on their own and how the week
    compares with the one before: **more rescues is a worse week**.

    The weeks are in order, from the oldest to the newest, so the trend is
    read forward in time. The weeks with nothing are in the trend too, with
    their numbers at zero and without a rate.
    """
    try:
        weeks = int(weeks)
    except (TypeError, ValueError):
        weeks = DEFAULT_WEEKS
    weeks = max(1, min(52, weeks))
    nights = stored_nights(limit=2000)
    # The weeks of the nights, from the oldest to the newest.
    buckets: dict[tuple[int, int], dict] = {}
    for night in nights:
        day = _as_date(night["night"])
        year, number, monday, sunday = _week_of(day)
        key = (year, number)
        bucket = buckets.setdefault(key, {
            "year": year, "week": number, "start": monday.isoformat(),
            "end": sunday.isoformat(), "nights": [], "missing": [],
            **{name: 0 for name in _NUMBERS},
        })
        bucket["nights"].append(night["night"])
        for name in _NUMBERS:
            bucket[name] += float(night.get(name) or 0)
    # The nights that are missing between the first and the last one that are
    # written down: a night that could not be written is not a night with
    # nothing, and the week says which one is missing.
    if nights:
        first = _as_date(nights[-1]["night"])
        last = _as_date(nights[0]["night"])
        day = first
        while day <= last:
            year, number, monday, sunday = _week_of(day)
            key = (year, number)
            if key in buckets and day.isoformat() not in buckets[key]["nights"]:
                buckets[key]["missing"].append(day.isoformat())
            day += dt.timedelta(days=1)
    out: list[dict] = []
    for key in sorted(buckets):
        bucket = buckets[key]
        closed = int(bucket["tasks_closed"])
        rescued = int(bucket["tasks_rescued"])
        # The counters of a week are whole things: the cost is the only
        # number of the week that can have decimals.
        for name in _COUNTERS:
            bucket[name] = int(bucket[name])
        bucket["cost_cents"] = round(float(bucket["cost_cents"]), 4)
        bucket["closed"] = closed
        bucket["rescued"] = rescued
        bucket["share"] = _share(closed, rescued)
        bucket["nights_count"] = len(bucket["nights"])
        bucket["missing_nights"] = sorted(bucket["missing"])
        bucket["nothing"] = (closed == 0 and not bucket["sessions_ran"]
                             and not bucket["jobs_ran"]
                             and not bucket["rules_measured"]
                             and not bucket["rules_retired"]
                             and not bucket["missing"])
        out.append(bucket)
    # The direction of every week: against the week before it that had
    # something to measure.
    previous: dict | None = None
    for week in out:
        week["rescued_previous"] = previous["rescued"] if previous else None
        week["share_previous"] = previous["share"] if previous else None
        if week["share"] is None:
            week["direction"] = "nothing" if week["nothing"] else "unknown"
            week["reason"] = "nothing" if week["nothing"] else "no_tasks"
            week["compared_with"] = None
        elif previous is None:
            week["direction"] = "unknown"
            week["reason"] = "no_comparison"
            week["compared_with"] = None
        else:
            week["compared_with"] = previous["start"]
            if week["rescued"] > previous["rescued"]:
                week["direction"] = "worse"
                week["reason"] = "more_rescues"
            elif week["rescued"] < previous["rescued"]:
                week["direction"] = "better"
                week["reason"] = "fewer_rescues"
            elif previous["share"] is None:
                week["direction"] = "unknown"
                week["reason"] = "no_comparison"
            elif week["share"] > previous["share"]:
                week["direction"] = "better"
                week["reason"] = "higher_share"
            elif week["share"] < previous["share"]:
                week["direction"] = "worse"
                week["reason"] = "lower_share"
            else:
                week["direction"] = "flat"
                week["reason"] = "same"
        if week["share"] is not None:
            previous = week
    # The newest weeks are the ones the panel shows.
    shown = out[-weeks:]
    return {
        "generated_at": int(time.time()),
        "weeks": shown,
        "weeks_total": len(out),
        "nights": nights,
        "nights_count": len(nights),
        "first_night": nights[-1]["night"] if nights else None,
        "last_night": nights[0]["night"] if nights else None,
        "has_trend": len(out) >= 2,
    }

"""Cron parsing and next-run computation for the scheduler.

The scheduler asks two questions about a schedule:

* does this expression match *this* minute? (``cron_matches``)
* when was the last time it would have fired? (``previous_occurrence``)

Both are answered here, in pure functions over a string and a
``datetime``: no database, no provider, no import of the rest of the
app. That keeps the arithmetic of a cron expression - the part that is
easy to get wrong and hard to read - in one place, testable on its own.

``ops_dashboard/scheduler.py`` re-exports every name of this module, so
every caller that reached for ``scheduler._cron_matches`` (or for
``scheduler.previous_occurrence``, ``scheduler.slot_missed``,
``scheduler.last_slot``, ``scheduler.GRACE``) keeps working unchanged.

The syntax is the standard 5-field cron: minute, hour, day-of-month,
month, day-of-week. A field takes ``*``, ``N``, ``N-M``, ``N,M``,
``*/N`` and ``N/N`` (from N, every N, up to the maximum of the field).
The day-of-week field also takes the names of the days (``MON`` to
``SUN``).
"""
from __future__ import annotations

from datetime import datetime, timedelta

__all__ = [
    "CRON_BOUNDS",
    "CRON_DOW_NAMES",
    "GRACE",
    "allowed",
    "cron_dow_value",
    "cron_matches",
    "cron_value",
    "last_slot",
    "match_field",
    "previous_occurrence",
    "slot_missed",
]

# Standard cron day-of-week numbering: 0 and 7 are Sunday, 1 is Monday.
# The old implementation used Python's weekday() (Monday=0), so every cron
# expression written anywhere else meant a different day, and name ranges
# like "MON-FRI" never matched at all. Fixed 2026-10-23.
CRON_DOW_NAMES = {
    "SUN": 0, "MON": 1, "TUE": 2, "WED": 3,
    "THU": 4, "FRI": 5, "SAT": 6,
}

# Bounds per field: minute, hour, day-of-month, month, day-of-week.
CRON_BOUNDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 6))

# How long a job has to run its slot before it counts as late, and before it
# is worth catching up. The scheduler ticks every 30 seconds, so this is
# generous: it is there for the tick that arrives late, not for a job that
# stopped.
GRACE = 600


def allowed(field: str, bounds: tuple[int, int], dow_field: bool = False) -> list[int]:
    """Every value of a cron field that matches it, in order."""
    lo, hi = bounds
    return [v for v in range(lo, hi + 1)
            if match_field(field, v, dow_field=dow_field, bounds=bounds)]


def previous_occurrence(expr: str, now: datetime) -> datetime | None:
    """The last time a cron expression would have fired, at or before `now`.

    This is what tells a job that missed its slot from a job that is simply
    not due yet. Guessing the period from the expression ("every hour", "every
    day") is not enough: a monthly job (``0 8 1 * *``) is not late because ten
    days passed, and a job every five minutes (``*/5 * * * *``) is not late
    because an hour passed.

    None when the expression never fires (or cannot be understood): then
    nothing can be said about it being late.
    """
    try:
        fields = expr.split()
        if len(fields) != 5:
            return None
        minute_f, hour_f, dom_f, month_f, dow_f = fields
        minutes = allowed(minute_f, CRON_BOUNDS[0])
        hours = allowed(hour_f, CRON_BOUNDS[1])
        if not minutes or not hours:
            return None
        dom_restricted = dom_f.strip() != "*"
        dow_restricted = dow_f.strip() != "*"
        day = now.date()
        # A year is more than enough to find the previous occurrence of any
        # expression that fires at all (the longest gap is a yearly one).
        for _ in range(400):
            dom_ok = match_field(dom_f, day.day, bounds=CRON_BOUNDS[2])
            month_ok = match_field(month_f, day.month, bounds=CRON_BOUNDS[3])
            dow_ok = match_field(dow_f, (day.weekday() + 1) % 7,
                                 dow_field=True, bounds=CRON_BOUNDS[4])
            # Standard cron: when BOTH day-of-month and day-of-week are
            # restricted, the job fires if EITHER of them matches.
            if dom_restricted and dow_restricted:
                day_ok = dom_ok or dow_ok
            else:
                day_ok = dom_ok and dow_ok
            if day_ok and month_ok:
                for hour in reversed(hours):
                    for minute in reversed(minutes):
                        cand = datetime(day.year, day.month, day.day, hour, minute)
                        if cand <= now:
                            return cand
            day -= timedelta(days=1)
        return None
    except Exception:
        return None


def cron_dow_value(now: datetime) -> int:
    """Day of week in standard cron numbering (Sunday=0, Monday=1)."""
    return (now.weekday() + 1) % 7


def cron_value(token: str, dow_field: bool) -> int | None:
    """Parse one cron field token (a number, or a day name) into a value."""
    token = token.strip()
    if not token:
        return None
    if dow_field:
        named = CRON_DOW_NAMES.get(token.upper())
        if named is not None:
            return named
    try:
        n = int(token)
    except ValueError:
        return None
    if dow_field and n == 7:
        return 0  # standard cron: 7 is Sunday too
    return n


def cron_matches(expr: str, now: datetime) -> bool:
    """Match a 5-field cron expression against `now`. Supports *, */N, N, N-M, N,M."""
    try:
        fields = expr.split()
        if len(fields) != 5:
            return False
        minute, hour, dom, month, dow = fields
        vals = [now.minute, now.hour, now.day, now.month, cron_dow_value(now)]
        minute_ok, hour_ok, dom_ok, month_ok, dow_ok = (
            match_field(f, v, dow_field=(i == 4), bounds=CRON_BOUNDS[i])
            for i, (f, v) in enumerate(zip(fields, vals))
        )
        # Standard cron: when BOTH day-of-month and day-of-week are restricted
        # (not "*"), the job fires if EITHER of them matches.
        if dom.strip() != "*" and dow.strip() != "*":
            day_ok = dom_ok or dow_ok
        else:
            day_ok = dom_ok and dow_ok
        return bool(minute_ok and hour_ok and month_ok and day_ok)
    except Exception:
        return False


def match_field(field: str, value: int, dow_field: bool = False,
                bounds: tuple[int, int] = (0, 59)) -> bool:
    """Match a single cron field. value: minute 0-59, hour 0-23, dom 1-31, month 1-12, dow 0-6 (Sun=0)."""
    lo, hi = bounds
    for part in field.split(","):
        part = part.strip()
        if not part:
            continue
        step = 1
        base = part
        if "/" in part:
            base, step_s = part.split("/", 1)
            try:
                step = int(step_s)
            except ValueError:
                continue
            if step <= 0:
                continue
        base = base.strip()
        # A range of names ("MON-FRI") can name a day that is not a day: the
        # value is then nothing, and the part matches nothing.
        start: int | None = None
        end: int | None = None
        if base == "*":
            start, end = lo, hi
        elif "-" in base:
            lo_s, hi_s = base.split("-", 1)
            start = cron_value(lo_s, dow_field)
            end = cron_value(hi_s, dow_field)
            if start is None or end is None:
                continue
        else:
            v = cron_value(base, dow_field)
            if v is None:
                continue
            # "5/2" means "from 5, every 2, up to the field maximum".
            start, end = (v, hi) if step > 1 else (v, v)
        if start is None or end is None:
            continue
        if start < lo or end > hi or start > end:
            continue
        if not (start <= value <= end):
            continue
        if (value - start) % step == 0:
            return True
    return False


def slot_missed(spec: str, last_run_at: int, now: int) -> bool:
    """Whether the job missed a slot it should have run in.

    The question is not "how long ago did it run" but "was there a time it
    should have run and did not". The schedule says when that was: a job
    every five minutes is not late because an hour passed, and a monthly
    job is not late because ten days passed.

    The grace period is for the scheduler ticking half a minute late, not
    for a job that stopped.
    """
    slot = last_slot(spec, now)
    if slot is None:
        # The schedule says nothing (or cannot be understood): nothing can be
        # said about it being late.
        return False
    return int(last_run_at) < int(slot.timestamp())


def last_slot(spec: str, now: int) -> datetime | None:
    """The slot the job should have served by now, if any.

    This is the occurrence the cron had *before* the grace: the job that
    owes work is the one whose turn came and went more than half a minute
    ago.
    """
    when = datetime.fromtimestamp(max(0, int(now) - GRACE))
    return previous_occurrence(spec, when)

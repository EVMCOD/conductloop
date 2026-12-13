"""The cap of the day: the money of the loop is the money of the app.

The person sets **one** cap for the work the app does without them: the
budget of the app (``agent_jobs.app_budget_cents()``). It is the cap of the
day, and every part of the loop obeys it:

* the sessions of the loop carry it as their budget, so a session stops
  itself before it spends more than the day allows;
* a session that does not fit in what is left of the cap does not start: it
  **waits**, with the reason in its timeline, and the work is kept;
* the jobs of the agent spend the same money: the cap is one account, not
  two (task #179).

**The cap is per day and it is not a promise for the past.** What was
already spent is already spent: the day starts from there, and what is left
is what the loop may still spend.

The number the cap is made of is the money of the sessions: every event of
a session carries the cost of its turn (``sessions/store.py``). The runs of
the agent that never opened a session are counted too — a run of the agent
with a session is the money of that session, and it is not counted twice.
"""
from __future__ import annotations

import datetime as dt
import logging
import time

log = logging.getLogger("conductloop.loop_budget")

# The reason the loop waits. The words are the ones the panel shows as they
# are: the same ones the jobs of the agent use for the cap of the app.
SPENT = "the budget of the app is spent"

# The reason a session that carries no budget at all cannot start while the
# day has a cap: it would spend without a cap. It is a session that was
# opened before the person set the cap, so it is given the cap of the day
# before it starts (see `routes_sessions.start_or_wait`).
UNBOUNDED = "the session carries no budget of the day"


# ── the cap ──────────────────────────────────────────────────────────────────

def cap_cents() -> int:
    """The cap of the day: the budget of the app, the one the person sets.

    Zero means no cap: nothing is capped, and the sessions of the loop keep
    the budget they come with (a token plan costs nothing per token).
    """
    from . import agent_jobs

    return agent_jobs.app_budget_cents()


def _midnight(now: int | None = None) -> int:
    """The first minute of the day, in the clock of this machine."""
    stamp = int(now if now is not None else time.time())
    midnight = dt.datetime.fromtimestamp(stamp).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(midnight.timestamp())


# ── the money of the day ─────────────────────────────────────────────────────

def spent_cents(now: int | None = None) -> float:
    """What the day has spent, in cents: the same money for the whole loop.

    The sessions of the day (what their turns cost) and the runs of the
    agent of the day that never opened a session. A run of the agent with a
    session is the money of that session: it is not counted twice.
    """
    start = _midnight(now)
    total = 0.0
    try:
        from .sessions.store import SessionStore

        total += SessionStore().spent_since(start)
    except Exception:
        log.warning("the money of the sessions could not be read", exc_info=True)
    try:
        from . import agent_jobs

        total += agent_jobs.spent_without_session_since(start)
    except Exception:
        log.warning("the money of the runs of the agent could not be read", exc_info=True)
    return float(total)


def left_cents(now: int | None = None) -> float:
    """What is left of the cap of the day, in cents.

    Zero when there is no cap: nothing is capped, so nothing is left to
    spend against a cap that does not exist.
    """
    cap = cap_cents()
    if cap <= 0:
        return 0.0
    return max(0.0, float(cap) - spent_cents(now))


def state(now: int | None = None) -> dict:
    """The cap of the day, what has been spent and what is left.

    This is what the panel shows: the number the person set, the number the
    day cost and the number that is left.
    """
    cap = cap_cents()
    spent = spent_cents(now)
    left = max(0.0, float(cap) - spent) if cap > 0 else 0.0
    return {
        "cap_cents": int(cap),
        "spent_cents": round(float(spent), 2),
        "left_cents": round(float(left), 2),
        "spent": bool(cap > 0 and spent >= cap),
        "reason": SPENT if (cap > 0 and spent >= cap) else "",
    }


# ── what a session of the loop carries ───────────────────────────────────────

def budget_for(own_cents: int, *, now: int | None = None) -> int:
    """The budget a session of the loop carries: the cap of the app.

    A session that comes with no budget of its own (0 means "no limit")
    carries what is left of the cap of the app: the day cannot cost more
    than the person allowed. A session that comes with one keeps it — and
    it only starts when it fits in what is left of the day, so the cap is
    the cap of the day and not a promise for the money that is already
    spent.
    """
    cap = cap_cents()
    own = max(0, int(own_cents or 0))
    if cap <= 0:
        # The person set no cap: the session keeps the budget it came with.
        return own
    left = int(left_cents(now))
    if own > 0:
        # The session asks for this much. It keeps it, and it waits when it
        # does not fit in what is left of the day (see `reason_for`).
        return own
    return left if left > 0 else int(cap)


def reason_for(session: dict | None = None, *, now: int | None = None) -> str:
    """Why a session of the loop must not start, or an empty string.

    The cap of the app is the cap of the day: a session that does not fit
    in what is left of it does not start. It waits — it does not fail.
    """
    cap = cap_cents()
    if cap <= 0:
        return ""      # the person set no cap: nothing is capped
    left = left_cents(now)
    if left <= 0:
        return SPENT   # the day is over: the loop waits for the next one
    budget = int((session or {}).get("budget_cost_cents") or 0)
    if budget <= 0:
        return UNBOUNDED   # a session with no limit must not spend while the day has a cap
    if budget > left:
        return SPENT   # the session would pass the cap of the day
    return ""

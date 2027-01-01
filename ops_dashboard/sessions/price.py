"""The price of a task: what it cost in cents and in minutes (task #309).

The product knows what a **session** cost (the columns of its turns) and,
since task #306, how long each of its turns took. It does not know what a
**task** cost: the queue, the cards and the reports of the loop talk about
tasks, and the money and the minutes are written on the session.

A task is the unit of work of the loop, so it is the unit of its price too.
The price of a task is what it cost in cents (the cost of its events, which
the store writes down) and in minutes (the time between its own events, the
same rule as the trace: the time until the next thing happened).

Two numbers, and the second one is what makes the first one readable: a
task that cost 12 cents in 3 minutes and a task that cost 12 cents in 40
minutes are not the same task.

It never raises: a task whose timeline cannot be read is a task with no
price, not a failure of the page.
"""
from __future__ import annotations

from typing import Any

from . import limits

# The kinds of event that are work: a turn of the model or a tool.
WORK_KINDS = ("llm.turn", "tool.run", "tool.read", "tool.edit", "tool.write")

# The price of nothing.
EMPTY = {"cents": 0.0, "seconds": 0, "turns": 0, "tools": 0, "events": 0,
         "per_minute_cents": None, "currency": limits.BUDGET_CURRENCY}


def _price(events: list[dict[str, Any]]) -> dict[str, Any]:
    """The price of a list of events, in the order they happened."""
    out: dict[str, Any] = dict(EMPTY)
    if not events:
        return out
    out["cents"] = round(sum(float(e.get("cost_cents_est") or 0.0) for e in events), 4)
    out["events"] = len(events)
    out["turns"] = sum(1 for e in events if str(e.get("kind") or "") == "llm.turn")
    out["tools"] = sum(1 for e in events
                       if str(e.get("kind") or "") in WORK_KINDS and str(e.get("kind")) != "llm.turn")
    # The time of the task: the time from each of its events to the next
    # thing that happened (the same rule as the trace of a session).
    seconds = 0
    for index, event in enumerate(events):
        at = int(event.get("created_at") or 0)
        following = events[index + 1] if index + 1 < len(events) else None
        if following is not None:
            seconds += max(0, int(following.get("created_at") or 0) - at)
    out["seconds"] = seconds
    if seconds > 0:
        out["per_minute_cents"] = round(out["cents"] * 60.0 / seconds, 4)
    return out


def prices_of_session(store: Any, session_id: int, *,
                      limit: int = 1000) -> dict[int, dict[str, Any]]:
    """The price of every task of a session, by the id of the task.

    The events of the session are read once and grouped by the task they
    belong to. A task with no events has no price (and not a price of
    zero: it is a task that never did anything).
    """
    out: dict[int, dict[str, Any]] = {}
    try:
        events = store.list_events(int(session_id), limit=max(1, min(int(limit), 1000)))
    except Exception:
        return out
    grouped: dict[int, list[dict[str, Any]]] = {}
    for event in events:
        tid = event.get("task_id")
        if tid is None:
            continue
        try:
            key = int(tid)
        except (TypeError, ValueError):
            continue
        grouped.setdefault(key, []).append(event)
    for key, items in grouped.items():
        out[key] = _price(items)
    return out


def price_of_task(store: Any, task_id: int, session_id: int | None = None) -> dict[str, Any]:
    """The price of one task.

    The session is needed because the time of a task is the time until the
    next thing happened in it; without it, only the money can be said.
    """
    try:
        tid = int(task_id)
    except (TypeError, ValueError):
        return dict(EMPTY)
    if session_id is None:
        try:
            task = store.get_task(tid)
        except Exception:
            return dict(EMPTY)
        session_id = task.get("owner_session_id") or task.get("assigned_session_id")
    if not session_id:
        return dict(EMPTY)
    prices = prices_of_session(store, int(session_id))
    return prices.get(tid, dict(EMPTY))

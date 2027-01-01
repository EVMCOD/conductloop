"""The trace of a session: what it did, how long it took, what it cost.

The timeline of a session is already written down: every turn of the model
and every tool is an event of ``session_events``, with its second, its
tokens and its cost. **Nothing read it.** The page of the sessions showed
the raw list of events, and the product knew what a session cost in cents
but not where its minutes went: a session of the night of 30 December 2026
had 207 turns and 118 tools, and no one could say which of them took the
time.

This module is that reading. A **span** is one of those events with the
time it took: the time from the moment it was written to the moment the
next thing happened. It is a derived time (the event does not know how long
it lasted) and it is labelled as such: the number is the time between two
things, not the duration of a turn.

The answer is the observability answer of the field (Langfuse, Braintrust)
at the layer of a person instead of the layer of a team: one window, one
session, what it did and what it cost.
"""
from __future__ import annotations

import json
from typing import Any

from .. import privacy

# The events that are spans: the turns of the model and the tools.
TURN = "llm.turn"
TOOL_KINDS = ("tool.run", "tool.read", "tool.edit", "tool.write")

# How long a label may be: it is a line in a card.
MAX_LABEL = 120

# How many events the trace reads at a time (the page of the store).
PAGE = 1000

# The kinds that open a cycle: the spans after one belong to it.
CYCLE_START = "run.cycle_started"


def _payload(row: dict[str, Any]) -> dict[str, Any]:
    """The payload of an event, as a dict (never raises)."""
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


def _label(row: dict[str, Any]) -> str:
    """What the span was, in one clean line.

    A turn says which tool the model asked for; a tool says what it touched
    (the path it read or wrote, the command it ran). The text is scrubbed
    (a path of the machine and a credential never reach a card) and cut at a
    word.
    """
    kind = str(row.get("kind") or "")
    payload = _payload(row)
    if kind == TURN:
        tool = str(payload.get("tool") or "").strip()
        return privacy.shorten(privacy.scrub(tool), MAX_LABEL) if tool else "the model"
    if kind == "tool.read" or kind == "tool.edit" or kind == "tool.write":
        path = str(payload.get("path") or "").strip()
        return privacy.shorten(privacy.scrub(path), MAX_LABEL) if path else kind
    if kind == "tool.run":
        argv = payload.get("argv")
        if isinstance(argv, list) and argv:
            first = " ".join(str(a) for a in argv[:2])
            return privacy.shorten(privacy.scrub(first), MAX_LABEL)
        return "a command"
    return kind


def spans_of(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The spans of a list of events, in the order they happened.

    Every event is a span with its time; the time it took is the time until
    the next event of the session (0 for the last one, whose time is not
    known yet). The cycle a span belongs to is the one that was open when
    it was written.
    """
    out: list[dict[str, Any]] = []
    cycle = 0
    pending: dict[str, Any] | None = None      # the span whose time is not closed
    for event in events:
        kind = str(event.get("kind") or "")
        at = int(event.get("created_at") or 0)
        if pending is not None:
            # The time of the previous span is the time until this moment.
            pending["seconds"] = max(0, at - int(pending.get("at") or 0))
            pending = None
        if kind == CYCLE_START:
            payload = _payload(event)
            try:
                cycle = int(payload.get("cycle") or cycle + 1)
            except (TypeError, ValueError):
                cycle += 1
            continue
        if kind not in (TURN,) + TOOL_KINDS:
            continue
        span = {
            "id": event.get("id"),
            "kind": "tool" if kind in TOOL_KINDS else "turn",
            "event": kind,
            "label": _label(event),
            "at": at,
            "seconds": 0,
            "tokens_in": int(event.get("tokens_in") or 0),
            "tokens_out": int(event.get("tokens_out") or 0),
            "cost_cents": float(event.get("cost_cents_est") or 0.0),
            "cycle": cycle,
        }
        out.append(span)
        pending = span
    return out


def totals(spans: list[dict[str, Any]]) -> dict[str, Any]:
    """What the spans add up to: the turns, the tools, the time and the cost."""
    return {
        "spans": len(spans),
        "turns": sum(1 for s in spans if s.get("kind") == "turn"),
        "tools": sum(1 for s in spans if s.get("kind") == "tool"),
        "seconds": sum(int(s.get("seconds") or 0) for s in spans),
        "tokens_in": sum(int(s.get("tokens_in") or 0) for s in spans),
        "tokens_out": sum(int(s.get("tokens_out") or 0) for s in spans),
        "cost_cents": round(sum(float(s.get("cost_cents") or 0.0) for s in spans), 4),
    }


def slowest(spans: list[dict[str, Any]], count: int = 8) -> list[dict[str, Any]]:
    """The spans that took the most time, the longest first.

    It is the answer to "where did the minutes go": the label of the span,
    its seconds and how long the longest one was (for the bar of the card).
    """
    ordered = sorted(spans, key=lambda s: (-int(s.get("seconds") or 0),
                                           int(s.get("at") or 0)))
    top = ordered[:max(1, int(count))]
    longest = max((int(s.get("seconds") or 0) for s in ordered), default=0)
    for span in top:
        span["share"] = (round(100.0 * int(span.get("seconds") or 0) / longest, 1)
                         if longest else 0.0)
    return top


def of_session(store: Any, session_id: int, *, limit: int = PAGE,
               count: int = 8) -> dict[str, Any]:
    """The trace of a session: the spans, what they add up to and the slowest.

    It never raises: a session whose timeline cannot be read is an empty
    trace with a note, not a failure of the page.
    """
    out: dict[str, Any] = {"session_id": int(session_id), "spans": [], "totals": totals([]),
                            "slowest": [], "events": 0, "truncated": False, "note": ""}
    try:
        events = store.list_events(int(session_id), limit=max(1, min(int(limit), PAGE)))
    except Exception as e:
        out["note"] = f"the timeline of the session could not be read: {e}"
        return out
    out["events"] = len(events)
    if len(events) >= max(1, min(int(limit), PAGE)):
        out["truncated"] = True
        out["note"] = (f"the trace shows the first {out['events']} events of the session")
    spans = spans_of(events)
    out["spans"] = spans
    out["totals"] = totals(spans)
    out["slowest"] = slowest(spans, count)
    return out

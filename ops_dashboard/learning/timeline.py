"""The timeline of a rule (task #174).

A rule that was measured and did not help is retired: the prompt stops
carrying it. That retirement is not a silent ``UPDATE`` of the row of the
rule: it is an **event of the timeline of the rule**, with the numbers that
said so (how many tasks it was in, what rate it had, how many of them had
to be rescued by hand).

The timeline is also what makes the undo possible: the person can bring a
retired rule back, and that undo is an event too. The rule keeps its
history either way — it is archived, never deleted.

**A rule the person turns off is an event too (task #185).** Turning a rule
on or off with one click is not a silent ``UPDATE``: the timeline says that
the rule was disabled and, later, that it was enabled again.

Only ids, a code and the numbers of the measurement: no text of a task, no
path and no secret.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

from .. import db

log = logging.getLogger("conductloop.learning.timeline")

# What can happen to a rule.
EVENTS = ("retired", "restored", "archived", "disabled", "enabled")
# The kinds a rule can have. A rule is a lesson; an observation is what it
# came from, and it keeps its own name in the table for the history.
KINDS = ("lesson", "observation")
MAX_EVENTS = 100


def record(kind: str, ref_id: int, event: str, detail: Any = None) -> int:
    """Write one event of the timeline of a rule. Returns the id (0 on error).

    It never raises: the timeline must not be the reason a rule cannot be
    retired.
    """
    try:
        k = str(kind or "")
        if k not in KINDS:
            return 0
        ev = str(event or "")
        if ev not in EVENTS:
            return 0
        payload = json.dumps(detail, ensure_ascii=False, default=str) if detail is not None else None
        with db.db() as conn:
            cur = conn.execute(
                "INSERT INTO learning_rule_events (kind, ref_id, event, detail, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (k, int(ref_id), ev, payload, int(time.time())))
            return int(cur.lastrowid or 0)
    except Exception:
        log.debug("could not write the event of the rule", exc_info=True)
        return 0


def events(kind: str, ref_id: int, *, limit: int = MAX_EVENTS) -> list[dict]:
    """The timeline of a rule, the newest first."""
    try:
        with db.db() as conn:
            rows = conn.execute(
                "SELECT id, kind, ref_id, event, detail, created_at FROM learning_rule_events"
                " WHERE kind = ? AND ref_id = ? ORDER BY id DESC LIMIT ?",
                (str(kind or ""), int(ref_id), max(1, min(int(limit), MAX_EVENTS)))).fetchall()
    except Exception:
        log.debug("could not read the timeline of the rule", exc_info=True)
        return []
    out: list[dict] = []
    for r in rows:
        item = dict(r)
        item["detail"] = _detail(item.get("detail"))
        out.append(item)
    return out


def last(kind: str, ref_id: int, event: str | None = None) -> dict | None:
    """The newest event of the timeline of a rule (of a kind of event)."""
    try:
        with db.db() as conn:
            if event:
                row = conn.execute(
                    "SELECT id, kind, ref_id, event, detail, created_at FROM learning_rule_events"
                    " WHERE kind = ? AND ref_id = ? AND event = ? ORDER BY id DESC LIMIT 1",
                    (str(kind or ""), int(ref_id), str(event))).fetchone()
            else:
                row = conn.execute(
                    "SELECT id, kind, ref_id, event, detail, created_at FROM learning_rule_events"
                    " WHERE kind = ? AND ref_id = ? ORDER BY id DESC LIMIT 1",
                    (str(kind or ""), int(ref_id))).fetchone()
    except Exception:
        log.debug("could not read the last event of the rule", exc_info=True)
        return None
    if row is None:
        return None
    item = dict(row)
    item["detail"] = _detail(item.get("detail"))
    return item


def _detail(raw: Any) -> dict:
    """The payload of an event, as a dict (empty when it is not one)."""
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}

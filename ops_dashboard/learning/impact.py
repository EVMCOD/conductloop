"""Did the rules that went into the prompt actually help? (task #19)

A lesson that was injected is not a lesson that works. The only way to know
is to watch what happened to the tasks that started with it: when a task that
had rules injected ends, this module writes down how it went.

* ``helpful`` — the task ended in ``done`` or ``needs_review``: the work came
  through;
* ``neutral`` — the task failed (``blocked`` or ``failed``).

One row per injected rule and per task, so the same rule is measured over
many tasks. The report says, for each rule, in how many tasks it was in and
how many of them came through: that is the number that tells which lessons
really make the sessions succeed, and which ones are only noise.

A lesson is never the only reason a task works, so the report always carries
the sample size next to the rate: with one user these numbers are a trend,
not statistics.

Nothing leaves the machine: no text of the task, no path and no secret — only
ids and a code.
"""
from __future__ import annotations

import logging
import time
from typing import Any

from .. import db
from .store import LearningError

log = logging.getLogger("conductloop.learning.impact")

# The two verdicts a task can get.
OUTCOMES = ("helpful", "neutral")
# The statuses of a task that say the work came through.
HELPFUL_STATUSES = ("done", "needs_review")
# …and the ones that say it did not.
NEUTRAL_STATUSES = ("blocked", "failed")
# What a rule can be: a lesson the owner approved, or an observation that
# became one.
KINDS = ("lesson", "observation")
# How many rules the report shows.
MAX_ITEMS = 50
# Below this many tasks a rate is a coincidence, not a signal.
MIN_SAMPLE = 20


def outcome_for(status: Any) -> str | None:
    """The verdict of a task that ended in ``status``.

    ``helpful`` when it came through, ``neutral`` when it failed, and None
    when the task said nothing about it (cancelled, queued, still running):
    a task that never ended is not a measurement.
    """
    s = str(status or "")
    if s in HELPFUL_STATUSES:
        return "helpful"
    if s in NEUTRAL_STATUSES:
        return "neutral"
    return None


def record(outcome: Any, *, lesson_ids: Any = (), observation_ids: Any = (),
           session_id: int | None = None, task_id: int | None = None) -> int:
    """Write down how a task that had rules injected went. Returns the rows.

    One row per rule and per task: the same rule is measured again in the
    next task, and the verdict of a task replaces the one it had before (a
    task that reached ``needs_review`` and was then rejected by the owner
    ends up counted as ``neutral``, not as ``helpful``).
    """
    verdict = str(outcome or "")
    if verdict not in OUTCOMES:
        raise LearningError("bad_outcome", f"outcome must be one of {OUTCOMES}")
    rows: list[tuple[str, int]] = []
    for kind, ids in (("lesson", lesson_ids), ("observation", observation_ids)):
        for raw in list(ids or []):
            try:
                rows.append((kind, int(raw)))
            except (TypeError, ValueError):
                continue
    if not rows:
        return 0
    now = int(time.time())
    sid = int(session_id or 0)
    tid = int(task_id or 0)
    try:
        with db.db() as conn:
            conn.executemany(
                "INSERT INTO learning_outcomes (kind, ref_id, outcome, session_id, task_id, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(kind, ref_id, session_id, task_id) DO UPDATE SET"
                "  outcome = excluded.outcome, created_at = excluded.created_at",
                [(kind, ref_id, verdict, sid, tid, now) for kind, ref_id in rows])
    except Exception:
        log.debug("could not record the outcome of the injected rules", exc_info=True)
        return 0
    return len(rows)


def report(*, limit: int = MAX_ITEMS) -> dict:
    """How the injected rules went, the most useful ones first.

    ``rate`` is the share of tasks that came through with the rule in them;
    ``enough`` says whether there are enough tasks to read anything into it
    (a single task is a coincidence, not a rule).
    """
    empty: dict[str, Any] = {"total": 0, "helpful": 0, "neutral": 0, "rate": None,
                              "enough": False, "items": []}
    try:
        with db.db() as conn:
            rows = conn.execute(
                "SELECT kind, ref_id, outcome, COUNT(*) AS n FROM learning_outcomes"
                " GROUP BY kind, ref_id, outcome").fetchall()
    except Exception:
        log.debug("could not read the outcomes of the injected rules", exc_info=True)
        return empty
    items: dict[tuple[str, int], dict[str, Any]] = {}
    for r in rows:
        kind, ref_id = str(r["kind"]), int(r["ref_id"])
        n = int(r["n"])
        item = items.setdefault((kind, ref_id), {"kind": kind, "id": ref_id, "helpful": 0,
                                                  "neutral": 0, "total": 0})
        outcome = str(r["outcome"])
        if outcome in ("helpful", "neutral"):
            item[outcome] += n
        item["total"] += n
    out: list[dict[str, Any]] = []
    total = helpful = 0
    for item in items.values():
        total += item["total"]
        helpful += item["helpful"]
        item["rate"] = round(item["helpful"] * 100.0 / item["total"], 1) if item["total"] else None
        item["enough"] = item["total"] >= MIN_SAMPLE
        out.append(item)
    out.sort(key=lambda i: (-(i["rate"] if i["rate"] is not None else -1), -i["total"], i["id"]))
    return {"total": total, "helpful": helpful, "neutral": total - helpful,
            "rate": round(helpful * 100.0 / total, 1) if total else None,
            "enough": total >= MIN_SAMPLE,
            "items": out[:max(1, min(int(limit), MAX_ITEMS))]}

"""Did the rules that went into the prompt actually help? (task #19, #167)

A lesson that was injected is not a lesson that works. The only way to know
is to watch what happened to the tasks that started with it: when a task that
had rules injected ends, this module writes down how it went.

* ``helpful`` — the session brought the task through: it ended in ``done`` or
  ``needs_review`` and nobody finished it by hand;
* ``neutral`` — the session failed (``blocked`` or ``failed``).

One row per injected rule and per task, so the same rule is measured over
many tasks. The report says, for each rule, in how many tasks it was in and
how many of them came through: that is the number that tells which lessons
really make the sessions succeed, and which ones are only noise.

**A task that somebody finished by hand is a third thing (task #167).**
When the session failed and the owner (or the director) carried the task to
the end, the rules that were in it did not carry it: the verdict of the
session stands (``neutral``) and the rescue is written down as its own fact
(``rescued``). The report shows both numbers — the tasks that came through
on their own and the ones that had to be rescued — and the rate counts only
the tasks that came through without a rescue: a rate that says 100% because
every failure was rescued by hand says nothing.

**A rule that was measured and did not help is retired (task #174).**
The measurement used to have no consequence: the report was a page the owner
had to read by hand and the rule kept going into the first prompt of every
task. Now the measurement decides: a rule with enough verdicts whose rate
says it did not help is archived (never deleted: it keeps its history and
the report still says what it was worth), the prompt stops carrying it, and
the retirement is an event of the timeline of the rule — with the numbers
that said so — so the person can read why it happened and undo it.

**One rule, one identity (task #174).**
The rule that came from an observation was measured twice: once under the
name of the observation and once under the name of the lesson it became.
Both rows are the same fact, so the verdict of an observation is the verdict
of its lesson: the report and the retirement speak of one rule.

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
#
# It used to be 20, and that number was never reachable: the loop writes
# about fifteen verdicts per rule over the life of a rule (seventy-five
# verdicts over five rules), so every rule answered "not enough tasks" and
# no rule could ever be judged. Ten is the smallest sample that can tell a
# rule that never carried a task (0-2 of 10) from one that usually does
# (8-10 of 10), and it is reachable with the volume of tasks the loop really
# runs. The sample pools over the life of a rule — a verdict is never
# dropped because it is old — and the rate always travels with its sample
# size: a rate is a trend, not statistics.
MIN_SAMPLE = 10
# Below this rate a rule did not help: in more than half of the tasks it was
# measured in, the work did not come through on its own (a task that a hand
# had to carry is never a success of the rules).
RETIRE_RATE = 50.0
# The verdicts a rule can have.
VERDICTS = ("helps", "does_not_help", "not_enough_tasks", "not_measured")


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


# ── the identity of a rule (task #174) ────────────────────────────────────

def _lesson_of_observation(observation_id: int) -> int | None:
    """The lesson an observation became (None when it did not become one)."""
    try:
        with db.db() as conn:
            row = conn.execute("SELECT lesson_id FROM learning_observations WHERE id = ?",
                               (int(observation_id),)).fetchone()
    except Exception:
        return None
    if row is None or not row["lesson_id"]:
        return None
    return int(row["lesson_id"])


def rule_id(kind: str, ref_id: int) -> tuple[str, int]:
    """The identity of a rule: a rule is a lesson (task #174).

    An observation is what a rule came from, not another name of it: the
    verdict of an observation is the verdict of the lesson it became.
    Without this the rule that came from an observation was measured twice
    (once under each name) and neither of the two halves could be judged.
    """
    try:
        rid = int(ref_id)
    except (TypeError, ValueError):
        return (str(kind), 0)
    if str(kind) == "observation":
        lesson = _lesson_of_observation(rid)
        if lesson:
            return ("lesson", lesson)
    return (str(kind), rid)


def record(outcome: Any, *, lesson_ids: Any = (), observation_ids: Any = (),
           session_id: int | None = None, task_id: int | None = None,
           by_hand: bool = False) -> int:
    """Write down how a task that had rules injected went. Returns the rows.

    One row per rule and per task: the same rule is measured again in the
    next task, and the verdict of a task replaces the one it had before (a
    task that reached ``needs_review`` and was then rejected by the owner
    ends up counted as ``neutral``, not as ``helpful``).

    ``by_hand`` says that the verdict comes from a person and not from the
    session: the owner accepted the work, the owner integrated the branch.
    A task that came through after its session failed did not come through
    on its own — the rules did not carry it — so the failure of the session
    stands and the rescue is written down as its own fact (``rescued``).
    """
    verdict = str(outcome or "")
    if verdict not in OUTCOMES:
        raise LearningError("bad_outcome", f"outcome must be one of {OUTCOMES}")
    rows: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set()
    for kind, ids in (("lesson", lesson_ids), ("observation", observation_ids)):
        for raw in list(ids or []):
            try:
                key = rule_id(kind, int(raw))
            except (TypeError, ValueError):
                continue
            if key[1] <= 0 or key in seen:
                continue   # the same rule twice in the same task is one verdict
            seen.add(key)
            rows.append(key)
    if not rows:
        return 0
    now = int(time.time())
    sid = int(session_id or 0)
    tid = int(task_id or 0)
    if verdict == "helpful":
        # A task that came through after a failure came through by hand: the
        # failure of the session stands and the rescue is its own fact.
        rescued = _rescue(tid, sid, by_hand=by_hand)
        if rescued:
            return rescued
    try:
        with db.db() as conn:
            conn.executemany(
                "INSERT INTO learning_outcomes (kind, ref_id, outcome, rescued,"
                " session_id, task_id, created_at)"
                " VALUES (?, ?, ?, 0, ?, ?, ?)"
                " ON CONFLICT(kind, ref_id, session_id, task_id) DO UPDATE SET"
                "  outcome = CASE WHEN learning_outcomes.rescued = 1"
                "                  THEN learning_outcomes.outcome ELSE excluded.outcome END,"
                "  created_at = excluded.created_at",
                [(kind, ref_id, verdict, sid, tid, now) for kind, ref_id in rows])
    except Exception:
        log.debug("could not record the outcome of the injected rules", exc_info=True)
        return 0
    return len(rows)


def _rescue(task_id: int, session_id: int, *, by_hand: bool) -> int:
    """The failures of this task that somebody else carried. Returns the rows.

    The rules that were in a task that had to be rescued did not carry it:
    the verdict of the session (``neutral``) stands and the row is marked as
    rescued, so the report counts the rescue apart from the failures that
    nobody fixed.

    A session that was resumed and did the work itself is not a rescue: its
    own verdict replaces its own failure (the session carried the task).
    """
    if not task_id:
        return 0
    try:
        with db.db() as conn:
            found = conn.execute(
                "SELECT id, session_id FROM learning_outcomes"
                " WHERE task_id = ? AND outcome = 'neutral'", (int(task_id),)).fetchall()
            if not found:
                return 0
            if not by_hand and all(int(r["session_id"]) == int(session_id) for r in found):
                return 0   # the session was resumed and carried the task itself
            ids = [int(r["id"]) for r in found]
            conn.executemany("UPDATE learning_outcomes SET rescued = 1 WHERE id = ?",
                             [(i,) for i in ids])
            return len(ids)
    except Exception:
        log.debug("could not write down the rescue of a task", exc_info=True)
        return 0


# ── the report (task #174) ────────────────────────────────────────────────

def _observation_lessons(conn) -> dict:
    """The lesson each observation became."""
    try:
        rows = conn.execute("SELECT id, lesson_id FROM learning_observations"
                            " WHERE lesson_id IS NOT NULL").fetchall()
    except Exception:
        return {}
    return {int(r["id"]): int(r["lesson_id"]) for r in rows if r["lesson_id"]}


def _lessons(conn) -> dict:
    """The rules the owner has: their text and their state."""
    try:
        rows = conn.execute("SELECT id, text, scope, status FROM lessons").fetchall()
    except Exception:
        return {}
    return {int(r["id"]): dict(r) for r in rows}


def _timeline(conn) -> dict:
    """The timeline of every rule that has one."""
    try:
        rows = conn.execute("SELECT kind, ref_id, event, detail, created_at"
                            " FROM learning_rule_events ORDER BY id").fetchall()
    except Exception:
        return {}
    from . import timeline as T
    out: dict = {}
    for r in rows:
        key = (str(r["kind"]), int(r["ref_id"]))
        out.setdefault(key, []).append({
            "event": str(r["event"]),
            "created_at": int(r["created_at"] or 0),
            "detail": T._detail(r["detail"]),
        })
    return out


def _last_event(events: list, name: str) -> int:
    """When the last event of a kind happened (0 when there is none)."""
    stamp = 0
    for ev in events:
        if str(ev.get("event")) == name:
            stamp = max(stamp, int(ev.get("created_at") or 0))
    return stamp


def report(*, limit: int = MAX_ITEMS) -> dict:
    """How the injected rules went, the most useful ones first.

    ``rate`` is the share of the tasks that came through on their own: a
    task that had to be rescued by hand is in the sample and is never a
    success of the rules (they did not carry it), so the rate can say no.
    ``rescued`` says how many of the tasks had to be carried by a hand, and
    ``enough`` says whether there are enough tasks to read anything into it
    (a single task is a coincidence, not a rule).

    Every rule has a **verdict** (task #174):

    * ``helps`` — enough tasks and the rate says it carried them;
    * ``does_not_help`` — enough tasks and the rate says it did not: this is
      the rule the product retires;
    * ``not_enough_tasks`` — the sample is too small to read anything into
      it (no verdict is not a bad verdict);
    * ``not_measured`` — the rule was never in a task that ended.

    The sample pools over the life of the rule: a verdict is never dropped
    because it is old. After the person undoes a retirement the rule is
    measured again from that moment (``sample``), so the undo is not undone
    by the next sweep.
    """
    empty: dict = {
        "total": 0, "helpful": 0, "neutral": 0, "rescued": 0,
        "rate": None, "enough": False, "items": [], "rules": 0,
        "min_sample": MIN_SAMPLE, "retire_rate": RETIRE_RATE,
        "retired": [],
    }
    try:
        with db.db() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT kind, ref_id, outcome, rescued, created_at FROM learning_outcomes"
                ).fetchall()]
            lessons = _lessons(conn)
            obs_lessons = _observation_lessons(conn)
            timelines = _timeline(conn)
    except Exception:
        log.debug("could not read the outcomes of the injected rules", exc_info=True)
        return empty

    items: dict = {}

    def _item(key):
        item = items.get(key)
        if item is None:
            item = {
                "kind": key[0], "id": key[1], "helpful": 0, "neutral": 0,
                "rescued": 0, "total": 0, "verdicts": [],
            }
            items[key] = item
        return item

    for r in rows:
        kind, ref_id = str(r["kind"]), int(r["ref_id"])
        if kind == "observation":
            lesson = obs_lessons.get(ref_id)
            key = ("lesson", lesson) if lesson else (kind, ref_id)
        else:
            key = (kind, ref_id)
        item = _item(key)
        outcome = str(r["outcome"])
        carried = False
        if int(r["rescued"] or 0):
            # A task that a hand carried: the rules did not carry it.
            item["rescued"] += 1
        elif outcome == "helpful":
            item["helpful"] += 1
            carried = True
        elif outcome == "neutral":
            item["neutral"] += 1
        item["total"] += 1
        item["verdicts"].append((int(r["created_at"] or 0), carried))

    # The rules that are in force but were never measured are rules too: the
    # report has to say that they were never judged (no verdict is not a bad
    # verdict), and the panel needs to show them.
    for lid, lesson in lessons.items():
        if str(lesson.get("status") or "") == "active":
            _item(("lesson", lid))
    for key, events in timelines.items():
        if any(str(ev.get("event")) == "retired" for ev in events):
            _item(key)

    out: list = []
    total = helpful = rescued = 0
    for key, item in items.items():
        lesson = lessons.get(key[1], {}) if key[0] == "lesson" else {}
        status = str(lesson.get("status") or "")
        n = int(item["total"])
        rate = round(item["helpful"] * 100.0 / n, 1) if n else None
        events = timelines.get(key) or []
        retired_at = _last_event(events, "retired")
        restored_at = _last_event(events, "restored")
        # The sample the verdict is read from: the verdicts that came after
        # the last undo of the person. A rule that was never undone is read
        # from its whole life.
        fresh = [(ts, h) for ts, h in item["verdicts"] if ts > restored_at]
        sample = len(fresh)
        fresh_helpful = sum(1 for _, h in fresh if h)
        sample_rate = round(fresh_helpful * 100.0 / sample, 1) if sample else None
        enough = sample >= MIN_SAMPLE
        if sample == 0 and n == 0:
            verdict = "not_measured"
        elif not enough:
            verdict = "not_enough_tasks"
        elif float(sample_rate or 0.0) < RETIRE_RATE:
            verdict = "does_not_help"
        else:
            verdict = "helps"
        total += n
        helpful += int(item["helpful"])
        rescued += int(item["rescued"])
        out.append({
            "kind": key[0], "id": key[1],
            "helpful": int(item["helpful"]), "neutral": int(item["neutral"]),
            "rescued": int(item["rescued"]), "total": n, "rate": rate,
            "enough": enough, "sample": sample, "sample_rate": sample_rate,
            "verdict": verdict,
            "status": status, "text": str(lesson.get("text") or ""),
            "retired": bool(retired_at) and retired_at > restored_at,
            "retired_at": retired_at or None,
            "restored_at": restored_at or None,
            "timeline": list(reversed(events)),
        })
    out.sort(key=lambda i: (-(i["rate"] if i["rate"] is not None else -1), -i["total"], i["id"]))
    shown = out[:max(1, min(int(limit), MAX_ITEMS))]
    retired = [{
        "id": i["id"], "kind": i["kind"], "text": i["text"],
        "retired_at": i["retired_at"], "total": i["total"], "helpful": i["helpful"],
        "neutral": i["neutral"], "rescued": i["rescued"], "rate": i["rate"],
        "sample": i["sample"],
    } for i in shown if i["retired"]]
    return {
        "total": total, "helpful": helpful, "neutral": total - helpful - rescued,
        "rescued": rescued,
        "rate": round(helpful * 100.0 / total, 1) if total else None,
        "enough": total >= MIN_SAMPLE,
        "items": shown,
        "rules": len(out),
        "min_sample": MIN_SAMPLE,
        "retire_rate": RETIRE_RATE,
        "retired": retired,
    }


# ── the retirement (task #174) ────────────────────────────────────────────

def retire_unhelpful(*, dry_run: bool = False) -> list:
    """Retire the rules that were measured and did not help (task #174).

    A rule is retired when it has enough verdicts to be judged (the sample
    is at least ``MIN_SAMPLE``) and its rate says it did not help (below
    ``RETIRE_RATE``). A rule that was never measured is never retired: no
    verdict is not a bad verdict.

    The rule is archived, never deleted: it keeps its history and the report
    still says what it was worth. The retirement is an event of the timeline
    of the rule, with the numbers that said so, and the person can undo it.

    Returns the rules that were retired (or that would be, with
    ``dry_run``).
    """
    rep = report(limit=1000)
    out: list = []
    for item in rep["items"]:
        if item["verdict"] != "does_not_help" or item["status"] != "active":
            continue
        sample = int(item["sample"])
        sample_rate = item["sample_rate"]
        rescues = int(item["rescued"])
        detail = {
            "total": int(item["total"]), "helpful": int(item["helpful"]),
            "neutral": int(item["neutral"]), "rescued": rescues,
            "rate": item["rate"], "sample": sample,
            "sample_rate": sample_rate,
            "min_sample": MIN_SAMPLE, "retire_rate": RETIRE_RATE,
        }
        reason = ("retired by the measurement: " + str(sample) + " task(s), "
                  + str(sample_rate) + " % came through on their own, "
                  + str(rescues) + " rescued by hand")
        if not dry_run:
            try:
                from . import lessons as L
                L.retire(int(item["id"]), reason=reason, detail=detail)
            except Exception:
                log.debug("could not retire the rule %s", item["id"], exc_info=True)
                continue
        out.append({
            "id": item["id"], "kind": item["kind"], "text": item["text"],
            "reason": reason, **detail,
        })
    return out


def restore_rule(lesson_id: int) -> dict:
    """Undo the retirement of a rule: it goes back into the prompt."""
    from . import lessons as L
    return L.restore(int(lesson_id))



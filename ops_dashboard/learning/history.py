"""The memory of the loop, read over time (task #308).

The product keeps the verdicts of the rules one by one
(``learning_outcomes``: 660 rows on the live database of 1 January 2027) and
the failures one by one (``learning_observations``: the kind, the signature,
the first time, the last time and how many times it repeated). **Nobody
reads them as a history.**

The report of the impact pools the life of a rule into one number: a rule
that carried the tasks for a month and then stopped carrying them has the
same number as a rule that always carried them. The difference is the whole
point of measuring a rule: a rule that used to help and does not any more is
a rule to retire, and a rule that never helped is a rule that was never
worth having.

This module reads the two things as a history:

* **the life of a rule** — its verdicts bucket by bucket (a week by
  default), so a rule that stopped helping says so;
* **the failures of a period** — the kinds, how many times each one
  repeated, the first time and the last time, and the rule it became.

Only ids, codes and numbers: no text of a task, no path and no secret.
"""
from __future__ import annotations

import datetime as dt
import logging
import time
from typing import Any

from .. import db

log = logging.getLogger("conductloop.learning.history")

# How far back the history looks by default.
DEFAULT_DAYS = 90

# The buckets of the history: a week or a day.
BUCKETS = ("week", "day")

# How many rules the answer carries (the ones with the most measurements).
MAX_RULES = 12

# How many kinds of failure the answer carries.
MAX_KINDS = 20

# The outcome of a rule that carried a task.
HELPFUL = "helpful"
NEUTRAL = "neutral"


def _now() -> int:
    return int(time.time())


def _bucket_key(moment: int, bucket: str) -> str:
    """The label of the bucket a moment falls into."""
    day = dt.datetime.fromtimestamp(int(moment)).date()
    if bucket == "day":
        return day.isoformat()
    iso = day.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def _week_start(label: str) -> str:
    """The Monday of a week label ("2026-W03"), for the title of the bucket."""
    try:
        year, week = label.split("-W")
        monday = dt.date.fromisocalendar(int(year), int(week), 1)
        return monday.isoformat()
    except (ValueError, TypeError):
        return label


def rule_history(*, days: int = DEFAULT_DAYS, bucket: str = "week",
                 limit: int = MAX_RULES) -> dict[str, Any]:
    """The life of the rules that were measured, bucket by bucket.

    ``buckets`` of a rule are the verdicts of the tasks that carried it, one
    entry per week (or per day). A rule whose buckets go from green to red
    says so, and the pooled rate of the report of the impact does not.
    """
    empty: dict[str, Any] = {"days": int(days), "bucket": bucket, "rules": [],
                              "labels": [], "total": 0}
    if bucket not in BUCKETS:
        bucket = "week"
    since = _now() - max(1, int(days)) * 86400
    try:
        with db.db() as conn:
            rows = conn.execute(
                "SELECT kind, ref_id, outcome, rescued, created_at FROM learning_outcomes "
                "WHERE created_at >= ? ORDER BY created_at", (int(since),)).fetchall()
            lessons = {int(r["id"]): dict(r) for r in conn.execute(
                "SELECT id, text, status, created_at FROM lessons").fetchall()}
            observations = {int(r["id"]): dict(r) for r in conn.execute(
                "SELECT id, kind, signature, occurrences, first_seen, last_seen, "
                "dismissed_at, lesson_id FROM learning_observations").fetchall()}
    except Exception:
        log.debug("the history of the rules could not be read", exc_info=True)
        return empty

    life: dict[tuple[str, int], dict[str, Any]] = {}
    labels: list[str] = []
    for row in rows:
        key = (str(row["kind"]), int(row["ref_id"]))
        item = life.get(key)
        if item is None:
            item = life[key] = {"kind": key[0], "ref_id": key[1], "buckets": {},
                                "helpful": 0, "neutral": 0, "rescued": 0, "first": 0, "last": 0,
                                "text": "", "status": ""}
        label = _bucket_key(int(row["created_at"]), bucket)
        cell = item["buckets"].setdefault(label, {"label": label, "helpful": 0,
                                                  "neutral": 0, "rescued": 0, "total": 0})
        outcome = str(row["outcome"] or "")
        cell["total"] += 1
        if outcome == HELPFUL:
            item["helpful"] += 1
            cell["helpful"] += 1
        else:
            item["neutral"] += 1
            cell["neutral"] += 1
        if int(row["rescued"] or 0):
            item["rescued"] += 1
            cell["rescued"] += 1
        moment = int(row["created_at"] or 0)
        if not item["first"] or moment < item["first"]:
            item["first"] = moment
        if moment > item["last"]:
            item["last"] = moment
        if label not in labels:
            labels.append(label)
    # The name of the rule: a lesson has its text, an observation has its
    # kind and its signature (never the text of a task).
    for (kind, ref_id), item in life.items():
        if kind == "lesson":
            lesson = lessons.get(ref_id) or {}
            item["text"] = str(lesson.get("text") or "")
            item["status"] = str(lesson.get("status") or "")
        else:
            observation = observations.get(ref_id) or {}
            item["text"] = str(observation.get("kind") or "")
            item["signature"] = str(observation.get("signature") or "")
            item["status"] = "dismissed" if observation.get("dismissed_at") else "active"
    labels = sorted(labels)
    ordered = sorted(life.values(), key=lambda i: (-(i["helpful"] + i["neutral"]), i["ref_id"]))
    for item in ordered[:max(1, int(limit))]:
        total = item["helpful"] + item["neutral"]
        item["rate"] = round(100.0 * item["helpful"] / total, 1) if total else None
        item["buckets"] = [item["buckets"][label] for label in labels if label in item["buckets"]]
    empty["rules"] = ordered[:max(1, int(limit))]
    empty["labels"] = [{"label": label, "start": _week_start(label)} for label in labels]
    empty["total"] = len(rows)
    return empty


def failures(*, days: int = 30, limit: int = MAX_KINDS) -> dict[str, Any]:
    """The failures of a period, grouped by kind.

    What they have in common is the kind and the signature: the same thing
    failing again and again is a pattern, and the pattern is what becomes a
    rule. A kind that repeats is a kind that never became a rule.
    """
    empty: dict[str, Any] = {"days": int(days), "kinds": [], "total": 0, "repeated": 0}
    since = _now() - max(1, int(days)) * 86400
    try:
        with db.db() as conn:
            rows = conn.execute(
                "SELECT kind, signature, COUNT(*) AS n, SUM(occurrences) AS times, "
                "MIN(first_seen) AS first_seen, MAX(last_seen) AS last_seen, "
                "SUM(CASE WHEN lesson_id IS NOT NULL THEN 1 ELSE 0 END) AS became, "
                "SUM(CASE WHEN dismissed_at IS NOT NULL THEN 1 ELSE 0 END) AS dismissed "
                "FROM learning_observations WHERE last_seen >= ? "
                "GROUP BY kind, signature ORDER BY times DESC, last_seen DESC",
                (int(since),)).fetchall()
    except Exception:
        log.debug("the failures of the period could not be read", exc_info=True)
        return empty
    kinds: list[dict[str, Any]] = []
    for row in rows[:max(1, int(limit))]:
        kinds.append({
            "kind": str(row["kind"] or ""),
            "signature": str(row["signature"] or ""),
            "patterns": int(row["n"] or 0),
            "times": int(row["times"] or 0),
            "first_seen": int(row["first_seen"] or 0),
            "last_seen": int(row["last_seen"] or 0),
            "became_a_rule": int(row["became"] or 0),
            "dismissed": int(row["dismissed"] or 0),
        })
    empty["kinds"] = kinds
    empty["total"] = sum(k["times"] for k in kinds)
    empty["repeated"] = sum(1 for k in kinds if k["patterns"] > 1)
    return empty

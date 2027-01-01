"""The memory of the loop, read over time (task #308).

The product keeps the verdicts of the rules one by one (660 rows on the
live database of 1 January 2027) and the failures one by one. Nobody reads
them as a history: the report of the impact pools the whole life of a rule
into one number, so a rule that carried the tasks for a month and then
stopped carrying them has the same number as a rule that always carried
them.

What is checked here:

* the life of a rule is bucket by bucket (a week by default), so a rule
  that stopped helping says so;
* the failures of a period are grouped by kind, with the first time, the
  last time, how many times each one repeated and the rule it became;
* the reading never raises and never carries the text of a task.
"""
from __future__ import annotations

import time

import pytest

from ops_dashboard import db
from ops_dashboard.learning import history


@pytest.fixture()
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "h.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    monkeypatch.setattr(db, "DB_PATH", dbp)
    db.init_db()
    now = int(time.time())
    with db.db() as conn:
        conn.execute("INSERT INTO lessons (id, text, status, source_kind, created_at, updated_at) "
                     "VALUES (1, ?, ?, 'manual', ?, ?)",
                     ("one task, one number", "active", now - 40 * 86400, now - 40 * 86400))
        conn.execute("INSERT INTO lessons (id, text, status, source_kind, created_at, updated_at) "
                     "VALUES (2, ?, ?, 'manual', ?, ?)",
                     ("the deliverable is the change", "archived", now - 40 * 86400, now - 40 * 86400))
        # The first rule: 3 verdicts, all good, two of them in the last week.
        for task, (days, outcome, rescued) in enumerate(
                ((35, "helpful", 0), (35, "helpful", 0), (2, "helpful", 0)), start=1):
            conn.execute("INSERT INTO learning_outcomes (kind, ref_id, outcome, rescued, "
                         "session_id, task_id, created_at) VALUES ('lesson', 1, ?, ?, 1, ?, ?)",
                         (outcome, rescued, task, now - days * 86400))
        # The second rule: it helped and then it did not.
        for task, (days, outcome, rescued) in enumerate(
                ((35, "helpful", 0), (2, "neutral", 1)), start=10):
            conn.execute("INSERT INTO learning_outcomes (kind, ref_id, outcome, rescued, "
                         "session_id, task_id, created_at) VALUES ('lesson', 2, ?, ?, 1, ?, ?)",
                         (outcome, rescued, task, now - days * 86400))
        # Two failures of the same kind, one of them repeated.
        conn.execute("INSERT INTO learning_observations (kind, signature, occurrences, "
                     "first_seen, last_seen, created_at) VALUES ('blocked', 'token_limit', 5, ?, ?, ?)",
                     (now - 20 * 86400, now - 86400, now - 20 * 86400))
        conn.execute("INSERT INTO learning_observations (kind, signature, occurrences, "
                     "first_seen, last_seen, created_at) VALUES ('blocked', 'timeout', 1, ?, ?, ?)",
                     (now - 10 * 86400, now - 10 * 86400, now - 10 * 86400))
    yield {"now": now}


# ── the life of a rule ─────────────────────────────────────────────────────

def test_the_life_of_a_rule_is_read_bucket_by_bucket(env):
    answer = history.rule_history(days=90, bucket="week")

    assert answer["total"] == 5, answer
    first = [r for r in answer["rules"] if r["ref_id"] == 1][0]
    assert first["helpful"] == 3 and first["neutral"] == 0
    assert len(first["buckets"]) == 2, first["buckets"]
    assert first["rate"] == 100.0


def test_a_rule_that_stopped_helping_says_so(env):
    answer = history.rule_history(days=90, bucket="week")

    rule = [r for r in answer["rules"] if r["ref_id"] == 2][0]
    assert rule["helpful"] == 1 and rule["neutral"] == 1
    assert rule["rescued"] == 1
    # The buckets tell the story: green and then red.
    kinds = [b["helpful"] > 0 for b in rule["buckets"]]
    assert kinds == [True, False], rule["buckets"]


def test_the_days_bucket_is_a_day_each(env):
    answer = history.rule_history(days=90, bucket="day")

    assert answer["bucket"] == "day"
    assert answer["labels"], answer


def test_the_rule_carries_its_own_words_and_status(env):
    answer = history.rule_history(days=90)

    rule = [r for r in answer["rules"] if r["ref_id"] == 2][0]
    assert rule["text"] == "the deliverable is the change"
    assert rule["status"] == "archived"


# ── the failures of a period ───────────────────────────────────────────────

def test_the_failures_are_grouped_by_kind(env):
    answer = history.failures(days=90)

    kinds = {k["signature"]: k for k in answer["kinds"]}
    assert set(kinds) == {"token_limit", "timeout"}, answer["kinds"]
    assert kinds["token_limit"]["times"] == 5
    assert kinds["token_limit"]["patterns"] == 1
    assert kinds["timeout"]["times"] == 1
    assert answer["total"] == 6


def test_a_failure_that_repeated_says_when_it_happened(env):
    answer = history.failures(days=90)

    kind = [k for k in answer["kinds"] if k["signature"] == "token_limit"][0]
    assert kind["first_seen"] < kind["last_seen"]
    assert kind["last_seen"] >= env["now"] - 2 * 86400


def test_the_failures_never_carry_the_text_of_a_task(env):
    with db.db() as conn:
        conn.execute("UPDATE learning_observations SET detail = 'the path /Users/alice/secret.md'")
    answer = history.failures(days=90)

    assert all("secret" not in str(k) for k in answer["kinds"]), answer


# ── the reading never raises ───────────────────────────────────────────────

def test_the_reading_never_raises(monkeypatch):
    class Broken:
        def db(self):
            raise RuntimeError("the disk is gone")

    monkeypatch.setattr(history, "db", Broken())

    assert history.rule_history()["rules"] == []
    assert history.failures()["kinds"] == []

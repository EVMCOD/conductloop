"""A rule that never helps stops being injected (task #174).

The measurement of the rules had no consequence: a rule that was measured
and did not help kept going into the first prompt of every task, and the
report was a page the owner had to read by hand. On top of that the
measurement could not even say anything: the threshold was 20 tasks and the
biggest sample of any rule was 15, so every rule answered "not enough
tasks" and no rule could ever be judged.

This file pins the four cases of the retirement and the two numbers that
made it possible:

* a rule with enough verdicts whose rate says it did not help is retired,
  it stops appearing in the first prompt of the next task, and the panel
  says which rule was retired, why and when;
* a rule that was never measured is not retired (no verdict is not a bad
  verdict);
* a rule whose sample is too small is not retired;
* the person can undo the retirement;
* the threshold under which a verdict is a signal is reachable with the
  volume of tasks the loop runs;
* the rule that came from an observation is measured once, not twice.

The people in the fixtures are fictional on purpose (``alex``): no name of
the team is used here.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess

import pytest

from ops_dashboard.sessions import SessionStore, limits
from ops_dashboard.sessions import worktrees as W
from ops_dashboard.sessions.runner import SessionRunner

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_NOSYSTEM": "1"}
BLOCK = "Lessons from previous sessions"


@pytest.fixture()
def tmpdb(tmp_path, monkeypatch):
    from ops_dashboard import db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "rules.db")
    db.init_db()
    return db


def _manual_lesson(text: str, scope: str = "global") -> dict:
    """An active rule (the click of the owner is the approval)."""
    from ops_dashboard.learning import lessons
    return lessons.create_manual(text, scope=scope)


def _verdicts(rule_id: int, *, helpful: int = 0, neutral: int = 0,
              session_id: int = 999) -> None:
    """The verdicts of a rule: the tasks it came through and the ones that failed."""
    from ops_dashboard.learning import impact
    task = 1000
    for _ in range(helpful):
        task += 1
        impact.record("helpful", lesson_ids=[rule_id], session_id=session_id, task_id=task)
    for _ in range(neutral):
        task += 1
        impact.record("neutral", lesson_ids=[rule_id], session_id=session_id, task_id=task)


def _item(report: dict, rule_id: int) -> dict:
    """The item of a rule in the report."""
    for it in report["items"]:
        if int(it["id"]) == int(rule_id) and it["kind"] == "lesson":
            return it
    raise AssertionError("the report does not speak of the rule " + str(rule_id))


# ── 1. a rule that was measured and did not help is retired ───────────────

def test_a_rule_that_did_not_help_is_retired_and_stops_being_injected(tmpdb):
    """The measurement has a consequence: the rule leaves the prompt."""
    from ops_dashboard.learning import impact, lessons, observations
    rule = _manual_lesson("The rule that does not help.")
    _verdicts(int(rule["id"]), helpful=1, neutral=impact.MIN_SAMPLE - 1)
    item = _item(impact.report(), int(rule["id"]))
    assert item["enough"] is True
    assert item["verdict"] == "does_not_help"

    retired = impact.retire_unhelpful()
    assert [r["id"] for r in retired] == [int(rule["id"])]
    # The rule is archived, never deleted: it keeps its history.
    assert lessons.get(int(rule["id"]))["status"] == "archived"
    assert lessons.list_lessons(status="archived")

    # It stops appearing in the first prompt of the next task.
    items = observations.select_for_session("do the thing", "/Users/alex/repo")
    assert all(int(i["id"]) != int(rule["id"]) for i in items)


def test_the_retirement_is_an_event_of_the_timeline_of_the_rule(tmpdb):
    """It is not a silent UPDATE: the rule says what happened to it."""
    from ops_dashboard.learning import impact, timeline
    rule = _manual_lesson("The rule that does not help.")
    _verdicts(int(rule["id"]), neutral=impact.MIN_SAMPLE)
    impact.retire_unhelpful()

    events = timeline.events("lesson", int(rule["id"]))
    assert [e["event"] for e in events] == ["retired"]
    ev = events[0]
    assert ev["created_at"] > 0
    detail = ev["detail"]
    # The numbers that said so: the tasks, the rate and the rescues.
    assert detail["total"] == impact.MIN_SAMPLE
    assert detail["rate"] == 0.0
    assert detail["rescued"] == 0
    assert detail["min_sample"] == impact.MIN_SAMPLE
    assert detail["retire_rate"] == impact.RETIRE_RATE
    # The report says which rule was retired, why and when.
    item = _item(impact.report(), int(rule["id"]))
    assert item["retired"] is True
    assert item["retired_at"] == ev["created_at"]
    assert impact.report()["retired"][0]["id"] == int(rule["id"])


def test_the_retired_rule_keeps_its_history(tmpdb):
    """The report still says what it was worth: it is archived, not deleted."""
    from ops_dashboard.learning import impact
    rule = _manual_lesson("The rule that does not help.")
    _verdicts(int(rule["id"]), helpful=2, neutral=impact.MIN_SAMPLE - 2)
    impact.retire_unhelpful()
    report = impact.report()
    item = _item(report, int(rule["id"]))
    assert item["total"] == impact.MIN_SAMPLE
    assert item["helpful"] == 2
    assert item["rate"] == round(200.0 / impact.MIN_SAMPLE, 1)
    assert report["total"] == impact.MIN_SAMPLE


# ── 2. a rule that was never measured is not retired ──────────────────────

def test_a_rule_that_was_never_measured_is_not_retired(tmpdb):
    """No verdict is not a bad verdict."""
    from ops_dashboard.learning import impact, lessons
    rule = _manual_lesson("The rule nobody measured yet.")
    item = _item(impact.report(), int(rule["id"]))
    assert item["total"] == 0
    assert item["verdict"] == "not_measured"
    assert impact.retire_unhelpful() == []
    assert lessons.get(int(rule["id"]))["status"] == "active"


# ── 3. a rule whose sample is too small is not retired ────────────────────

def test_a_rule_whose_sample_is_too_small_is_not_retired(tmpdb):
    """A rate of three tasks is a coincidence, not a rule that did not help."""
    from ops_dashboard.learning import impact, lessons
    rule = _manual_lesson("The rule with three verdicts.")
    _verdicts(int(rule["id"]), neutral=impact.MIN_SAMPLE - 1)
    item = _item(impact.report(), int(rule["id"]))
    assert item["enough"] is False
    assert item["verdict"] == "not_enough_tasks"
    assert impact.retire_unhelpful() == []
    assert lessons.get(int(rule["id"]))["status"] == "active"


# ── 4. the person can undo the retirement ─────────────────────────────────

def test_the_person_can_undo_the_retirement(tmpdb):
    from ops_dashboard.learning import impact, lessons, observations, timeline
    rule = _manual_lesson("The rule that does not help.")
    _verdicts(int(rule["id"]), neutral=impact.MIN_SAMPLE)
    impact.retire_unhelpful()
    assert lessons.get(int(rule["id"]))["status"] == "archived"

    restored = lessons.restore(int(rule["id"]))
    assert restored["status"] == "active"
    # It goes into the prompt of the next task again.
    items = observations.select_for_session("do the thing", "/Users/alex/repo")
    assert [int(i["id"]) for i in items] == [int(rule["id"])]
    # The undo is an event of the timeline too.
    events = timeline.events("lesson", int(rule["id"]))
    assert [e["event"] for e in events] == ["restored", "retired"]


def test_the_undo_is_not_undone_by_the_next_sweep(tmpdb):
    """The rule is measured again from the undo: it needs new verdicts."""
    from ops_dashboard.learning import impact, lessons
    rule = _manual_lesson("The rule that does not help.")
    _verdicts(int(rule["id"]), neutral=impact.MIN_SAMPLE)
    impact.retire_unhelpful()
    lessons.restore(int(rule["id"]))
    assert impact.retire_unhelpful() == []
    assert lessons.get(int(rule["id"]))["status"] == "active"
    item = _item(impact.report(), int(rule["id"]))
    assert item["verdict"] == "not_enough_tasks"


def test_a_rule_that_the_person_archived_by_hand_is_not_restored(tmpdb):
    """That was the decision of the person, not the verdict of a rate."""
    from ops_dashboard.learning import lessons
    from ops_dashboard.learning.store import LearningError
    rule = _manual_lesson("The rule the person archived.")
    lessons.archive(int(rule["id"]))
    with pytest.raises(LearningError):
        lessons.restore(int(rule["id"]))


# ── the threshold is reachable with the volume of the loop ────────────────

def test_the_threshold_is_reachable_with_the_volume_of_tasks_the_loop_runs(tmpdb):
    """The number used, and why.

    The loop writes about fifteen verdicts per rule over the life of a rule
    (seventy-five verdicts over five rules). A threshold of twenty was
    never reachable, so no rule could ever be judged: every rule answered
    "not enough tasks". Ten is the smallest sample that can tell a rule
    that never carried a task (0-2 of 10) from one that usually does
    (8-10 of 10), and it is reachable with the volume of tasks the loop
    really runs.
    """
    from ops_dashboard.learning import impact
    assert impact.MIN_SAMPLE == 10
    rule = _manual_lesson("The rule of the loop.")
    _verdicts(int(rule["id"]), helpful=15)
    item = _item(impact.report(), int(rule["id"]))
    assert item["total"] == 15
    assert item["enough"] is True
    assert item["verdict"] == "helps"
    assert impact.retire_unhelpful() == []


def test_the_sample_pools_over_the_life_of_the_rule(tmpdb):
    """A verdict is never dropped because it is old: it is not a window."""
    from ops_dashboard import db
    from ops_dashboard.learning import impact
    rule = _manual_lesson("The old rule.")
    _verdicts(int(rule["id"]), neutral=impact.MIN_SAMPLE)
    with db.db() as conn:
        conn.execute("UPDATE learning_outcomes SET created_at = created_at - 30 * 86400")
    item = _item(impact.report(), int(rule["id"]))
    assert item["total"] == impact.MIN_SAMPLE
    assert item["enough"] is True
    assert item["verdict"] == "does_not_help"


# ── one rule, one identity ────────────────────────────────────────────────

def test_the_rule_that_came_from_an_observation_is_measured_once(tmpdb):
    """The verdict of an observation is the verdict of the lesson it became."""
    from ops_dashboard import db
    from ops_dashboard.learning import impact, observations
    obs = observations.record("blocked", "dry-merge conflict with base",
                              repo_path="/Users/alex/repo")
    lesson = observations.approve_as_lesson(int(obs["id"]))
    impact.record("neutral", observation_ids=[int(obs["id"])], session_id=1, task_id=1)
    report = impact.report()
    # The report speaks of one rule: the lesson.
    assert [i["id"] for i in report["items"]] == [int(lesson["id"])]
    item = report["items"][0]
    assert item["kind"] == "lesson"
    assert item["total"] == 1
    assert item["neutral"] == 1
    # And the row is written under the name of the rule.
    with db.db() as conn:
        rows = conn.execute("SELECT kind, ref_id FROM learning_outcomes").fetchall()
    assert [(r["kind"], int(r["ref_id"])) for r in rows] == [("lesson", int(lesson["id"]))]


def test_the_two_halves_of_a_rule_are_one_verdict(tmpdb):
    """The rule was measured as the observation and as the lesson: one verdict."""
    from ops_dashboard.learning import impact, observations
    obs = observations.record("blocked", "dry-merge conflict with base",
                              repo_path="/Users/alex/repo")
    lesson = observations.approve_as_lesson(int(obs["id"]))
    impact.record("neutral", observation_ids=[int(obs["id"])], session_id=1, task_id=1)
    impact.record("helpful", lesson_ids=[int(lesson["id"])], session_id=1, task_id=2)
    report = impact.report()
    assert len(report["items"]) == 1
    item = report["items"][0]
    assert item["total"] == 2
    assert item["neutral"] == 1
    assert item["helpful"] == 1


def test_the_migration_moves_the_verdicts_of_an_observation_to_its_lesson():
    """The rows the loop wrote under two names move to the one name."""
    from ops_dashboard import migrations
    conn = sqlite3.connect(":memory:")
    migrations.run_migrations(conn)
    conn.execute("INSERT INTO lessons (text, scope, status, source_kind, created_at, updated_at)"
                 " VALUES ('the rule', 'global', 'active', 'manual', 1, 1)")
    conn.execute("INSERT INTO learning_observations (kind, signature, detail, repo_hash,"
                 " occurrences, first_seen, last_seen, created_at)"
                 " VALUES ('blocked', 'dry_merge_conflict', 'd', 'h', 1, 1, 1, 1)")
    conn.execute("UPDATE learning_observations SET lesson_id = 1 WHERE id = 1")
    conn.execute("INSERT INTO learning_outcomes (kind, ref_id, outcome, session_id, task_id,"
                 " created_at) VALUES ('observation', 1, 'neutral', 1, 1, 1)")
    migrations._mig_54_one_rule_one_identity(conn)
    rows = conn.execute("SELECT kind, ref_id FROM learning_outcomes").fetchall()
    assert [(r[0], int(r[1])) for r in rows] == [("lesson", 1)]
    # It is idempotent: running it again does not break anything.
    migrations._mig_54_one_rule_one_identity(conn)
    rows = conn.execute("SELECT kind, ref_id FROM learning_outcomes").fetchall()
    assert [(r[0], int(r[1])) for r in rows] == [("lesson", 1)]


def test_the_migration_54_creates_the_timeline_of_the_rules():
    from ops_dashboard import migrations
    conn = sqlite3.connect(":memory:")
    applied = migrations.run_migrations(conn)
    assert 54 in [v for v, _ in applied]
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "learning_rule_events" in tables
    assert migrations.run_migrations(conn) == []


# ── the loop: the first prompt of the next task ───────────────────────────

def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, env={**os.environ, **GIT_ENV, "HOME": str(cwd)}).stdout


class Scripted:
    """Replies from a list; records what it was sent."""

    name = "openai"
    model = "m"
    last_usage = None

    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def ask(self, system, messages, **kw):
        self.calls.append([dict(m) for m in messages])
        return self.replies.pop(0) if self.replies else json.dumps({"final": "done"})


@pytest.fixture()
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "s.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    from ops_dashboard import db

    monkeypatch.setattr(db, "DB_PATH", dbp)
    db.init_db()
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("x = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    monkeypatch.setenv(W.WORKTREES_ENV, str(tmp_path / "wt-root"))
    store = SessionStore()
    store.mark_repo(str(repo))
    store.set_model_price("openai", "m", in_cents_per_mtok=0, out_cents_per_mtok=10_000)

    def session(name="s", provider="openai"):
        sid = store.create_session(name=name, role=name, provider=provider, model="m",
                                   repo_path=str(repo), base_ref="main", budget_cost_cents=10_000,
                                   max_iterations=limits.DEFAULT_MAX_ITERATIONS)
        info = W.create(repo, "main", session_id=sid, role=name)
        store.set_session_worktree(sid, info.path, info.branch)
        return sid

    return {"store": store, "repo": repo, "session": session}


def _writes_and_finishes(path="src/app.py", content="x = 2\n"):
    return [
        json.dumps({"tool": "claim", "args": {"patterns": [path]}}),
        json.dumps({"tool": "write_file", "args": {"path": path, "content": content}}),
        json.dumps({"final": "done"}),
    ]


def _run_task(env, sid, prov):
    store = env["store"]
    runner = SessionRunner(store, sid, provider_factory=lambda s: prov)
    return runner.run_task(store.claim_task(sid))


def test_the_first_prompt_of_the_next_task_does_not_carry_the_retired_rule(env):
    """The rule is not in the block of the next task: the loop acts on it."""
    from ops_dashboard.learning import impact
    rule = _manual_lesson("Rebase before writing.")
    _verdicts(int(rule["id"]), neutral=impact.MIN_SAMPLE)
    impact.retire_unhelpful()

    sid = env["session"]()
    env["store"].enqueue_task(title="do it", prompt="do it", assigned_session_id=sid)
    prov = Scripted(_writes_and_finishes())
    _run_task(env, sid, prov)
    first_prompt = prov.calls[0][0]["content"]
    assert "Rebase before writing." not in first_prompt


def test_the_loop_retires_a_rule_that_the_tasks_of_the_session_judged(env):
    """The measurement of a task that ends retires the rule right away."""
    from ops_dashboard.learning import impact, lessons
    rule = _manual_lesson("Rebase before writing.")
    _verdicts(int(rule["id"]), neutral=impact.MIN_SAMPLE - 1)
    sid = env["session"]()
    env["store"].enqueue_task(title="do it", prompt="do it", assigned_session_id=sid)
    prov = Scripted(_writes_and_finishes())
    _run_task(env, sid, prov)
    # The task carried the rule: the runner wrote the event of the injection
    # and the verdict of the task.
    item = _item(impact.report(), int(rule["id"]))
    assert item["total"] == impact.MIN_SAMPLE
    assert item["verdict"] == "does_not_help"
    # The rule does not go into the prompt of the next task any more.
    assert lessons.get(int(rule["id"]))["status"] == "archived"


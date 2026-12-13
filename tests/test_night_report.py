"""The report of the night: what the loop did while the person was asleep
(task #177).

The loop works without the person: a session keeps working until its gate
is green, a job of the agent runs at its hour, the scheduler is a daemon
and the rules that never help are retired. All of that happens at night,
and nothing told the person about it.

The report is built out of what the loop already wrote down, so it cannot
fail on its own, and it is honest:

* a night with nothing is a night with nothing;
* a failure of the night is a failure, and it is named;
* a task that was rescued by hand is **not** a success of the loop: the
  tasks the loop carried on its own and the tasks a hand carried are two
  numbers, never one;
* the report never reuses yesterday's numbers: it is built from the
  database for the night it is about, every time it is asked for.

    pytest tests/test_night_report.py -v
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess

import pytest

from ops_dashboard.sessions import SessionStore


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """A database of the loop, a repository marked for sessions and a store."""
    dbp = tmp_path / "s.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    from ops_dashboard import db

    monkeypatch.setattr(db, "DB_PATH", dbp)
    db.init_db()

    repo = tmp_path / "repo"
    repo.mkdir()
    git_env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t",
                   HOME=str(tmp_path))
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, env=git_env, check=True)
    (repo / "a.py").write_text("X = 1\n")
    subprocess.run(["git", "add", "."], cwd=repo, env=git_env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "i"], cwd=repo, env=git_env, check=True)

    from ops_dashboard.sessions import worktrees as W

    monkeypatch.setenv(W.WORKTREES_ENV, str(tmp_path / "wt"))
    store = SessionStore()
    store.mark_repo(str(repo))
    return dict(store=store, repo=str(repo))


def _session(store, repo, *, name="a session", status="closed", when=None):
    """A session that wrote something down during the night.

    It starts idle (a session claims a task only while it can work), and the
    status it ends in is set by :func:`_close`.
    """
    sid = store.create_session(name=name, role="engineer", provider="openai", model="m",
                               repo_path=repo, base_ref="main", budget_cost_cents=1000)
    store.set_session_status(sid, "idle")
    store.record_event(sid, "task.started", {"title": "t"}, tokens_in=1000, tokens_out=2000)
    if when is not None:
        with store._tx() as c:
            c.execute("UPDATE session_events SET created_at = ? WHERE session_id = ?",
                      (int(when.timestamp()), int(sid)))
    return sid


def _close(store, sid, status="closed", error=None):
    """The session ends (and how it ended)."""
    if error:
        with store._tx() as c:
            c.execute("UPDATE agent_sessions SET last_error = ? WHERE id = ?",
                      (error, int(sid)))
    store.set_session_status(sid, status)


def _task(store, sid, *, title="a task", status="done", when=None):
    """A task that the session claimed and that ended."""
    tid = store.enqueue_task(title=title, prompt="p", assigned_session_id=sid)
    store.claim_task(sid)
    assert store.set_task_status(tid, sid, status, result_summary="done")
    if when is not None:
        # The task ended during the night: that is when it was written down.
        with store._tx() as c:
            c.execute("UPDATE session_tasks SET updated_at = ? WHERE id = ?",
                      (int(when.timestamp()), int(tid)))
    return tid


# ── the report of a night with work ─────────────────────────────────────────

def test_the_report_says_what_the_loop_did(env):
    """A night with work: the sessions that ran, the tasks that closed, the
    cost."""
    from ops_dashboard import night

    store = env["store"]
    night_of = dt.date(2026, 12, 12)
    sid = _session(store, env["repo"], name="night session",
                   when=dt.datetime(2026, 12, 12, 3, 0))
    _task(store, sid, title="the evals pass", when=dt.datetime(2026, 12, 12, 3, 5))
    _close(store, sid)

    report = night.build_report(night_of, store=store)
    assert report["ok"] is True
    assert report["empty"] is False
    assert report["sessions"]["ran"] == 1
    assert report["tasks"]["closed"] == 1
    assert report["date"] == "2026-12-12"
    # The cost of the night is the cost of its sessions.
    assert report["cost_cents"] >= 0


def test_a_task_that_a_hand_carried_is_not_a_success_of_the_loop(env):
    """The rescues are a number of their own: a task that was carried by
    hand is not a task the loop carried on its own."""
    from ops_dashboard import night

    store = env["store"]
    night_of = dt.date(2026, 12, 12)
    sid = _session(store, env["repo"], when=dt.datetime(2026, 12, 12, 2, 0))
    _task(store, sid, title="carried by the loop", when=dt.datetime(2026, 12, 12, 2, 10))
    rescued = _task(store, sid, title="carried by a hand",
                    when=dt.datetime(2026, 12, 12, 2, 20))
    _close(store, sid)

    # The task that a hand carried: the session left it in a failure and the
    # owner took it afterwards. Those are the two marks the loop leaves.
    store.record_event(sid, "task.ended", {"task_status": "failed"}, task_id=rescued)
    store.record_event(sid, "task.reviewed", {"decision": "accept"}, task_id=rescued)
    with store._tx() as c:
        c.execute("UPDATE session_tasks SET result_summary = ? WHERE id = ?",
                  ("[accepted by user] the owner carried this task", int(rescued)))
        c.execute("UPDATE session_events SET created_at = ? WHERE session_id = ?",
                  (int(dt.datetime(2026, 12, 12, 2, 30).timestamp()), int(sid)))

    report = night.build_report(night_of, store=store)
    assert report["tasks"]["closed"] == 2
    assert report["tasks"]["rescued"] == 1


# ── the report of an empty night ────────────────────────────────────────────

def test_a_night_with_nothing_is_a_night_with_nothing(env):
    """The silence is not dressed up."""
    from ops_dashboard import night

    store = env["store"]
    report = night.build_report(dt.date(2026, 12, 10), store=store)
    assert report["empty"] is True
    assert report["sessions"]["ran"] == 0
    assert report["tasks"]["closed"] == 0
    assert report["failures"] == []
    # And the markdown says something about it.
    assert night.render_markdown(report)


# ── the report of a night with a failure ────────────────────────────────────

def test_a_failure_of_the_night_is_named(env):
    """A failure is a failure: the report says which one and why."""
    from ops_dashboard import night

    store = env["store"]
    sid = _session(store, env["repo"], when=dt.datetime(2026, 12, 12, 4, 0))
    _close(store, sid, status="failed", error="the provider said no")

    report = night.build_report(dt.date(2026, 12, 12), store=store)
    assert report["empty"] is False
    kinds = {f["kind"] for f in report["failures"]}
    assert "session" in kinds
    failure = next(f for f in report["failures"] if f["kind"] == "session")
    assert "the provider said no" in failure["why"]


def test_the_report_never_reuses_the_numbers_of_another_night(env):
    """The report of the 12th is the 12th, and the 13th is the 13th."""
    from ops_dashboard import night

    store = env["store"]
    _session(store, env["repo"], name="of the 12th",
             when=dt.datetime(2026, 12, 12, 3, 0))
    _session(store, env["repo"], name="of the 13th",
             when=dt.datetime(2026, 12, 13, 3, 0))

    twelve = night.build_report(dt.date(2026, 12, 12), store=store)
    thirteen = night.build_report(dt.date(2026, 12, 13), store=store)
    assert twelve["date"] == "2026-12-12"
    assert thirteen["date"] == "2026-12-13"
    names12 = {s["name"] for s in twelve["sessions"]["items"]}
    names13 = {s["name"] for s in thirteen["sessions"]["items"]}
    assert names12 == {"of the 12th"}
    assert names13 == {"of the 13th"}


def test_the_report_is_json_safe(env):
    """The answer of the API is JSON: nothing of the report is a date."""
    from ops_dashboard import night

    store = env["store"]
    _session(store, env["repo"], when=dt.datetime(2026, 12, 12, 3, 0))
    report = night.build_report(dt.date(2026, 12, 12), store=store)
    text = json.dumps(report)
    assert "2026-12-12" in text

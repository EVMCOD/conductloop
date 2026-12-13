"""The recovery of the supervisor must not steal the work of another process
(task #173).

The supervisor of a process marks the sessions it does not own as ``stalled``
when it starts: they are the ones a previous process left live. But a session
that **another live process** is working on is not left by a previous
process, and marking it stalled kills work that is running: the agent of the
director, while the app starts, for instance. It happened on 2026-12-12: the
session 174 was marked ``stalled`` ("process restarted while running") two
minutes after it started, while its CLI was writing in its worktree.

The truth about a session of another process is in the database — the runner
of that session is not in this one:

* the **cycle** that has not ended: the session is running the CLI or
  measuring its gate, and the heartbeat does not beat while it does;
* the **heartbeat**: it beats between the iterations of the runner, so a
  session that beats is a session that is alive.

    pytest tests/test_sessions_recover_alive.py -v
"""
from __future__ import annotations

import os
import subprocess

import pytest

from ops_dashboard.sessions import SessionStore
from ops_dashboard.sessions import worktrees as W
from ops_dashboard.sessions.supervisor import Supervisor

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_NOSYSTEM": "1"}


def g(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env={**os.environ, **GIT_ENV, "HOME": str(cwd)}).stdout


@pytest.fixture()
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "s.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    from ops_dashboard import db

    monkeypatch.setattr(db, "DB_PATH", dbp)
    db.init_db()
    repo = tmp_path / "repo"
    repo.mkdir()
    g(repo, "init", "-q", "-b", "main")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("VALUE = 1\n")
    g(repo, "add", ".")
    g(repo, "commit", "-q", "-m", "init")
    monkeypatch.setenv(W.WORKTREES_ENV, str(tmp_path / "wt-root"))
    store = SessionStore()
    store.mark_repo(str(repo))

    def session(name="s", *, status="running"):
        sid = store.create_session(name=name, role=name, provider="openai", model="m",
                                   repo_path=str(repo), base_ref="main",
                                   budget_cost_cents=10_000)
        info = W.create(repo, "main", session_id=sid, role=name)
        store.set_session_worktree(sid, info.path, info.branch)
        if status:
            store.set_session_status(sid, status)
        return sid

    return dict(store=store, repo=repo, session=session)


def _sup(store, *, stale_after_s: int = 900):
    return Supervisor(store, stale_after_s=stale_after_s)


# ── the session that another process is running ─────────────────────────────

def test_a_session_that_beats_is_not_stolen(env):
    """The heartbeat says it is alive: it is the work of another process."""
    store = env["store"]
    sid = env["session"](status="running")
    store.heartbeat(sid)
    sup = _sup(store)
    assert sup.recover() == []
    assert store.get_session(sid)["status"] == "running"


def test_a_session_that_is_in_a_cycle_is_not_stolen(env):
    """A session that runs the CLI or measures its gate does not beat the
    heartbeat: the cycle that has not ended is the truth about it."""
    store = env["store"]
    sid = env["session"](status="running")
    # The heartbeat is old: the session is in a long turn.
    store.set_session_status(sid, "running")
    store.record_event(sid, "run.cycle_started", {"cycle": 1})
    sup = _sup(store, stale_after_s=0)   # even with a zero window
    assert sup.recover() == []
    assert store.get_session(sid)["status"] == "running"


def test_a_session_left_by_a_dead_process_is_stalled(env):
    """The recovery keeps its meaning: a session that nobody works on and
    that stopped beating is marked stalled, and it is never relaunched."""
    store = env["store"]
    sid = env["session"](status="running")
    # Nobody beats it: the heartbeat is old (the window is zero, so it is
    # old for anybody).
    sup = _sup(store, stale_after_s=0)
    assert sup.recover() == [sid]
    session = store.get_session(sid)
    assert session["status"] == "stalled"
    assert "process restarted" in (session["last_error"] or "")
    kinds = [e["kind"] for e in store.list_events(sid, limit=100)]
    assert "session.stalled" in kinds


def test_the_recovery_does_not_touch_a_session_of_this_process(env):
    """A session that this process runs is its own: the recovery does not
    mark it (it is not in ``running()`` yet, but it beats)."""
    store = env["store"]
    sid = env["session"](status="running")
    store.heartbeat(sid)
    sup = _sup(store)
    assert sup.recover() == []
    assert store.get_session(sid)["status"] == "running"

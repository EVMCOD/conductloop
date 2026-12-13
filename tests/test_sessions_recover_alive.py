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

* the **process that owns it**: the owner writes its pid when its thread
  takes the session, and a pid that is still alive is a process that is
  still working on it;
* the **cycle** that has not ended: the session is running the CLI or
  measuring its gate, and that takes minutes with no beat of the heartbeat
  in between;
* the **order**: a session created after this process began belongs to a
  process that started later.

The heartbeat is not one of them: it beats between the iterations of the
runner, so a session that just started beats too, and a session left by a
dead process looks alive for a few seconds.

    pytest tests/test_sessions_recover_alive.py -v
"""
from __future__ import annotations

import os
import subprocess

import pytest

from ops_dashboard.sessions import SessionStore
from ops_dashboard.sessions import worktrees as W
from ops_dashboard.sessions.supervisor import OWNER_EVENT, Supervisor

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

    def session(name="s", *, status="running", created_at=None):
        sid = store.create_session(name=name, role=name, provider="openai", model="m",
                                   repo_path=str(repo), base_ref="main",
                                   budget_cost_cents=10_000)
        info = W.create(repo, "main", session_id=sid, role=name)
        store.set_session_worktree(sid, info.path, info.branch)
        if status:
            store.set_session_status(sid, status)
        if created_at is not None:
            with store._tx() as c:
                c.execute("UPDATE agent_sessions SET created_at = ? WHERE id = ?",
                          (int(created_at), sid))
        return sid

    return dict(store=store, repo=repo, session=session)


def _sup(store, **kw):
    return Supervisor(store, **kw)


# ── the session that another process is running ─────────────────────────────

def test_a_session_of_a_process_that_started_later_is_not_stolen(env):
    """A session created after this process began belongs to a process that
    started later: it is not a leftover of a previous one."""
    store = env["store"]
    import time
    sid = env["session"](status="running", created_at=int(time.time()) + 3600)
    sup = _sup(store)
    assert sup.recover() == []
    assert store.get_session(sid)["status"] == "running"


def test_a_session_that_is_in_a_cycle_is_not_stolen(env):
    """A session that runs the CLI or measures its gate does not beat the
    heartbeat: the cycle that has not ended is the truth about it."""
    store = env["store"]
    sid = env["session"](status="running")
    store.record_event(sid, "run.cycle_started", {"cycle": 1})
    sup = _sup(store)
    assert sup.recover() == []
    assert store.get_session(sid)["status"] == "running"


def test_a_session_whose_owner_is_alive_is_not_stolen(env):
    """The owner writes its pid when it takes the session: a pid that is
    still alive is a process that is still working on it."""
    store = env["store"]
    sid = env["session"](status="running")
    store.record_event(sid, OWNER_EVENT, {"pid": os.getpid()})
    sup = _sup(store)
    assert sup.recover() == []
    assert store.get_session(sid)["status"] == "running"


def test_a_session_whose_owner_is_gone_is_stolen(env):
    """The owner is not there any more: the session is a leftover."""
    store = env["store"]
    sid = env["session"](status="running")
    store.record_event(sid, OWNER_EVENT, {"pid": 999_999})
    sup = _sup(store)
    assert sup.recover() == [sid]
    assert store.get_session(sid)["status"] == "stalled"


def test_a_session_left_by_a_dead_process_is_stalled(env):
    """The recovery keeps its meaning: a session that nobody works on and
    that stopped beating is marked stalled, and it is never relaunched."""
    store = env["store"]
    sid = env["session"](status="running")
    sup = _sup(store)
    assert sup.recover() == [sid]
    session = store.get_session(sid)
    assert session["status"] == "stalled"
    assert "process restarted" in (session["last_error"] or "")
    kinds = [e["kind"] for e in store.list_events(sid, limit=100)]
    assert "session.stalled" in kinds


def test_the_recovery_does_not_touch_a_session_of_this_process(env):
    """A session that this process runs is its own: the recovery does not
    relaunch it, and a person decides."""
    store = env["store"]
    sid = env["session"](status="running")
    sup = _sup(store)
    assert sup.recover() == [sid]     # nobody owns it and it is not in running()
    assert store.get_session(sid)["status"] == "stalled"


def test_a_cycle_that_ended_without_saying_so_is_not_a_cycle(env):
    """A cycle that has not ended in the events, of a session that is not
    running any more, is a cycle that ended without saying so.

    A session that waits for a person is not working: if the events said
    otherwise, the recovery of the supervisor would spare it for ever and
    the report of the night would count it as a session that ran.
    """
    store = env["store"]
    sid = env["session"](status="waiting_human")
    store.record_event(sid, "run.cycle_started", {"cycle": 1})
    sup = _sup(store)
    # The session is waiting for a person: it is not a leftover to steal.
    assert sup.recover() == []
    assert store.get_session(sid)["status"] == "waiting_human"
    # And the database says the same.
    assert store.cycle_progress(sid)["in_cycle"] is False

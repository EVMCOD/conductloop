"""The concurrency slots of the sessions: no dumb blocks.

A session that is idle and has nothing in flight is not working: it waits for
a human (a task to review, a question to answer). It used to hold a
concurrency slot anyway, and three finished sessions were enough to stop the
person from starting a fourth one. Now an idle session only holds a slot when
it still has a task in flight, and the chat closes the oldest idle session to
make room when the limit is really reached.
"""
from __future__ import annotations

import pytest

from ops_dashboard.sessions import SessionStore
from ops_dashboard.sessions.limits import SessionLimitError


@pytest.fixture()
def env(tmp_path, monkeypatch):
    path = tmp_path / "s.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(path))
    from ops_dashboard import db
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db()
    store = SessionStore()
    repo = store.mark_repo(str(tmp_path / "repo"), project_key="demo")
    return store, repo


def _session(store, repo, **kw):
    args = dict(name="backend", role="backend", provider="openai", model="gpt-x",
                repo_path=repo, base_ref="main", budget_cost_cents=200, max_active=1)
    args.update(kw)
    return store.create_session(**args)


def _working_task(store, sid, status="running"):
    """A task of the session, in the state given."""
    tid = store.enqueue_task(title="t", prompt="do it", assigned_session_id=sid)
    store.claim_task(sid, tid)
    if status != "claimed":
        store.set_task_status(tid, sid, status)
    return tid


# ── what holds a slot ───────────────────────────────────────────────────────

def test_a_session_that_is_working_holds_a_slot(env):
    store, repo = env
    sid = _session(store, repo)
    assert store.get_session(sid)["status"] == "created"
    with pytest.raises(SessionLimitError):
        _session(store, repo, name="another")


def test_an_idle_session_with_nothing_to_do_does_not_hold_a_slot(env):
    store, repo = env
    sid = _session(store, repo)
    store.set_session_status(sid, "idle")
    # The session is still there, but it is not working: it must not stop
    # another one from starting.
    assert store.get_session(sid)["status"] == "idle"
    other = _session(store, repo, name="another")
    assert other != sid


def test_an_idle_session_with_a_finished_task_does_not_hold_a_slot(env):
    store, repo = env
    sid = _session(store, repo)
    tid = _working_task(store, sid, status="needs_review")
    store.set_session_status(sid, "idle")
    # The work is done and waits for the human: the session is not working.
    assert store.get_task(tid)["status"] == "needs_review"
    assert _session(store, repo, name="another") != sid


def test_an_idle_session_with_work_in_flight_holds_a_slot(env):
    store, repo = env
    sid = _session(store, repo)
    _working_task(store, sid, status="running")
    store.set_session_status(sid, "idle")
    # Here the work is still going: the slot is held.
    with pytest.raises(SessionLimitError):
        _session(store, repo, name="another")


def test_the_sessions_that_hold_a_slot_are_listed(env):
    store, repo = env
    idle = _session(store, repo, name="idle")
    store.set_session_status(idle, "idle")
    busy = _session(store, repo, name="busy", max_active=2)
    store.set_session_status(busy, "running")
    stuck = _session(store, repo, name="stuck", max_active=3)
    _working_task(store, stuck, status="running")
    store.set_session_status(stuck, "idle")
    holders = [s["id"] for s in store.slot_holders()]
    assert busy in holders and stuck in holders
    assert idle not in holders
    assert [s["id"] for s in store.idle_sessions_with_work()] == [stuck]
    assert [s["id"] for s in store.idle_sessions_without_work()] == [idle]


# ── the git helper the fixtures need ───────────────────────────────────────────

GIT_ENV = dict(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_NOSYSTEM="1")


def _git(cwd, *args):
    import os
    import subprocess

    env = dict(os.environ)
    env.update(GIT_ENV)
    env["HOME"] = str(cwd)
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, env=env).stdout


# ── making room ─────────────────────────────────────────────────────────────

def test_making_room_closes_the_oldest_idle_session(env):
    store, repo = env
    first = _session(store, repo, name="first", max_active=3)
    second = _session(store, repo, name="second", max_active=3)
    store.set_session_status(first, "idle")
    store.set_session_status(second, "idle")
    closed = store.make_room()
    assert closed == [first]
    assert store.get_session(first)["status"] == "closed"
    assert store.get_session(second)["status"] == "idle"
    # The reason is written down: the sessions page shows the events.
    kinds = [e["kind"] for e in store.list_events(first)]
    assert "session.auto_closed" in kinds


def test_making_room_gives_the_task_of_the_closed_session_back_to_the_queue(env):
    store, repo = env
    sid = _session(store, repo, name="stuck", max_active=3)
    tid = _working_task(store, sid, status="running")
    store.set_session_status(sid, "idle")
    assert store.make_room() == [sid]
    task = store.get_task(tid)
    assert task["status"] == "queued" and task["owner_session_id"] is None


def test_making_room_prefers_the_session_with_work_in_flight(env):
    store, repo = env
    idle = _session(store, repo, name="idle", max_active=3)
    store.set_session_status(idle, "idle")
    stuck = _session(store, repo, name="stuck", max_active=3)
    _working_task(store, stuck, status="running")
    store.set_session_status(stuck, "idle")
    # The one that holds a slot is closed first: that is the one that frees it.
    assert store.make_room() == [stuck]
    assert store.get_session(idle)["status"] == "idle"


def test_making_room_with_nothing_idle_closes_nothing(env):
    store, repo = env
    sid = _session(store, repo, name="busy")
    store.set_session_status(sid, "running")
    assert store.make_room() == []
    assert store.get_session(sid)["status"] == "running"


# ── the chat makes room ─────────────────────────────────────────────────────

class _Supervisor:
    """The supervisor of the sessions, without the thread that runs them."""

    def __init__(self, store):
        self.store = store
        self.started = []

    def start(self, sid, stop_when_idle=False):
        self.started.append(sid)
        return True

    def provider_factory(self, s):
        from ops_dashboard import brain

        return brain.MockProvider()

    def running(self):
        return []


@pytest.fixture()
def chat_repo(tmp_path, monkeypatch):
    from ops_dashboard import db
    from ops_dashboard.sessions import worktrees as W

    dbp = tmp_path / "chat.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    monkeypatch.setenv(W.WORKTREES_ENV, str(tmp_path / "wt"))
    monkeypatch.setattr(db, "DB_PATH", dbp)
    db.init_db()
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    (path / "app.py").write_text("V = 1\n")
    _git(path, "add", ".")
    _git(path, "commit", "-q", "-m", "init")
    return path


def _ready(monkeypatch, store):
    """The chat with a provider set up and a supervisor that does not run."""
    from ops_dashboard import routes_sessions
    from ops_dashboard.sessions import providers

    sup = _Supervisor(store)
    monkeypatch.setattr(routes_sessions, "supervisor", lambda: sup)
    monkeypatch.setattr(providers, "session_defaults", lambda: dict(
        provider="openai", model="m", budget_cost_cents=100, flat_rate=False))
    return sup


def test_the_chat_closes_an_idle_session_to_make_room(chat_repo, monkeypatch):
    from ops_dashboard import code_delegate

    store = SessionStore()
    repo_row = store.mark_repo(str(chat_repo))
    # Two sessions working and one stuck with work in flight: the three hold
    # the three slots of the limit.
    for i in range(2):
        sid = store.create_session(name=f"busy{i}", role="r", provider="openai", model="m",
                                   repo_path=repo_row, base_ref="main", budget_cost_cents=100)
        store.set_session_status(sid, "running")
    stuck = store.create_session(name="stuck", role="r", provider="openai", model="m",
                                 repo_path=repo_row, base_ref="main", budget_cost_cents=100)
    tid = store.enqueue_task(title="t", prompt="p", assigned_session_id=stuck)
    store.claim_task(stuck, tid)
    store.set_session_status(stuck, "idle")
    sup = _ready(monkeypatch, store)

    out = code_delegate.start("fix the bug in app.py")
    assert out["ok"] is True and out["session_id"] != stuck
    # The stuck session was closed to make room, and its task went back to
    # the queue.
    assert store.get_session(stuck)["status"] == "closed"
    assert store.get_task(tid)["status"] == "queued"
    assert sup.started == [out["session_id"]]


def test_the_chat_says_when_the_limit_is_real(chat_repo, monkeypatch):
    from ops_dashboard import code_delegate

    store = SessionStore()
    repo_row = store.mark_repo(str(chat_repo))
    for i in range(3):
        sid = store.create_session(name=f"busy{i}", role="r", provider="openai", model="m",
                                   repo_path=repo_row, base_ref="main", budget_cost_cents=100)
        store.set_session_status(sid, "running")
    _ready(monkeypatch, store)

    out = code_delegate.start("fix the bug in app.py")
    # Three sessions are really working: there is nothing to close, and the
    # chat says why instead of failing in silence.
    assert out["ok"] is False and out["error"] == "session_refused"
    assert "3 active sessions" in out["message"]


def test_the_chat_is_not_blocked_by_finished_sessions(chat_repo, monkeypatch):
    from ops_dashboard import code_delegate

    store = SessionStore()
    repo_row = store.mark_repo(str(chat_repo))
    # Three sessions that finished their work and wait for the human: they
    # are not working, so they do not hold the slots.
    for i in range(3):
        sid = store.create_session(name=f"old{i}", role="r", provider="openai", model="m",
                                   repo_path=repo_row, base_ref="main", budget_cost_cents=100)
        tid = store.enqueue_task(title="t", prompt="p", assigned_session_id=sid)
        store.claim_task(sid, tid)
        store.set_task_status(tid, sid, "needs_review")
        store.set_session_status(sid, "idle")
    sup = _ready(monkeypatch, store)

    out = code_delegate.start("fix the bug in app.py")
    assert out["ok"] is True
    # None of the finished sessions was closed: none of them was in the way.
    for i in range(3):
        assert store.get_session(store.list_sessions()[i]["id"])["status"] == "idle"
    assert sup.started == [out["session_id"]]

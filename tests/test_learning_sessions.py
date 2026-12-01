"""What the code sessions learn from their own failures (task #16).

A session whose task ends ``blocked`` or ``failed`` leaves one observation in
the learning system: what kind of failure it was, how many times the same
thing happened and when it was seen for the last time. The same signature
three times in a row is a pattern — the thing the owner has to see — and not
an accident.

The observation is structured and private: no path, no secret and no text of
the session; the repository is a hash of its path, never the path itself.

No network: the only socket is the in-process HTTP server on 127.0.0.1.
"""
from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from ops_dashboard.sessions import SessionStore, limits
from ops_dashboard.sessions import worktrees as W
from ops_dashboard.sessions.runner import SessionRunner

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_NOSYSTEM": "1"}


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, env={**os.environ, **GIT_ENV, "HOME": str(cwd)}).stdout


@pytest.fixture()
def tmpdb(tmp_path, monkeypatch):
    from ops_dashboard import db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "learn.db")
    db.init_db()
    return db


# ── migration 45 ───────────────────────────────────────────────────────────

def test_migration_45_creates_the_observations_table():
    from ops_dashboard import migrations
    conn = sqlite3.connect(":memory:")
    applied = migrations.run_migrations(conn)
    assert 45 in [v for v, _ in applied]
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "learning_observations" in tables
    assert migrations.run_migrations(conn) == []  # idempotent


def test_the_observations_table_only_accepts_a_blocked_or_failed_task():
    from ops_dashboard import migrations
    conn = sqlite3.connect(":memory:")
    migrations.run_migrations(conn)
    ins = ("INSERT INTO learning_observations (kind, signature, repo_hash, occurrences,"
           " first_seen, last_seen, created_at) VALUES (?, 'x', '', 1, 0, 0, 0)")
    conn.execute(ins, ("blocked",))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(ins, ("done",))


# ── the observation ────────────────────────────────────────────────────────

def test_the_reasons_of_the_runner_become_signatures(tmpdb):
    from ops_dashboard.learning import observations
    assert observations.classify("dry-merge conflict with base") == "dry_merge_conflict"
    assert observations.classify("integration check failed: boom") == "integration_check_failed"
    assert observations.classify("worktree: boom") == "worktree_error"
    assert observations.classify("budget exhausted (100%)") == "budget_exhausted"
    assert observations.classify("token budget exhausted") == "token_budget_exhausted"
    # A reason that is not in the vocabulary is never stored as a signature.
    assert observations.classify("algo raro") == "other"
    assert observations.classify(None) == "unknown"


def test_an_observation_counts_the_patterns(tmpdb):
    from ops_dashboard.learning import observations
    observations.record("blocked", "dry-merge conflict with base", session_id=1, task_id=1,
                        repo_path="/Users/ana/repo")
    observations.record("blocked", "dry-merge conflict with base", session_id=2, task_id=2,
                        repo_path="/Users/ana/repo")
    observations.record("blocked", "worktree: boom", session_id=3, task_id=3,
                        repo_path="/Users/ana/repo")
    out = observations.recent_lessons()
    assert out["total"] == 3
    assert out["patterns"] == 2
    assert out["recurring"] == 1
    items = {i["signature"]: i for i in out["items"]}
    assert items["dry_merge_conflict"]["count"] == 2
    assert items["dry_merge_conflict"]["recurring"] is True
    assert items["worktree_error"]["recurring"] is False


def test_an_observation_keeps_no_path_and_no_secret(tmpdb):
    from ops_dashboard.learning import observations
    observations.record("blocked", "worktree: /Users/enriquevaleros/repo/.git is locked",
                        session_id=1, task_id=1, repo_path="/Users/enriquevaleros/repo")
    item = observations.recent_lessons()["items"][0]
    assert "/Users" not in item["detail"]
    assert "enriquevaleros" not in item["detail"]
    assert item["repo"] == observations.repo_hash("/Users/enriquevaleros/repo")
    assert "enriquevaleros" not in item["repo"]
    assert observations.repo_hash("/Users/enriquevaleros/repo") != \
        observations.repo_hash("/Users/otro/repo")


def test_only_a_blocked_or_failed_task_is_observed(tmpdb):
    from ops_dashboard.learning import observations
    assert observations.record("done", "all good") is None
    assert observations.record("blocked", "worktree: boom") is not None
    assert observations.recent_lessons()["total"] == 1


# ── a session that ends badly ──────────────────────────────────────────────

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

    def session(name="s"):
        sid = store.create_session(name=name, role=name, provider="openai", model="m",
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


def _session(env, title="do it"):
    """A session with one task queued (the worktree exists from now on)."""
    store = env["store"]
    sid = env["session"]()
    store.enqueue_task(title=title, prompt="do it", assigned_session_id=sid)
    return sid


def _run_task(env, sid, prov):
    store = env["store"]
    runner = SessionRunner(store, sid, provider_factory=lambda s: prov)
    return runner.run_task(store.claim_task(sid))


def _run(env, prov, title="do it"):
    sid = _session(env, title)
    return _run_task(env, sid, prov), sid


def _base_moves_on(repo, path="src/app.py", value=3):
    """The base branch changes the same file the agent is going to change."""
    p = repo / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"x = {value}\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "other change")


def test_a_session_that_finishes_well_learns_nothing(env):
    from ops_dashboard.learning import observations
    _run(env, Scripted(_writes_and_finishes()))
    assert observations.recent_lessons()["total"] == 0


def test_a_blocked_session_leaves_one_observation(env):
    """The session writes a file that conflicts with the base: the task ends
    ``blocked`` and the learning system keeps the pattern."""
    from ops_dashboard.learning import observations
    sid = _session(env)
    _base_moves_on(env["repo"])
    out = _run_task(env, sid, Scripted(_writes_and_finishes()))
    assert out.task_status == "blocked"
    out = observations.recent_lessons()
    assert out["total"] == 1
    item = out["items"][0]
    assert item["kind"] == "blocked"
    assert item["signature"] == "dry_merge_conflict"
    assert item["count"] == 1
    assert item["recurring"] is False


def test_the_same_blockage_twice_is_a_pattern(env):
    """The same signature twice: the second one is not an accident."""
    from ops_dashboard.learning import observations
    repo = env["repo"]
    # A blocked task keeps its reservation, so the second session works on
    # another file (the pattern is the same: the merge with the base).
    for n, path in enumerate(("src/one.py", "src/two.py")):
        sid = _session(env)
        _base_moves_on(repo, path, 3 + n)
        out = _run_task(env, sid, Scripted(_writes_and_finishes(path)))
        assert out.task_status == "blocked"
    summary = observations.recent_lessons()
    assert summary["total"] == 2
    assert summary["recurring"] == 1
    assert summary["items"][0]["count"] == 2
    assert summary["items"][0]["recurring"] is True


def test_a_session_that_crashes_is_also_learned_from(env):
    """The supervisor gives up on a session: the session ends ``failed``."""
    from ops_dashboard.learning import observations
    store = env["store"]
    sid = env["session"]()
    store.set_session_status(sid, "failed", last_error="supervisor: ValueError('boom')")
    summary = observations.recent_lessons()
    assert summary["total"] == 1
    item = summary["items"][0]
    assert item["kind"] == "failed"
    assert item["signature"] == "session_crashed"


def test_a_task_the_owner_rejects_is_also_learned_from(env):
    from ops_dashboard.learning import observations
    store = env["store"]
    out, sid = _run(env, Scripted(_writes_and_finishes()))
    assert out.task_status == "needs_review"
    task = store.list_tasks(session_id=sid)[0]
    assert store.review_task(task["id"], accept=False, note="not what I asked for")
    summary = observations.recent_lessons()
    assert summary["total"] == 1
    item = summary["items"][0]
    assert item["kind"] == "failed"
    assert item["signature"] == "rejected_by_user"


def test_a_learned_observation_never_stores_the_path_of_the_repository(env):
    from ops_dashboard.learning import observations
    sid = _session(env)
    _base_moves_on(env["repo"])
    _run_task(env, sid, Scripted(_writes_and_finishes()))
    item = observations.recent_lessons()["items"][0]
    assert str(repo := env["repo"]) not in json.dumps(item)
    assert item["repo"] == observations.repo_hash(str(repo))


# ── the API ────────────────────────────────────────────────────────────────

def test_the_summary_of_the_learning_api_has_the_last_lessons(tmpdb):
    from ops_dashboard import learning
    from ops_dashboard.learning import observations
    observations.record("blocked", "dry-merge conflict with base", session_id=1, task_id=1)
    summary = learning.summary()
    assert "recent_lessons" in summary
    assert summary["recent_lessons"]["total"] == 1
    assert summary["recent_lessons"]["items"][0]["signature"] == "dry_merge_conflict"


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture
def server(tmpdb):
    from ops_dashboard.server import DashboardHandler

    class _Quiet(DashboardHandler):
        def log_message(self, *_a):
            pass

    port = _free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", port), _Quiet)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.shutdown()
        srv.server_close()


def _req(url, method="GET", body=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_the_route_of_the_last_lessons(server, tmpdb):
    from ops_dashboard.learning import observations
    observations.record("blocked", "dry-merge conflict with base", session_id=1, task_id=1)
    st, body = _req(server + "/api/learning/recent-lessons")
    assert st == 200
    data = json.loads(body)
    assert data["ok"] is True
    assert data["total"] == 1
    assert data["items"][0]["signature"] == "dry_merge_conflict"
    # The same summary is in the summary of the learning API.
    st, body = _req(server + "/api/learning/summary")
    assert st == 200
    assert json.loads(body)["recent_lessons"]["total"] == 1

"""What a run of a session moved (task #168).

At the end of every run the session measures three things — did the branch
advance, does it integrate with the base, do the evals of the repository hold
— and the verdict of the session is built on them:

* a run that advanced the branch and left the gate green ends as before;
* a run that advanced it and left the gate red ends saying what is red, with
  the evidence;
* a run that did not advance it ends the task: the session never starts
  another run of it.

The evals are measured offline (no provider call) and only when the
repository has them.
"""
from __future__ import annotations

import json
import os
import subprocess

import pytest

from ops_dashboard.sessions import SessionStore, limits
from ops_dashboard.sessions import worktrees as W
from ops_dashboard.sessions.runner import SessionRunner

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_NOSYSTEM": "1"}


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, env={**os.environ, **GIT_ENV, "HOME": str(cwd)}).stdout


def J(tool=None, final=None, **args):
    """One reply of the model: a tool call, or the report of the run."""
    return json.dumps({"final": final} if final is not None else {"tool": tool, "args": args})


class Scripted:
    """Replies from a list (then a default that never finishes the task)."""

    name = "openai"
    model = "m"
    last_usage = None

    def __init__(self, replies, default=None):
        self.replies, self.default = list(replies), default
        self.calls: list[list[dict]] = []

    def ask(self, system, messages, **kw):
        self.calls.append([dict(m) for m in messages])
        if self.replies:
            return self.replies.pop(0)
        return self.default or J("list_dir")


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
    (repo / "src" / "app.py").write_text("VALUE = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    monkeypatch.setenv(W.WORKTREES_ENV, str(tmp_path / "wt-root"))
    store = SessionStore()
    store.mark_repo(str(repo))
    store.set_model_price("openai", "m", in_cents_per_mtok=0, out_cents_per_mtok=10_000)

    def session(name="a", **kw):
        sid = store.create_session(name=name, role=name, provider="openai", model="m",
                                   repo_path=str(repo), base_ref="main", budget_cost_cents=10_000,
                                   max_iterations=kw.pop("max_iterations",
                                                         limits.DEFAULT_MAX_ITERATIONS),
                                   **kw)
        info = W.create(repo, "main", session_id=sid, role=name)
        store.set_session_worktree(sid, info.path, info.branch)
        return sid

    def task(sid, title="t", prompt="do it"):
        return store.enqueue_task(title=title, prompt=prompt, assigned_session_id=sid)

    return {"store": store, "repo": repo, "session": session, "task": task}


def _run(env, replies, **kw):
    """Run one task with a scripted model. Returns (outcome, session id, task id)."""
    store = env["store"]
    prov = Scripted(replies)
    sid = env["session"](**kw)
    tid = env["task"](sid)
    runner = SessionRunner(store, sid, provider_factory=lambda s: prov)
    return runner.run_task(store.claim_task(sid)), sid, tid


def _measured(store, sid):
    """The event that says what the run moved."""
    evs = [e for e in store.list_events(sid, limit=1000) if e["kind"] == "run.measured"]
    assert len(evs) == 1, [e["kind"] for e in store.list_events(sid, limit=1000)]
    return json.loads(evs[0]["payload"])


def _kinds(store, sid):
    return [e["kind"] for e in store.list_events(sid, limit=1000)]


# ── a run that advanced the branch ─────────────────────────────────────────

def test_a_run_that_advanced_the_branch_writes_the_three_measurements(env):
    """Every run writes the three measurements, with the evidence of each one."""
    out, sid, tid = _run(env, [J("claim", patterns=["src/app.py"]),
                                J("edit_file", path="src/app.py", old="VALUE = 1", new="VALUE = 2"),
                                J(final="the value is 2 now")])
    m = _measured(env["store"], sid)
    assert m["advanced"] is True
    assert m["commits"] == 1
    assert m["files_vs_base"] == ["src/app.py"]
    assert m["integrates"] is True and m["conflicts"] == []
    # A repository without evals is measured by the other two things, and the
    # event says so.
    assert m["evals"] is None
    assert m["evals_error"] == "the repository has no evals to measure"
    # Only the two things that could be measured are measured.
    assert m["measured"] == ["branch", "integration"]
    assert m["red"] is False
    # The run advanced the branch and the gate is green: it ends as before.
    assert out.task_status == "needs_review"
    assert env["store"].get_session(sid)["status"] == "idle"


# ── a run that did not advance the branch ──────────────────────────────────

def test_a_run_that_did_not_advance_the_branch_ends_the_task(env):
    """A run that did not advance the branch ends the task: the session never
    starts another run of it, and the reason says what was measured."""
    out, sid, tid = _run(env, [J(final="there was nothing to do here")])
    m = _measured(env["store"], sid)
    assert m["advanced"] is False
    assert m["commits"] == 0 and m["changed"] == [] and m["files_vs_base"] == []
    assert out.task_status == "needs_review"
    summary = env["store"].get_task(tid)["result_summary"]
    assert "the run did not advance the branch" in summary
    assert "the branch did not advance" in summary
    assert "the dry-merge is clean" in summary
    # The task is not in the queue any more: no other run of it.
    assert env["store"].claim_task(sid) is None


def test_a_run_that_left_no_work_at_all_is_blocked(env):
    """A run that left nothing behind (no file, no answer) is blocked: there
    is no work to review."""
    out, sid, tid = _run(env, [J(final="")])
    assert out.task_status == "blocked"
    session = env["store"].get_session(sid)
    assert session["status"] == "waiting_human"
    assert "the agent changed nothing" in (session["last_error"] or "")
    assert "the run did not advance the branch" in (session["last_error"] or "")


def test_the_gate_does_not_judge_a_run_that_has_not_finished(env):
    """A run that is cut short is not a run that is judged: it is a run that
    is continued, and the gate never blocks it."""
    out, sid, tid = _run(env, [], max_iterations=2)
    # The cap leaves the work ready to be taken (task #180): the run was not
    # judged, it was cut short.
    assert out.task_status == "needs_review"
    assert "run.measured" not in _kinds(env["store"], sid)
    assert env["store"].get_task(tid)["status"] == "needs_review"


# ── a run that advanced the branch and left the gate red ───────────────────

def _evals_that_do_not_hold(repo):
    """A repository with evals: a required case that cannot pass."""
    evals = repo / "evals"
    (evals / "mini").mkdir(parents=True)
    (evals / "mini" / "evals.json").write_text(json.dumps({
        "conductloop": {"suite": "mini", "target": "db.search"},
        "evals": [{"id": 1, "prompt": "a note that is not there",
                   "expected_output": "nothing is found",
                   "files": [], "assertions": [],
                   "conductloop": {"key": "mini-never", "required": True,
                                   "checks": [{"type": "results_count", "min": 1}]}}],
    }, indent=2), encoding="utf-8")
    (evals / "baseline.json").write_text(json.dumps({
        "version": 1,
        "policy": "fail if any required case fails or any score drops > 5 points",
        "overall": {"passed": 1, "total": 1, "score": 100.0},
        "suites": {"mini": {"passed": 1, "total": 1, "score": 100.0}},
        "cases": {"mini/mini-never": True},
    }, indent=2), encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "the evals of the repository")


def test_a_run_that_advanced_the_branch_and_left_the_gate_red_says_what_is_red(env):
    """The gate is red: the person reads what is red, with the evidence, in
    the event and in the summary of the task."""
    _evals_that_do_not_hold(env["repo"])
    out, sid, tid = _run(env, [J("claim", patterns=["src/app.py"]),
                                J("edit_file", path="src/app.py", old="VALUE = 1", new="VALUE = 2"),
                                J(final="the value is 2 now")])
    m = _measured(env["store"], sid)
    assert m["advanced"] is True
    assert m["evals"] is False
    assert m["red"] is True
    assert m["measured"] == ["branch", "integration", "evals"]
    assert m["evals_problems"], m
    assert any("required case failed" in p for p in m["evals_problems"]), m["evals_problems"]
    # The summary of the task says what is red, with the evidence.
    summary = env["store"].get_task(tid)["result_summary"]
    assert "the gate is red" in summary
    assert "required case failed" in summary
    assert "mini/mini-never" in summary
    # The work is there: the task waits for the person.
    assert out.task_status == "needs_review"
    assert env["store"].get_session(sid)["status"] == "idle"


def test_the_evals_of_the_repository_are_measured_offline(env):
    """The evals cost no provider call: they run in their own process, with
    the code of the branch, and the network is blocked while they run."""
    _evals_that_do_not_hold(env["repo"])
    out, sid, tid = _run(env, [J("claim", patterns=["src/app.py"]),
                                J("edit_file", path="src/app.py", old="VALUE = 1", new="VALUE = 2"),
                                J(final="the value is 2 now")])
    m = _measured(env["store"], sid)
    assert m["evals_measured"] is True
    assert m["evals"] is False
    assert m["evals_score"] == 0.0
    assert m["evals_baseline"] == 100.0

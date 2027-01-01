"""The truth of the queue of the loop (task #305).

The loop leaves its work on a branch and waits for a person. But the work is
integrated in many ways: the person merges the branch, the pull request is
merged on GitHub, the branch is deleted by hand, the worktree is pruned. The
queue of the app kept saying "waiting for a review" for work that had landed
long before — on the live database of 31 December 2026, **109 of the 114
tasks that were waiting were already in ``main``**, and not one of the 114
carried the commits of its branch, so there was nothing to review.

What is checked here:

* the work that is already in the base is closed as done, with a note that
  says why (the loop did not approve it: a hand integrated it);
* the work that is still ahead waits for a person;
* the work that is gone is blocked, and the failure is learned;
* the dry run answers the same question and writes nothing;
* a session that finishes its work leaves the commit of its branch on the
  task, so the card of the review has something to show;
* the report of the night counts the reconciled tasks apart, so the trend of
  the loop does not read a night of bookkeeping as a night of work.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
from pathlib import Path

import pytest
from test_sessions_api import api  # noqa: F401  (the fixture of the real HTTP server)

from ops_dashboard import night
from ops_dashboard.sessions import SessionStore, limits, reconcile
from ops_dashboard.sessions import worktrees as W
from ops_dashboard.sessions.runner import SessionRunner

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_NOSYSTEM": "1"}


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, env={**os.environ, **GIT_ENV, "HOME": str(cwd)}).stdout


class Scripted:
    """A provider that answers with what the test says."""

    name = "openai"
    model = "m"
    last_usage = None

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def ask(self, system, messages, **kw):
        self.calls.append(dict(kw))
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
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    monkeypatch.setenv(W.WORKTREES_ENV, str(tmp_path / "wt-root"))
    store = SessionStore()
    store.mark_repo(str(repo))
    store.set_model_price("openai", "m", in_cents_per_mtok=0, out_cents_per_mtok=10_000)
    provs: dict[int, Scripted] = {}

    def session(name="s", *, prov=None):
        sid = store.create_session(name=name, role=name, provider="openai", model="m",
                                   repo_path=str(repo), base_ref="main", budget_cost_cents=10_000,
                                   max_iterations=limits.DEFAULT_MAX_ITERATIONS)
        info = W.create(repo, "main", session_id=sid, role=name)
        store.set_session_worktree(sid, info.path, info.branch)
        provs[sid] = prov or Scripted([])
        return sid

    yield {"store": store, "repo": repo, "session": session, "provs": provs}


def _task_waiting(env, sid, title="a task"):
    """A task that a session worked on and that waits for a review."""
    store = env["store"]
    tid = store.enqueue_task(title=title, prompt="do it", assigned_session_id=sid)
    store.claim_task(sid)
    store.set_task_status(tid, sid, "needs_review")
    return tid


def _commit_on_branch(env, sid, tid, name="notes.txt", text="the work\n"):
    """The session commits its work on its branch, as a session does."""
    store = env["store"]
    session = store.get_session(sid)
    wt = Path(session["worktree_path"])
    (wt / name).write_text(text, encoding="utf-8")
    _git(wt, "add", "-A")
    _git(wt, "commit", "-q", "-m", f"cl: task #{tid} {name}")
    return session["branch"]


def _integrate(env, sid, branch):
    """What the person does after the work of a session: the branch goes into
    the base branch, the worktree goes away and the branch is deleted."""
    repo = env["repo"]
    wt = env["store"].get_session(sid)["worktree_path"]
    _git(repo, "merge", "-q", "--ff-only", branch)
    _git(repo, "worktree", "remove", "--force", wt)
    _git(repo, "branch", "-D", branch)


# ── the reconciliation ─────────────────────────────────────────────────────

def test_the_work_that_is_already_in_the_base_is_closed(env):
    """The person merged the branch and deleted it: the task is not waiting
    any more, it is done — and the note says that a hand integrated it."""
    store = env["store"]
    sid = env["session"]()
    tid = _task_waiting(env, sid)
    branch = _commit_on_branch(env, sid, tid)
    # The person integrates the branch into their own repository and deletes
    # the branch: the work is in the base and there is nothing to review.
    _integrate(env, sid, branch)

    report = reconcile.reconcile(store)

    assert tid in report["applied"], report
    task = store.get_task(tid)
    assert task["status"] == "done", task
    assert reconcile.APPLIED_MARKER in task["result_summary"], task["result_summary"]


def test_the_work_that_is_still_ahead_keeps_waiting(env):
    """The branch has commits the base does not have: that is a decision for
    a person, and the queue says so instead of guessing."""
    store = env["store"]
    sid = env["session"]()
    tid = _task_waiting(env, sid)
    _commit_on_branch(env, sid, tid)

    report = reconcile.reconcile(store)

    assert tid in report["reviewable"], report
    assert tid not in report["applied"], report
    assert store.get_task(tid)["status"] == "needs_review"


def test_the_work_that_is_gone_is_blocked_and_learned(env):
    """The branch is gone and the base does not have the work: there is
    nothing to review and nothing that will be. The failure is learned."""
    store, repo = env["store"], env["repo"]
    sid = env["session"]()
    tid = _task_waiting(env, sid)
    branch = _commit_on_branch(env, sid, tid)
    _git(repo, "worktree", "remove", "--force", env["store"].get_session(sid)["worktree_path"])
    _git(repo, "branch", "-D", branch)

    report = reconcile.reconcile(store)

    assert tid in report["lost"], report
    task = store.get_task(tid)
    assert task["status"] == "blocked", task
    assert reconcile.LOST_MARKER in task["result_summary"], task["result_summary"]


def test_a_dry_run_answers_the_question_and_writes_nothing(env):
    store = env["store"]
    sid = env["session"]()
    tid = _task_waiting(env, sid)
    branch = _commit_on_branch(env, sid, tid)
    _integrate(env, sid, branch)

    report = reconcile.reconcile(store, dry_run=True)

    assert tid in report["applied"], report
    assert report["dry_run"] is True
    assert store.get_task(tid)["status"] == "needs_review"


def test_a_branch_that_is_level_with_the_base_is_closed(env):
    """The branch is still there but the base already has everything it has:
    the work is integrated, whatever the session committed."""
    store = env["store"]
    sid = env["session"]()
    tid = _task_waiting(env, sid)
    branch = _commit_on_branch(env, sid, tid)
    _git(env["repo"], "merge", "-q", "--ff-only", branch)

    report = reconcile.reconcile(store)

    assert tid in report["applied"], report
    assert store.get_task(tid)["status"] == "done"


def test_a_task_without_a_repository_is_left_alone(env):
    """A task that never had a repository (a browser task) is not a task of
    the git loop: the reconciliation does not guess about it."""
    import sqlite3

    store = env["store"]
    sid = env["session"]()
    tid = _task_waiting(env, sid)
    # The session of a task that has no repository at all (a browser task).
    with sqlite3.connect(os.environ["CONDUCTLOOP_DB_PATH"]) as conn:
        conn.execute("UPDATE agent_sessions SET repo_path=NULL, base_ref=NULL, branch=NULL, "
                     "browser_mode='read' WHERE id=?", (sid,))
        conn.commit()

    report = reconcile.reconcile(store)

    assert tid in report["unknown"], report
    assert store.get_task(tid)["status"] == "needs_review"


def test_the_reconciliation_never_raises(env):
    """A repository that cannot be read is an answer, not a failure."""
    store = env["store"]
    sid = env["session"]()
    tid = _task_waiting(env, sid)
    session = store.get_session(sid)
    # The repository of the session is not there any more.
    store.set_session_worktree(sid, session["worktree_path"], session["branch"])
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(reconcile.worktrees, "branch_state",
                   lambda *a, **k: (_ for _ in ()).throw(OSError("the disk is gone")))
        report = reconcile.reconcile(store)
    assert report["ok"] is True
    assert store.get_task(tid)["status"] == "needs_review"


# ── the work on the task ───────────────────────────────────────────────────

def test_a_session_that_finishes_its_work_leaves_the_commit_on_the_task(env):
    """The card of the review has to say which commit it is: on the live
    database of 31 December 2026 none of the 114 tasks that waited carried
    the commits of its branch."""
    store = env["store"]
    sid = env["session"](prov=Scripted([
        json.dumps({"tool": "write_file",
                    "args": {"path": "notes.txt", "content": "the work\n"}}),
        json.dumps({"final": "done"}),
    ]))
    tid = store.enqueue_task(title="t", prompt="do it", assigned_session_id=sid)
    claimed = store.claim_task(sid)
    # The session may only write where it reserved the path.
    store.claim_paths(sid, ["notes.txt"], task_id=tid)
    runner = SessionRunner(store, sid, provider_factory=lambda s: env["provs"][sid])
    runner.run_task(claimed)

    task = store.get_task(tid)
    commits = json.loads(task["commits"] or "[]")
    assert commits, task
    assert commits[0]["sha"], commits
    assert commits[0]["branch"].startswith("cl/"), commits


# ── the night ──────────────────────────────────────────────────────────────

def test_the_night_counts_the_reconciled_tasks_apart(env):
    """A night of bookkeeping is not a night of work: the trend of the loop
    reads the numbers of the night, and it must not read 109 tasks that
    landed weeks ago as 109 tasks that closed last night."""
    store = env["store"]
    sid = env["session"]()
    tid = _task_waiting(env, sid)
    branch = _commit_on_branch(env, sid, tid)
    _integrate(env, sid, branch)
    reconcile.reconcile(store)

    report = night.build_report(dt.date.today(), store=store)

    assert report["tasks"]["already_applied"] == 1, report["tasks"]
    assert report["tasks"]["closed"] == 0, report["tasks"]
    text = night.render_markdown(report)
    assert "already applied" in text, text


# ── the route ──────────────────────────────────────────────────────────────

def test_the_route_reconciles_the_queue_and_answers(api):  # noqa: F811
    from test_sessions_api import _setup

    call = api["call"]
    _setup(api)
    st, r = call("POST", "/api/sessions/reconcile", {})
    assert st == 200, r
    assert r["ok"] is True
    assert r["checked"] >= 0
    assert r["dry_run"] is False
    assert "summary" in r


def test_the_route_refuses_a_dry_run_that_is_not_a_boolean(api):  # noqa: F811
    from test_sessions_api import _setup

    call = api["call"]
    _setup(api)
    st, r = call("POST", "/api/sessions/reconcile", {"dry_run": "yes"})
    assert st == 400, r
    assert r["error"] == "validation_error", r


def test_the_route_can_answer_without_writing(api):  # noqa: F811
    from test_sessions_api import _setup

    call = api["call"]
    _setup(api)
    st, r = call("POST", "/api/sessions/reconcile", {"dry_run": True})
    assert st == 200, r
    assert r["dry_run"] is True

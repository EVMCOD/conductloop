"""Apply locally: the session's branch, integrated into the local repository.

Two things are checked here:

* the one click of the person (``POST /api/sessions/<sid>/apply-local``)
  merges the branch of the session into the base branch of their own
  repository, and only when it is safe to do so (the repository is on the
  base branch, its working tree is clean and the session committed its
  work);
* a session that is closed leaves nothing behind: the copy of the
  repository and the ``cl/<role>/<id>`` branch are removed when there is
  nothing to review. The prune of the worktree used to fail with an
  ImportError (a relative import beyond the top level package), swallowed
  by the ``except`` around it, so every closed session left a full clone
  of the repository on disk, for ever.
"""
from __future__ import annotations

from pathlib import Path

from test_sessions_api import _setup, api, g  # noqa: F401


def _session(f, sid):
    st, r = f["call"]("GET", f"/api/sessions/{sid}")
    assert st == 200, r
    return r["session"]


def _commit_in(wt: Path, name: str, text: str) -> None:
    (wt / name).write_text(text, encoding="utf-8")
    g(wt, "add", "-A")
    g(wt, "commit", "-q", "-m", "cl: work")


def test_a_closed_session_leaves_no_copy_of_the_repository_behind(api):  # noqa: F811
    call = api["call"]
    sid = _setup(api)
    session = _session(api, sid)
    wt = Path(session["worktree_path"])
    branch = session["branch"]
    assert wt.exists() and branch.startswith("cl/")

    st, r = call("POST", f"/api/sessions/{sid}/close")
    assert st == 200, r
    assert r["worktree_prune"] == "removed: clean and no commits"
    assert r["worktree_kept"] is None
    assert not wt.exists(), "the copy of the repository is still on disk"
    assert branch not in g(api["repo"], "branch", "--list"), "the branch is still there"
    listed = g(api["repo"], "worktree", "list")
    assert str(wt.resolve()) not in listed, "the worktree is still registered"


def test_a_closed_session_with_commits_keeps_its_worktree(api):  # noqa: F811
    """Work is never deleted: a branch with commits to review is kept."""
    call = api["call"]
    sid = _setup(api)
    session = _session(api, sid)
    wt = Path(session["worktree_path"])
    branch = session["branch"]
    _commit_in(wt, "notes.txt", "the work\n")

    st, r = call("POST", f"/api/sessions/{sid}/close")
    assert st == 200, r
    assert "to review" in r["worktree_prune"]
    assert r["worktree_kept"] == str(wt)
    assert wt.exists() and branch in g(api["repo"], "branch", "--list")


def test_apply_local_merges_the_branch_into_the_base_branch(api):  # noqa: F811
    call, repo = api["call"], api["repo"]
    sid = _setup(api)
    session = _session(api, sid)
    _commit_in(Path(session["worktree_path"]), "notes.txt", "the work\n")
    before = g(repo, "rev-parse", "HEAD").strip()

    st, r = call("POST", f"/api/sessions/{sid}/apply-local")
    assert st == 200, r
    assert r["branch"] == "main" and r["commit"]
    assert r["commit"] != before
    assert g(repo, "rev-parse", "HEAD").strip() == r["commit"]
    assert g(repo, "rev-parse", "--abbrev-ref", "HEAD").strip() == "main"
    assert "the work" in (repo / "notes.txt").read_text(encoding="utf-8")
    # The session is closed: its work is integrated, so it frees its slot.
    assert _session(api, sid)["status"] == "closed"


def test_apply_local_refuses_when_the_session_left_changes_uncommitted(api):  # noqa: F811
    call = api["call"]
    sid = _setup(api)
    session = _session(api, sid)
    (Path(session["worktree_path"]) / "half.txt").write_text("half\n", encoding="utf-8")

    st, r = call("POST", f"/api/sessions/{sid}/apply-local")
    assert st == 409 and r["error"] == "uncommitted"
    assert "half.txt" in r["files"]
    assert g(api["repo"], "rev-parse", "--abbrev-ref", "HEAD").strip() == "main"


def test_apply_local_refuses_when_the_repository_has_changes(api):  # noqa: F811
    call, repo = api["call"], api["repo"]
    sid = _setup(api)
    session = _session(api, sid)
    _commit_in(Path(session["worktree_path"]), "notes.txt", "the work\n")
    (repo / "mine.txt").write_text("mine\n", encoding="utf-8")
    try:
        st, r = call("POST", f"/api/sessions/{sid}/apply-local")
        assert st == 409 and r["error"] == "repo_dirty"
        assert "mine.txt" in r["files"]
    finally:
        (repo / "mine.txt").unlink()


def test_apply_local_refuses_when_the_repository_is_not_on_the_base_branch(api):  # noqa: F811
    call, repo = api["call"], api["repo"]
    sid = _setup(api)
    session = _session(api, sid)
    _commit_in(Path(session["worktree_path"]), "notes.txt", "the work\n")
    g(repo, "checkout", "-q", "-b", "other")
    try:
        st, r = call("POST", f"/api/sessions/{sid}/apply-local")
        assert st == 409 and r["error"] == "not_on_base"
    finally:
        g(repo, "checkout", "-q", "main")


def test_apply_local_of_a_session_with_nothing_to_apply_is_a_no_op(api):  # noqa: F811
    call = api["call"]
    sid = _setup(api)
    st, r = call("POST", f"/api/sessions/{sid}/apply-local")
    # The branch exists but has nothing to apply: the merge is a no-op and
    # the repository does not move.
    assert st == 200, r
    assert r["branch"] == "main"


def test_apply_local_writes_the_verdict_into_the_learning_system(api):  # noqa: F811
    """The work was integrated: the rules that went into it helped (task #155).

    The verdict of the owner is what the loop is measured from, so it is
    written even when the session that ran the task never reported how it
    ended (it crashed, it was resumed elsewhere, its branch was merged by
    hand). Without this, the loop only ever learns from the sessions that
    happened to say something.
    """
    from ops_dashboard import db
    from ops_dashboard.learning import lessons
    from ops_dashboard.sessions import SessionStore

    call = api["call"]
    sid = _setup(api)
    session = _session(api, sid)
    lesson = lessons.create_manual("Rebase before writing.")
    st, r = call("POST", "/api/sessions/tasks",
                 {"session_id": sid, "title": "do it", "prompt": "do it"})
    assert st == 201, r
    tid = r["task"]["id"]
    store = SessionStore()
    assert store.claim_task(sid) is not None
    assert store.set_task_status(tid, sid, "needs_review")
    # The task started with one rule in its first prompt.
    store.record_event(sid, "learning.lessons_injected",
                       {"lessons": [lesson["id"]], "observations": [], "count": 1},
                       task_id=tid)
    _commit_in(Path(session["worktree_path"]), "notes.txt", "the work\n")

    st, r = call("POST", f"/api/sessions/{sid}/apply-local")
    assert st == 200, r
    with db.db() as conn:
        rows = conn.execute("SELECT kind, ref_id, outcome FROM learning_outcomes").fetchall()
    assert [(row["kind"], row["outcome"]) for row in rows] == [("lesson", "helpful")]
    assert rows[0]["ref_id"] == lesson["id"]

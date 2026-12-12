"""The edges of the git worktrees of a session.

A session works in a git worktree of its own: outside the person's
repository, on a ``cl/<role>/<id>`` branch. Creating one, cleaning it up and
cleaning it up twice must never crash the app and never leave a directory
behind. The repositories here are throwaway ones in a temporary directory and
not one network call is made.

    pytest tests/test_worktree_resilience.py -v
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from fake_home import fake_home

from ops_dashboard.sessions import worktrees as W


def g(cwd, *args):
    """A local git command in the repository of the test."""
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, env=os.environ).stdout


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    """A throwaway repository with one commit, and the root of the worktrees."""
    # The git of the test writes into the temporary directory only: no global
    # configuration of the machine is read and no identity of it is used.
    fake_home(monkeypatch, tmp_path)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "t")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@t")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "t")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@t")
    r = tmp_path / "Repo"
    r.mkdir()
    g(r, "init", "-q", "-b", "main")
    (r / "app.py").write_text("x = 1\n")
    g(r, "add", ".")
    g(r, "commit", "-q", "-m", "init")
    root = tmp_path / "worktrees"
    monkeypatch.setenv(W.WORKTREES_ENV, str(root))
    return r, root


def dirs_under(root: Path) -> list[Path]:
    """Every directory below the root of the worktrees (the root may not exist)."""
    if not root.exists():
        return []
    return sorted(p for p in root.rglob("*") if p.is_dir())


def test_a_folder_that_is_not_a_repository_is_a_clean_error(repo, tmp_path):
    """A folder that is not a git repository: an error, never a crash."""
    r, root = repo
    plain = tmp_path / "not-a-repository"
    plain.mkdir()
    with pytest.raises(W.WorktreeError):
        W.create(plain, "main", session_id=1, role="dev")
    with pytest.raises(W.WorktreeError):
        W.inspect(plain, plain, "main")
    with pytest.raises(W.WorktreeError):
        W.prune(plain, plain, "main")
    assert dirs_under(root) == []


def test_a_repository_that_is_not_there_is_a_clean_error(repo, tmp_path):
    """A path that does not exist: an error, never a crash."""
    r, root = repo
    missing = tmp_path / "gone"
    with pytest.raises(W.WorktreeError, match="repo not found"):
        W.create(missing, "main", session_id=2, role="dev")
    with pytest.raises(W.WorktreeError, match="repo not found"):
        W.prune(missing, missing, "main")
    assert dirs_under(root) == []


def test_a_branch_that_already_exists_is_refused_and_leaves_nothing(repo):
    """The second session with the same id does not get a second worktree."""
    r, root = repo
    info = W.create(r, "main", session_id=3, role="dev")
    with pytest.raises(W.WorktreeError, match="already exists"):
        W.create(r, "main", session_id=3, role="dev")
    # The refused create touched nothing: the worktree of the first one is
    # still the only worktree there is.
    assert dirs_under(root) == [Path(info.path).parent, Path(info.path)]
    listed = W.list_session_worktrees(r)
    assert len(listed) == 1 and listed[0]["branch"] == info.branch


def test_create_and_prune_leave_no_directory_behind(repo):
    """The whole cycle: the worktree appears and disappears, and nothing of it
    stays on the disk."""
    r, root = repo
    info = W.create(r, "main", session_id=4, role="dev")
    assert Path(info.path).is_dir()
    assert W.prune(r, info.path, "main").removed
    assert not Path(info.path).exists()
    assert dirs_under(root) == []
    assert g(r, "branch", "--list", "cl/*") == ""
    assert W.list_session_worktrees(r) == []


def test_pruning_twice_is_clean(repo):
    """Cleaning up what is already cleaned up is not an error."""
    r, root = repo
    info = W.create(r, "main", session_id=5, role="dev")
    assert W.prune(r, info.path, "main").removed
    again = W.prune(r, info.path, "main")
    assert again.removed and "already gone" in again.reason
    assert dirs_under(root) == []


def test_a_worktree_deleted_behind_our_back_is_pruned_not_crashed(repo):
    """The directory of the worktree is gone: the cleanup still works.

    The git of the module used to run in a directory that was not there any
    more and let the ``FileNotFoundError`` of the subprocess out: the app
    crashed and the branch stayed behind forever.
    """
    r, root = repo
    info = W.create(r, "main", session_id=6, role="dev")
    shutil.rmtree(info.path)
    assert W.prune(r, info.path, "main").removed
    assert g(r, "branch", "--list", "cl/*") == ""
    assert W.list_session_worktrees(r) == []
    assert dirs_under(root) == []


def test_a_deleted_worktree_with_commits_to_review_keeps_the_branch(repo):
    """The work is gone from the disk, but the branch still holds it: the
    branch is kept, and the reason says why."""
    r, root = repo
    info = W.create(r, "main", session_id=7, role="dev")
    wt = Path(info.path)
    (wt / "app.py").write_text("x = 2\n")
    g(wt, "add", "-A")
    g(wt, "commit", "-q", "-m", "work")
    shutil.rmtree(wt)
    res = W.prune(r, info.path, "main")
    assert not res.removed and "commit" in res.reason
    assert "cl/dev/7" in g(r, "branch", "--list", "cl/*")


def test_inspecting_a_deleted_worktree_is_a_clean_error(repo):
    """A worktree whose directory is gone cannot be inspected or written to:
    an error, not a crash."""
    r, _ = repo
    info = W.create(r, "main", session_id=8, role="dev")
    shutil.rmtree(info.path)
    with pytest.raises(W.WorktreeError):
        W.inspect(r, info.path, "main")
    with pytest.raises(W.WorktreeError):
        W.commit_paths(info.path, ["app.py"], "cl: task #8")
    with pytest.raises(W.WorktreeError):
        W.list_files(info.path)


def test_something_in_the_way_of_the_worktree_is_a_clean_error(repo):
    """A file sits where the directory of the worktree must go."""
    r, root = repo
    slug = W.worktree_path(r, 9, root).parent
    slug.parent.mkdir(parents=True, exist_ok=True)
    slug.write_text("not a directory\n")
    with pytest.raises(W.WorktreeError):
        W.create(r, "main", session_id=9, role="dev")
    assert dirs_under(root) == []

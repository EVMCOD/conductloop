"""The work of the loop that waits for a decision (task #181).

The API ``GET /api/sessions/waiting`` says what the loop has left for the
person to decide about: the task and the number it moves, the branch and the
base, the commits, the files, the cost and the link to the pull request.

The pull request is read with the ``gh`` of the person (their own binary and
their own credentials): when it cannot be read, the card still shows the work
and the link that opens the pull request, and it says plainly that it could
not be read. It never fails and it never invents a number.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from test_sessions_api import _setup, api, g  # noqa: F401

from ops_dashboard import routes_sessions
from ops_dashboard.sessions import pending


def _session(f, sid):
    st, r = f["call"]("GET", f"/api/sessions/{sid}")
    assert st == 200, r
    return r["session"]


def _commit_in(wt: Path, name: str, text: str) -> None:
    (wt / name).write_text(text, encoding="utf-8")
    g(wt, "add", "-A")
    g(wt, "commit", "-q", "-m", "cl: work")


def _task(f, sid, metric=None):
    """A task of the session, with the number it moves (or without one)."""
    st = routes_sessions._store()
    tid = st.enqueue_task(title="the work of the loop", prompt="do the work",
                          assigned_session_id=sid, metric=metric)
    assert st.claim_task(sid, tid) is not None
    return tid


def _with_github_remote(f) -> None:
    """The repository of the test has a remote on GitHub: a pull request can
    be opened on it."""
    g(f["repo"], "remote", "add", "origin", "https://github.com/acme/mosaic.git")


def _items(f):
    st, r = f["call"]("GET", "/api/sessions/waiting")
    assert st == 200, r
    assert r["ok"] is True
    return r["items"]


# ── the work that waits ────────────────────────────────────────────────────

def test_the_work_that_waits_is_listed_with_its_number_and_its_cost(api):  # noqa: F811
    call = api["call"]
    sid = _setup(api)
    session = _session(api, sid)
    tid = _task(api, sid, metric="52/52 evals")
    # What the task cost: the events of the task carry the tokens and the cost.
    routes_sessions._store().record_event(sid, "run.cycle", {"cycle": 1}, task_id=tid,
                                          tokens_in=1000, tokens_out=1000)
    _commit_in(Path(session["worktree_path"]), "notes.txt", "the work\n")

    items = _items(api)
    assert len(items) == 1, items
    it = items[0]
    assert it["session_id"] == sid
    assert it["task_id"] == tid
    assert it["task_title"] == "the work of the loop"
    assert it["metric"] == "52/52 evals"          # the number it moves comes first
    assert it["branch"] == session["branch"] and it["base_ref"] == "main"
    assert it["commits"] == 1
    assert it["files"] == 1 and it["file_paths"] == ["notes.txt"]
    assert it["cost_cents"] > 0                    # what the work cost
    assert it["updated_at"] > 0
    assert call("GET", "/api/sessions/waiting")[0] == 200


def test_a_branch_with_nothing_ahead_of_the_base_is_not_in_the_answer(api):  # noqa: F811
    sid = _setup(api)
    session = _session(api, sid)
    _task(api, sid, metric="52/52 evals")
    # No commit: the branch is level with the base, there is nothing to decide.
    assert _items(api) == []
    # A commit that is not there yet does not make it wait either.
    _commit_in(Path(session["worktree_path"]), "notes.txt", "the work\n")
    assert len(_items(api)) == 1


def test_a_task_with_no_number_still_waits_and_says_no_number(api):  # noqa: F811
    sid = _setup(api)
    session = _session(api, sid)
    _task(api, sid)                              # a task that names no number
    _commit_in(Path(session["worktree_path"]), "notes.txt", "the work\n")

    items = _items(api)
    assert len(items) == 1, items
    assert items[0]["metric"] is None            # nothing is invented
    assert items[0]["task_title"] == "the work of the loop"


def test_the_work_is_not_listed_after_it_has_been_integrated(api):  # noqa: F811
    sid = _setup(api)
    session = _session(api, sid)
    _task(api, sid, metric="52/52 evals")
    _commit_in(Path(session["worktree_path"]), "notes.txt", "the work\n")
    assert len(_items(api)) == 1
    # The branch was integrated: the work waits for nobody any more.
    routes_sessions._store().record_event(sid, "session.applied_local",
                                          {"commit": "abc1234", "branch": "main"})
    assert _items(api) == []


def test_the_newest_work_comes_first(api):  # noqa: F811
    first = _setup(api)
    s1 = _session(api, first)
    _task(api, first, metric="52/52 evals")
    _commit_in(Path(s1["worktree_path"]), "one.txt", "one\n")
    second = _setup(api)
    s2 = _session(api, second)
    _task(api, second, metric="48/48 evals")
    _commit_in(Path(s2["worktree_path"]), "two.txt", "two\n")

    items = _items(api)
    assert len(items) == 2, items
    assert items[0]["session_id"] == second and items[1]["session_id"] == first


# ── the pull request, read with the gh of the person ───────────────────────

def test_the_pull_request_is_read_with_gh(api, monkeypatch):  # noqa: F811
    sid = _setup(api)
    session = _session(api, sid)
    _task(api, sid, metric="52/52 evals")
    _commit_in(Path(session["worktree_path"]), "notes.txt", "the work\n")
    _with_github_remote(api)

    seen: list[tuple] = []

    def fake_gh(repo_path, branch):
        seen.append((repo_path, branch))
        return subprocess.CompletedProcess(
            args=["gh"], returncode=0,
            stdout=json.dumps([{"number": 42, "url": "https://github.com/acme/mosaic/pull/42",
                                "state": "OPEN", "title": "task #1: the work of the loop"}]),
            stderr="")

    monkeypatch.setattr(pending, "gh_run", fake_gh)
    items = _items(api)
    assert len(items) == 1, items
    it = items[0]
    assert seen and seen[0][1] == session["branch"]
    assert it["pull"]["status"] == "ok"
    assert it["pull"]["number"] == 42
    assert it["pull"]["url"] == "https://github.com/acme/mosaic/pull/42"
    assert it["pull_url"] == "https://github.com/acme/mosaic/pull/42"


def test_the_work_is_still_shown_when_gh_is_missing(api, monkeypatch):  # noqa: F811
    sid = _setup(api)
    session = _session(api, sid)
    _task(api, sid, metric="52/52 evals")
    _commit_in(Path(session["worktree_path"]), "notes.txt", "the work\n")
    _with_github_remote(api)

    def no_gh(repo_path, branch):
        raise FileNotFoundError("gh")

    monkeypatch.setattr(pending, "gh_run", no_gh)
    items = _items(api)                            # the page does not fail
    assert len(items) == 1, items
    it = items[0]
    assert it["pull"]["status"] == "gh_missing"    # it says plainly that it could not be read
    assert it["pull"]["number"] is None            # and it invents no number
    # The link that opens the pull request is still there, with the title and
    # the body of the task already in it.
    assert it["compare_url"] and "compare/main..." in it["compare_url"]
    assert "52/52+evals" in it["compare_url"] or "52%2F52+evals" in it["compare_url"]
    assert it["pull_url"] == it["compare_url"]
    assert it["metric"] == "52/52 evals"
    assert it["commits"] == 1


def test_a_gh_that_is_not_signed_in_says_so(api, monkeypatch):  # noqa: F811
    sid = _setup(api)
    session = _session(api, sid)
    _commit_in(Path(session["worktree_path"]), "notes.txt", "the work\n")

    def not_signed_in(repo_path, branch):
        return subprocess.CompletedProcess(
            args=["gh"], returncode=4, stdout="",
            stderr="gh: You are not logged into any GitHub hosts. Run gh auth login "
                   "to authenticate.")

    monkeypatch.setattr(pending, "gh_run", not_signed_in)
    items = _items(api)
    assert len(items) == 1, items
    assert items[0]["pull"]["status"] == "gh_not_signed_in"
    assert items[0]["pull"]["number"] is None


def test_a_gh_that_fails_does_not_take_the_page_down(api, monkeypatch):  # noqa: F811
    sid = _setup(api)
    session = _session(api, sid)
    _commit_in(Path(session["worktree_path"]), "notes.txt", "the work\n")

    def broken(repo_path, branch):
        raise subprocess.TimeoutExpired(cmd="gh", timeout=pending.GH_TIMEOUT)

    monkeypatch.setattr(pending, "gh_run", broken)
    items = _items(api)
    assert len(items) == 1, items
    assert items[0]["pull"]["status"] == "gh_timeout"


def test_gh_is_run_without_a_shell_and_with_a_timeout(monkeypatch, tmp_path):
    """``gh`` is an external binary: it runs without a shell, with a timeout,
    and in the repository of the session."""
    seen: list[dict] = []

    def fake_run(cmd, **kw):
        seen.append(dict(cmd=cmd, **kw))
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="[]", stderr="")

    monkeypatch.setattr(pending.subprocess, "run", fake_run)
    out = pending.gh_run(str(tmp_path), "cl/engineer/7")
    assert out.returncode == 0
    call = seen[0]
    assert call["cmd"][0] == "gh"
    assert "--head" in call["cmd"] and "cl/engineer/7" in call["cmd"]
    assert "--state" in call["cmd"] and "open" in call["cmd"]
    assert "--json" in call["cmd"]
    assert call["timeout"] == pending.GH_TIMEOUT
    assert "shell" not in call
    assert call["cwd"] == str(tmp_path)


def test_the_module_reads_the_pull_request_without_inventing_one():
    """No pull request at all is an answer of its own (and no number)."""
    empty = pending.read_pull_request("/tmp/repo", "cl/engineer/7",
                                      run=lambda repo, branch: subprocess.CompletedProcess(
                                          args=["gh"], returncode=0, stdout="[]", stderr=""))
    assert empty["status"] == "no_pull_request"
    assert empty["number"] is None and empty["url"] is None
    broken = pending.read_pull_request("/tmp/repo", "cl/engineer/7",
                                       run=lambda repo, branch: subprocess.CompletedProcess(
                                           args=["gh"], returncode=1, stdout="", stderr="boom"))
    assert broken["status"] == "gh_failed"
    assert broken["number"] is None

"""The number of the task travels to the deliverable (task #162).

The deliverable of a coding task is a branch: the pull request the owner
opens on GitHub, or the merge into the repository they already have. The
number of the task stopped at the database, so neither said what the task
was for.

Two things carry it now:

* the comparison URL the product hands to the owner carries the title and
  the body of the pull request, and GitHub pre-fills them;
* the branch carries a file with the number and the summary of the task, so
  a pull request opened by hand — or by another tool — shows it too, and
  the merge of the branch leaves it in the local repository.

A task that names no number writes nothing that pretends to be one.
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from test_sessions_api import GIT_ENV, J, Mock, _setup, _task, _until, api, g  # noqa: F401

from ops_dashboard import routes_sessions
from ops_dashboard.sessions import trace

WITH_NUMBER = "the evals score goes from 48/48 to 49/49"
WITHOUT_NUMBER = "the bug is in app.py"


def _session(f, sid):
    st, r = f["call"]("GET", f"/api/sessions/{sid}")
    assert st == 200, r
    return r["session"]


def _run(f, sid, *, title: str, prompt: str, metric: str | None = None):
    """A session that writes a file, with a task of its own."""
    f["provs"][sid] = Mock([
        J("claim", patterns=["feature.py"]),
        J("write_file", path="feature.py", content="x = 1\n"),
        J(final="wrote feature.py"),
    ])
    body = {"session_id": sid, "title": title, "prompt": prompt}
    if metric is not None:
        body["metric"] = metric
    st, r = f["call"]("POST", "/api/sessions/tasks", body)
    assert st == 201, r
    tid = r["task"]["id"]
    assert f["call"]("POST", f"/api/sessions/{sid}/start")[0] == 200
    _until(lambda: _task(f, tid)["status"] == "needs_review")
    return tid


def _bare_remote(f):
    """A bare repository to push to, and the origin that points at it."""
    remote = f["tmp"] / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True,
                   env=dict(GIT_ENV, PATH="/usr/bin:/bin"))
    subprocess.run(["git", "-C", str(f["repo"]), "remote", "add", "origin", str(remote)],
                   check=True)
    return remote


# ── the branch carries the number ──────────────────────────────────────────

def test_the_branch_carries_the_number_and_the_summary_of_the_task(api):  # noqa: F811
    sid = _setup(api)
    tid = _run(api, sid, title="raise the evals score", prompt="add the missing check",
               metric=WITH_NUMBER)
    session = _session(api, sid)
    path = trace.trace_path(tid)

    # The file is in the worktree of the session…
    text = (Path(session["worktree_path"]) / path).read_text(encoding="utf-8")
    assert WITH_NUMBER in text
    assert "raise the evals score" in text          # the summary of the task
    assert f"Task #{tid}" in text
    # …and it is in the branch, so a pull request opened by hand shows it.
    on_branch = g(api["repo"], "show", session["branch"] + ":" + path)
    assert WITH_NUMBER in on_branch
    # The base branch is not touched by the work of the session.
    assert not (api["repo"] / path).exists()


def test_a_task_without_a_number_writes_nothing_that_pretends_to_be_one(api):  # noqa: F811
    sid = _setup(api)
    tid = _run(api, sid, title="add the missing helper", prompt=WITHOUT_NUMBER)
    session = _session(api, sid)
    path = trace.trace_path(tid)

    # There is no file at all: nothing pretends to be a number.
    assert not (Path(session["worktree_path"]) / path).exists()
    assert not (Path(session["worktree_path"]) / trace.TRACE_DIR).exists()
    shown = subprocess.run(["git", "show", session["branch"] + ":" + path], cwd=api["repo"],
                           capture_output=True, text=True)
    assert shown.returncode != 0
    # The work of the session is still committed: only the trace is missing.
    assert g(api["repo"], "log", "--oneline", session["branch"]).strip()


def test_the_number_of_the_trace_is_the_number_of_the_task(api):  # noqa: F811
    """The trace does not invent a number: it is the one of the task."""
    task = {"id": 7, "title": "raise the evals score", "prompt": "add the missing check",
            "metric": WITH_NUMBER}
    assert trace.number_of(task) == WITH_NUMBER
    assert WITH_NUMBER in trace.render(task)
    # A task that names no number has no trace at all.
    naked = {"id": 8, "title": "add the missing helper", "prompt": WITHOUT_NUMBER}
    assert trace.number_of(naked) is None
    assert trace.render(naked) is None
    assert trace.write(api["tmp"], naked) is None
    assert not (api["tmp"] / trace.TRACE_DIR).exists()


# ── the comparison URL carries the title and the body ─────────────────────

def test_the_comparison_url_carries_the_title_and_the_body():
    url = routes_sessions.compare_url("git@github.com:acme/mosaic.git", "main", "cl/engineer/7",
                                      title="task #7: raise the evals score",
                                      body="**The number this task moves:** 49/49")
    assert url.startswith("https://github.com/acme/mosaic/compare/main...cl/engineer/7?expand=1&")
    query = parse_qs(urlparse(url).query)
    assert query["title"] == ["task #7: raise the evals score"]
    assert query["body"] == ["**The number this task moves:** 49/49"]
    # Without them the URL is the one it always was.
    assert routes_sessions.compare_url("git@github.com:acme/mosaic.git", "main", "cl/engineer/7") \
        == "https://github.com/acme/mosaic/compare/main...cl/engineer/7?expand=1"


def test_the_pull_request_the_owner_opens_carries_the_number(api, monkeypatch):  # noqa: F811
    """The publish route hands GitHub the title and the body of the pull
    request, and they carry the number of the task."""
    call = api["call"]
    _bare_remote(api)
    sid = _setup(api)
    _run(api, sid, title="raise the evals score", prompt="add the missing check",
         metric=WITH_NUMBER)

    seen: dict = {}
    real = routes_sessions.compare_url

    def _spy(remote_url, base, branch, **kw):
        seen.update(kw)
        return real(remote_url, base, branch)

    monkeypatch.setattr(routes_sessions, "compare_url", _spy)
    st, r = call("POST", f"/api/sessions/{sid}/publish")
    assert st == 200, r
    assert WITH_NUMBER in seen["title"]
    assert WITH_NUMBER in seen["body"]
    assert "raise the evals score" in seen["title"]


def test_a_pull_request_of_a_task_without_a_number_says_no_number(api, monkeypatch):  # noqa: F811
    call = api["call"]
    _bare_remote(api)
    sid = _setup(api)
    _run(api, sid, title="add the missing helper", prompt=WITHOUT_NUMBER)

    seen: dict = {}

    def _spy(remote_url, base, branch, **kw):
        seen.update(kw)
        return "https://github.com/acme/mosaic/compare/main...x?expand=1"

    monkeypatch.setattr(routes_sessions, "compare_url", _spy)
    st, r = call("POST", f"/api/sessions/{sid}/publish")
    assert st == 200, r
    # The title and the body are there, and they name no number that is not
    # there: the task names none.
    assert "add the missing helper" in seen["title"]
    assert "the number this task moves" not in seen["body"]


# ── apply locally leaves the trace in the repository ───────────────────────

def test_apply_local_leaves_the_trace_in_the_local_repository(api):  # noqa: F811
    from ops_dashboard.sessions import SessionStore

    call, repo = api["call"], api["repo"]
    sid = _setup(api)
    session = _session(api, sid)
    st, r = call("POST", "/api/sessions/tasks",
                 {"session_id": sid, "title": "raise the evals score",
                  "prompt": "add the missing check", "metric": WITH_NUMBER})
    assert st == 201, r
    tid = r["task"]["id"]
    store = SessionStore()
    assert store.claim_task(sid) is not None
    assert store.set_task_status(tid, sid, "needs_review")
    # The work of the session, committed by hand on its branch.
    wt = Path(session["worktree_path"])
    (wt / "notes.txt").write_text("the work\n", encoding="utf-8")
    g(wt, "add", "-A")
    g(wt, "commit", "-q", "-m", "cl: work")

    st, r = call("POST", f"/api/sessions/{sid}/apply-local")
    assert st == 200, r
    # The local repository keeps the trace of the task: the number and the
    # summary of the task are in it.
    path = repo / trace.trace_path(tid)
    assert path.exists(), "the trace of the task did not reach the repository"
    text = path.read_text(encoding="utf-8")
    assert WITH_NUMBER in text
    assert "raise the evals score" in text
    # The work is there too.
    assert "the work" in (repo / "notes.txt").read_text(encoding="utf-8")


def test_apply_local_of_a_task_without_a_number_writes_no_trace(api):  # noqa: F811
    from ops_dashboard.sessions import SessionStore

    call, repo = api["call"], api["repo"]
    sid = _setup(api)
    session = _session(api, sid)
    st, r = call("POST", "/api/sessions/tasks",
                 {"session_id": sid, "title": "add the missing helper",
                  "prompt": WITHOUT_NUMBER})
    assert st == 201, r
    tid = r["task"]["id"]
    store = SessionStore()
    assert store.claim_task(sid) is not None
    assert store.set_task_status(tid, sid, "needs_review")
    wt = Path(session["worktree_path"])
    (wt / "notes.txt").write_text("the work\n", encoding="utf-8")
    g(wt, "add", "-A")
    g(wt, "commit", "-q", "-m", "cl: work")

    st, r = call("POST", f"/api/sessions/{sid}/apply-local")
    assert st == 200, r
    assert not (repo / trace.trace_path(tid)).exists()
    assert not (repo / trace.TRACE_DIR).exists()

"""The commit of a session never carries a local path (task #16).

The automatic commit of a session is ``cl: task #<id> <title>``. The title
is written by a person or by the model, and it often names the file it is
about with its absolute path: ``/Users/<name>/…``, ``/home/<name>/…``,
``C:\\Users\\<name>\\…``. That path would travel to the git history of the
repository — and with it the name of the person and the shape of their
machine — for everybody who clones it. The title is cleaned and shortened
before it becomes a commit.
"""
from __future__ import annotations

import json
import os
import subprocess

import pytest

from ops_dashboard.sessions import SessionStore, commits, limits
from ops_dashboard.sessions import worktrees as W
from ops_dashboard.sessions.runner import SessionRunner

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_NOSYSTEM": "1"}

# The titles a task can carry, one per operating system.
MAC_TITLE = "Fix the crash in /Users/enriquevaleros/ops-dashboard-live/app.py"
LINUX_TITLE = "Fix the crash in /home/ana/projects/ops-dashboard/app.py"
WINDOWS_TITLE = "Fix the crash in C:\\Users\\Bob\\AppData\\ops-dashboard\\app.py"


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, env={**os.environ, **GIT_ENV, "HOME": str(cwd)}).stdout


# ── the message ────────────────────────────────────────────────────────────

def test_a_macos_path_never_reaches_the_commit():
    msg = commits.commit_message(12, MAC_TITLE)
    assert "/Users" not in msg
    assert "enriquevaleros" not in msg
    assert "ops-dashboard-live" not in msg
    assert msg.startswith("cl: task #12 ")


def test_a_linux_path_never_reaches_the_commit():
    msg = commits.commit_message(12, LINUX_TITLE)
    assert "/home" not in msg
    assert "ana" not in msg
    assert msg.startswith("cl: task #12 ")


def test_a_windows_path_never_reaches_the_commit():
    msg = commits.commit_message(12, WINDOWS_TITLE)
    assert "C:" not in msg
    assert "Bob" not in msg
    assert msg.startswith("cl: task #12 ")


def test_the_title_keeps_what_is_not_a_path():
    """Only the path goes: the rest of the title is still useful."""
    msg = commits.commit_message(12, MAC_TITLE)
    assert "Fix the crash in" in msg


def test_a_relative_path_and_a_url_are_not_touched():
    """``src/app.py`` and ``/api/learning`` are not local paths."""
    msg = commits.commit_message(3, "Fix src/app.py and the /api/learning endpoint")
    assert "src/app.py" in msg
    assert "/api/learning" in msg


def test_the_message_is_one_short_line():
    """The subject of a commit is one line of at most 72 characters."""
    msg = commits.commit_message(12, "Fix " + "the crash of the export button " * 10)
    assert len(msg) <= commits.MAX_SUBJECT
    assert "\n" not in msg


def test_a_long_title_is_cut_at_a_word():
    clean = commits.sanitize_title("alpha beta gamma delta epsilon zeta eta theta " * 3)
    assert len(clean) <= commits.MAX_TITLE
    assert clean.endswith("…")
    assert " " not in clean[-2:]      # cut between words, not inside one


def test_a_short_title_is_kept_as_it_is():
    assert commits.commit_message(7, "Add the export button") == "cl: task #7 Add the export button"


def test_a_title_with_newlines_becomes_one_line():
    msg = commits.commit_message(7, "First line\nsecond line")
    assert "\n" not in msg
    assert msg == "cl: task #7 First line second line"


def test_a_credential_never_reaches_the_commit():
    msg = commits.commit_message(3, "Fix the login with sk-ant-abcdefghijklmnopqrstuvwxyz012345")
    assert "sk-ant" not in msg


def test_an_empty_title_still_leaves_the_task_id():
    assert commits.commit_message(9, "") == "cl: task #9"
    assert commits.commit_message(9, None) == "cl: task #9"


# ── the commit of a real session ───────────────────────────────────────────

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


def _run(env, prov, title):
    store = env["store"]
    sid = env["session"]()
    store.enqueue_task(title=title, prompt="do it", assigned_session_id=sid)
    runner = SessionRunner(store, sid, provider_factory=lambda s: prov)
    return runner.run_task(store.claim_task(sid)), sid


def test_the_commit_of_a_session_has_no_path_in_its_message(env):
    """The end to end: what the runner writes is what git keeps."""
    prov = Scripted([
        json.dumps({"tool": "claim", "args": {"patterns": ["src/app.py"]}}),
        json.dumps({"tool": "write_file", "args": {"path": "src/app.py", "content": "x = 2\n"}}),
        json.dumps({"final": "done"}),
    ])
    out, sid = _run(env, prov, MAC_TITLE)
    assert out.task_status == "needs_review"
    worktree = env["store"].get_session(sid)["worktree_path"]
    subject = _git(worktree, "log", "-1", "--pretty=%s").strip()
    assert subject.startswith("cl: task #")
    assert "/Users" not in subject
    assert "enriquevaleros" not in subject

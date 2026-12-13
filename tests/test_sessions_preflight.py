"""The environment of a task, checked before its first turn (task #157).

On 11 Dec 2026, 18 of the 23 coding tasks that ended blocked were blocked by
the environment and not by the task: 12 by the usage limit of the provider, 5
by the 45 minutes a Claude Code run was given, 1 by the in-app browser that
this build does not have.

The first two are now known before the first provider call: the task waits
for a human, with the reason in the timeline, and no budget is spent. The
quota is a wait and not a failure (task #180): the task goes back to the
queue and the work it did is kept. The third one is not a dead task
either: the work of the task is kept and the task can be resumed.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from ops_dashboard import platform_caps
from ops_dashboard.sessions import SessionStore, limits, providers
from ops_dashboard.sessions import browser as sb
from ops_dashboard.sessions import worktrees as W
from ops_dashboard.sessions.agent_cli import AgentCliRunner
from ops_dashboard.sessions.browser_runner import BrowserRunner
from ops_dashboard.sessions.runner import SessionRunner

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_NOSYSTEM": "1"}


def _fake_cli(tmp_path, body: str):
    """A stand-in Claude Code that runs on this platform.

    macOS and Linux read the shebang of the file; Windows does not, so
    there the launcher is a .cmd that calls the interpreter. Without it
    the process dies at once on Windows and the test reads a crash where
    it meant to read a timeout.

    The launcher lives in a folder of its own: the runner keeps the
    configuration of the CLI in a "claude" directory next to the task,
    and a file with that name would be in the way.
    """
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    script = bindir / "claude_script.py"
    script.write_text(body.replace("#!PYTHON", ""), encoding="utf-8")
    if os.name == "nt":
        launcher = bindir / "claude.cmd"
        launcher.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        return launcher
    launcher = bindir / "claude"
    launcher.write_text("#!" + sys.executable + "\n" + body.replace("#!PYTHON", ""), encoding="utf-8")
    launcher.chmod(0o755)
    return launcher


def _git(cwd, *args):    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, env={**os.environ, **GIT_ENV, "HOME": str(cwd)}).stdout


class Scripted:
    """A provider that records what it was asked for."""

    name = "openai"
    model = "m"
    last_usage = None
    api_key = "sk-test"

    def __init__(self, reply=None, error=None):
        self.reply = reply if reply is not None else json.dumps({"final": "done"})
        self.error = error
        self.calls: list[dict] = []

    def ask(self, system, messages, **kw):
        self.calls.append(dict(kw))
        if self.error:
            raise self.error
        return self.reply


class FakeBridge:
    """The desktop bridge, without the desktop app."""

    available = True

    def call(self, op, session, **args):  # pragma: no cover - never called here
        return {"ok": True, "tab": {"open": False}}


@pytest.fixture(autouse=True)
def _clean():
    providers.reset_cooldowns()
    providers.reset_quotas()
    yield
    providers.reset_cooldowns()
    providers.reset_quotas()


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
    (repo / "app.py").write_text("VALUE = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    monkeypatch.setenv(W.WORKTREES_ENV, str(tmp_path / "wt-root"))
    store = SessionStore()
    store.mark_repo(str(repo))
    store.set_model_price("openai", "m", in_cents_per_mtok=0, out_cents_per_mtok=10_000)
    store.set_model_price("anthropic", "m", in_cents_per_mtok=0, out_cents_per_mtok=10_000)

    def session(name="s", *, provider="openai"):
        sid = store.create_session(name=name, role=name, provider=provider, model="m",
                                   repo_path=str(repo), base_ref="main",
                                   budget_cost_cents=10_000,
                                   max_iterations=limits.DEFAULT_MAX_ITERATIONS)
        info = W.create(repo, "main", session_id=sid, role=name)
        store.set_session_worktree(sid, info.path, info.branch)
        return sid

    yield {"store": store, "repo": repo, "session": session}


def _events(store, sid):
    return [e["kind"] for e in store.list_events(sid)]


# ── 1. the in-app browser ────────────────────────────────────────────────────

def test_the_bridge_decides_whether_the_browser_is_there(env, monkeypatch):
    """The bridge is the truth, not the platform.

    The bridge is what makes the in-app browser reachable, and the suite of
    the browser runs against a bridge of its own: it must run on any
    platform, and the CI runs it on Linux, where the in-app browser does
    not exist. Asking the platform refused every browser task of the suite,
    and the CI caught it (task #157).
    """
    store = env["store"]
    monkeypatch.setattr(platform_caps, "browser_supported", lambda: False)
    sid = sb.create_browser_session(store, name="b", role="browser", provider="openai",
                                    model="m", budget_cost_cents=10_000)
    prov = Scripted()
    store.enqueue_task(title="look", prompt="look at the page", assigned_session_id=sid)
    task = store.claim_task(sid)
    runner = BrowserRunner(store, sid, provider_factory=lambda s: prov, bridge=FakeBridge())
    out = runner.run_task(task)
    # The bridge is there: the task runs, and the model is asked.
    assert out.task_status == "needs_review"
    assert prov.calls
    assert "environment.browser_unavailable" not in _events(store, sid)


def test_a_browser_task_waits_for_a_human_when_the_desktop_app_is_not_there(env):
    """The platform has the browser, the build does not: same answer."""
    store = env["store"]
    sid = sb.create_browser_session(store, name="b", role="browser", provider="openai",
                                    model="m", budget_cost_cents=10_000)
    prov = Scripted()
    bridge = FakeBridge()
    bridge.available = False
    tid = store.enqueue_task(title="look", prompt="look at the page", assigned_session_id=sid)
    task = store.claim_task(sid)
    runner = BrowserRunner(store, sid, provider_factory=lambda s: prov, bridge=bridge)
    out = runner.run_task(task)
    assert out.task_status is None and "browser is not available" in out.reason
    assert prov.calls == []
    assert store.get_task(tid)["status"] == "running"
    assert "environment.browser_unavailable" in _events(store, sid)


# ── 2. the quota of the provider ────────────────────────────────────────────

def test_the_quota_of_the_provider_stops_the_session_before_the_first_call(env):
    """The provider said its quota is spent: the session does not start."""
    store = env["store"]
    sid = env["session"]()
    providers.mark_quota_exhausted(store.get_session(sid))
    prov = Scripted()
    tid = store.enqueue_task(title="t", prompt="do it", assigned_session_id=sid)
    runner = SessionRunner(store, sid, provider_factory=lambda s: prov)
    out = runner.run_task(store.claim_task(sid))
    assert out.task_status == "queued"                 # a wait, not a failure
    assert out.session_status == "waiting_human"
    assert "usage limit reached" in out.reason
    assert prov.calls == []                            # no provider call
    assert store.get_task(tid)["status"] == "queued"   # it waits in the queue
    assert "environment.quota_exhausted" in _events(store, sid)


def test_a_provider_that_answers_usage_limit_reached_makes_the_next_sessions_wait(env):
    """The 429 is the answer "do not start now", not a failure of the task."""
    store = env["store"]
    sid = env["session"]()
    error = RuntimeError("API Error: Request rejected (429) · Token Plan usage limit reached")
    prov = Scripted(error=error)
    tid = store.enqueue_task(title="t", prompt="do it", assigned_session_id=sid)
    runner = SessionRunner(store, sid, provider_factory=lambda s: prov)
    out = runner.run_task(store.claim_task(sid))
    assert out.task_status == "queued" and "usage limit reached" in out.reason
    assert store.get_task(tid)["status"] == "queued"
    assert "environment.quota_exhausted" in _events(store, sid)
    # The next session waits too, instead of starting a task that fails the
    # same way.
    other = env["session"]()
    prov2 = Scripted()
    store.enqueue_task(title="t2", prompt="do it", assigned_session_id=other)
    out2 = SessionRunner(store, other, provider_factory=lambda s: prov2).run_task(
        store.claim_task(other))
    assert out2.task_status == "queued" and prov2.calls == []
    assert "environment.quota_exhausted" in _events(store, other)


# ── 3. the time the task was given ──────────────────────────────────────────

SLOW_CLAUDE = '''#!PYTHON
import json, os, sys, time
args = sys.argv[1:]
settings = json.load(open(args[args.index("--settings") + 1]))
helper = settings.get("apiKeyHelper", "")
key_file = helper.split(" ", 1)[1] if helper.startswith("cat ") else ""
if key_file:
    open(key_file).read()
with open("notes.txt", "w") as f:
    f.write("half of the work\\n")
time.sleep(600)
'''


def test_a_task_that_runs_out_of_time_keeps_its_work_and_can_be_resumed(env, tmp_path,
                                                                         monkeypatch):
    """45 minutes are not a death: the work stays and the task is resumed."""
    from ops_dashboard.sessions import agent_cli

    store = env["store"]
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / "claude"
    exe = _fake_cli(tmp_path, SLOW_CLAUDE)
    monkeypatch.setenv("CONDUCTLOOP_CLAUDE_BIN", str(exe))
    monkeypatch.setattr(agent_cli, "RUN_TIMEOUT_S", 1)
    monkeypatch.setattr(agent_cli, "WATCHDOG_S", 0.1)

    sid = env["session"](provider="anthropic")
    tid = store.enqueue_task(title="t", prompt="do it", assigned_session_id=sid)
    runner = AgentCliRunner(store, sid, provider_factory=lambda s: Scripted())
    out = runner.run_task(store.claim_task(sid))
    assert out.task_status is None                     # not blocked
    assert out.session_status == "waiting_human"
    assert "ran for more than" in out.reason
    # The work of the task is still there, and the task is in flight: the
    # next run of this session picks it up.
    s = store.get_session(sid)
    assert os.path.exists(os.path.join(s["worktree_path"], "notes.txt"))
    assert store.in_flight_task(sid)["id"] == tid
    assert "environment.timeout" in _events(store, sid)


# ── the normal one: a task that can run is not changed ──────────────────────

def test_a_task_that_can_run_is_not_changed_by_the_checks(env):
    store = env["store"]
    sid = env["session"]()
    prov = Scripted()
    store.enqueue_task(title="t", prompt="do it", assigned_session_id=sid)
    runner = SessionRunner(store, sid, provider_factory=lambda s: prov)
    out = runner.run_task(store.claim_task(sid))
    assert out.task_status == "needs_review"
    assert len(prov.calls) == 1
    kinds = _events(store, sid)
    assert not [k for k in kinds if k.startswith("environment.")]


def test_a_code_session_never_waits_for_the_browser(env, monkeypatch):
    """A code session has no browser tools: it never waits for one."""
    monkeypatch.setattr(platform_caps, "browser_supported", lambda: False)
    store = env["store"]
    sid = env["session"]()
    prov = Scripted()
    store.enqueue_task(title="t", prompt="do it", assigned_session_id=sid)
    out = SessionRunner(store, sid, provider_factory=lambda s: prov).run_task(
        store.claim_task(sid))
    assert out.task_status == "needs_review"
    assert len(prov.calls) == 1

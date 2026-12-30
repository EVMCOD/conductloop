"""The safety policy of the agents, enforced at runtime (task #287).

Task #277 wrote the allowlist of the agents (seven capability flags and
three presets) and task #282 wrote the block rules of the owner (the
protected paths and the blocked commands). Both were written in
/settings, read by the API — and asked by nobody: the agents wrote
files, ran commands, browsed the web and sent emails without ever
passing by the policy.

This file is the proof that the policy is asked now, at the four places
where an agent acts:

* the tools of the Brain (``ops_dashboard/tools.py``): the artifacts, the
  daily note, the todos of the person;
* the tools of a session agent (``ops_dashboard/sessions/code_tools.py``):
  the reads, the writes and the commands of the worktree;
* the browse tool (``ops_dashboard/browse_tools.py``): reading the web and
  clicking in it;
* the connector tools (``ops_dashboard/connector_tools.py``): the email an
  agent asks to send.

And of the one place where the app starts agent work over HTTP: the run
of a TaskFlow (``POST /api/taskflows/run``), which answers a 403 with
the reason instead of queueing work the agents may not do.

What is checked here:

* the helper: ``check_tool_action`` refuses a closed capability, a
  protected path and a blocked command, and allows the rest;
* the refusals: every surface refuses with a reason that says what was
  refused and where the decision is made — never a 500, never a crash;
* the allows: under ``balanced_builder`` and ``autonomous_dev`` the same
  actions go on, so the default policy does not break the product.

    pytest tests/test_safety_runtime_enforcement.py -q
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys

import pytest

from ops_dashboard import (
    browse_tools,
    connector_registry,
    connector_store,
    connector_tools,
    db,
    routes_taskflows,
    safety_policy,
    tools,
)
from ops_dashboard.sessions import SessionStore, worktrees
from ops_dashboard.sessions import code_tools as CT
from ops_dashboard.sessions.code_tools import CodeTools, ToolDenied

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_NOSYSTEM": "1"}


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, env={**os.environ, **GIT_ENV, "HOME": str(cwd)}).stdout


class _Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture()
def machine(tmp_path, monkeypatch):
    """A machine of its own: its own database, its own policy."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "safety.db")
    db.init_db()
    return tmp_path


@pytest.fixture()
def session(machine, tmp_path, monkeypatch):
    """A session agent with a worktree of its own (the tools are the real
    ones: the same code the runner calls)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("x = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    monkeypatch.setenv(worktrees.WORKTREES_ENV, str(tmp_path / "wt-root"))
    store = SessionStore(clock=_Clock())
    store.mark_repo(str(repo))

    def make(name="a"):
        sid = store.create_session(name=name, role=name, provider="openai", model="m",
                                   repo_path=str(repo), base_ref="main",
                                   budget_cost_cents=100)
        info = worktrees.create(repo, "main", session_id=sid, role=name)
        store.set_session_worktree(sid, info.path, info.branch)
        tid = store.enqueue_task(title="t", prompt="p", assigned_session_id=sid)
        assert store.claim_task(sid, tid)
        return CodeTools(store, sid, tid, python=sys.executable, timeout_s=60,
                         sandbox_backend=CT.sandbox.detect_backend(),
                         allow_unsandboxed=CT.sandbox.detect_backend() is None)

    return {"make": make, "repo": repo, "store": store}


class _FakeHandler:
    """The handler of the routes, without a server behind it."""

    def __init__(self, body: bytes = b"", local: bool = True) -> None:
        self.path = "/api/taskflows/run"
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = io.BytesIO(body)
        self.local = local
        self.status = None
        self.sent = b""

    def _is_local(self) -> bool:
        return self.local

    def _send(self, status, body, content_type="application/json") -> None:
        self.status = status
        self.sent = body

    def json(self) -> dict:
        return json.loads(self.sent.decode("utf-8"))


# ── the helper: the one door ───────────────────────────────────────────────

def test_the_helper_allows_what_the_policy_allows(machine):
    allowed, reason = safety_policy.check_tool_action(capability="read_files")
    assert allowed is True
    assert reason == ""


def test_the_helper_asks_nothing_when_it_is_given_nothing(machine):
    assert safety_policy.check_tool_action() == (True, "")


def test_the_helper_refuses_a_closed_capability(machine):
    safety_policy.apply_preset("strict_readonly")
    allowed, reason = safety_policy.check_tool_action(capability="write_workspace")
    assert allowed is False
    assert "write_workspace" in reason
    assert "Safety" in reason


def test_the_helper_refuses_a_protected_path(machine):
    for path in (".env", "config/.env", "notes.db", "/home/ana/notes.db", "app.sqlite"):
        allowed, reason = safety_policy.check_tool_action(path=path)
        assert allowed is False, path
        assert "protected" in reason


def test_the_helper_refuses_a_blocked_command(machine):
    for command in ("rm -rf /", "sudo rm -rf /", "git push --force", "DROP TABLE users"):
        allowed, reason = safety_policy.check_tool_action(command=command)
        assert allowed is False, command
        assert "blocked" in reason


def test_the_helper_refuses_the_capability_before_the_path(machine):
    """A closed capability is refused even when the path is fine."""
    safety_policy.apply_preset("strict_readonly")
    allowed, reason = safety_policy.check_tool_action(capability="write_workspace",
                                                      path="src/app.py")
    assert allowed is False
    assert "write_workspace" in reason


def test_the_capability_is_checked_before_the_command(machine):
    safety_policy.apply_preset("strict_readonly")
    allowed, reason = safety_policy.check_tool_action(capability="run_shell",
                                                      command="pytest -q")
    assert allowed is False
    assert "run_shell" in reason


def test_the_mail_actions_are_the_ones_that_send_an_email():
    assert safety_policy.is_mail_action("gmail", "send_message") is True
    assert safety_policy.is_mail_action("microsoft365", "send_mail") is True
    assert safety_policy.is_mail_action("gmail", "list_messages") is False
    assert safety_policy.is_mail_action("github", "send_message") is False


# ── the tools of the Brain ─────────────────────────────────────────────────

def test_the_brain_writes_when_the_policy_allows_it(machine, tmp_path, monkeypatch):
    monkeypatch.setenv("OPS_AGENT_VAULT", str(tmp_path / "vault"))
    monkeypatch.setenv("OPS_DAILY_VAULT", str(tmp_path / "daily"))
    out = tools.call("create_todo", dict(text="write the report", confirm=True))
    assert out["ok"] is True, out


def test_the_brain_refuses_to_write_under_strict_readonly(machine, tmp_path, monkeypatch):
    monkeypatch.setenv("OPS_AGENT_VAULT", str(tmp_path / "vault"))
    monkeypatch.setenv("OPS_DAILY_VAULT", str(tmp_path / "daily"))
    safety_policy.apply_preset("strict_readonly")
    out = tools.call("create_todo", dict(text="write the report", confirm=True))
    assert out["ok"] is False
    assert "write_workspace" in out["error"]


def test_the_brain_refuses_to_write_a_protected_path(machine, tmp_path, monkeypatch):
    """The owner protects every markdown: the artifacts are markdown."""
    monkeypatch.setenv("OPS_AGENT_VAULT", str(tmp_path / "vault"))
    monkeypatch.setenv("OPS_DAILY_VAULT", str(tmp_path / "daily"))
    safety_policy.update_block_rules(protected_paths=["*.md"])
    out = tools.call("write_artifact", dict(project="p", title="The report",
                                            markdown="hello", confirm=True))
    assert out["ok"] is False
    assert "protected" in out["error"]


def test_the_brain_writes_the_artifact_when_the_path_is_not_protected(machine, tmp_path,
                                                                     monkeypatch):
    vault = tmp_path / "vault"
    monkeypatch.setenv("OPS_AGENT_VAULT", str(vault))
    monkeypatch.setenv("OPS_DAILY_VAULT", str(tmp_path / "daily"))
    safety_policy.update_block_rules(protected_paths=[".env", "*.db"])
    out = tools.call("write_artifact", dict(project="p", title="The report",
                                            markdown="hello", confirm=True))
    assert out["ok"] is True, out
    assert (vault / "p").exists()


# ── the tools of a session agent ───────────────────────────────────────────

def test_the_session_agent_writes_when_the_policy_allows_it(session):
    t = session["make"]()
    t.claim(["src/app.py"], ttl_seconds=60)
    out = t.write_file("src/app.py", "x = 2\n")
    assert out["bytes"] == 6


def test_the_session_agent_refuses_to_write_under_strict_readonly(session):
    safety_policy.apply_preset("strict_readonly")
    t = session["make"]()
    with pytest.raises(ToolDenied) as err:
        t.write_file("src/app.py", "x = 2\n")
    assert "write_workspace" in str(err.value)


def test_the_session_agent_refuses_to_run_under_strict_readonly(session):
    safety_policy.apply_preset("strict_readonly")
    t = session["make"]()
    with pytest.raises(ToolDenied) as err:
        t.run(["git", "log", "--oneline", "-n", "1"])
    assert "run_shell" in str(err.value)


def test_the_session_agent_refuses_a_protected_path(session):
    t = session["make"]()
    for path in (".env", "notes.db", "config/app.sqlite"):
        with pytest.raises(ToolDenied) as err:
            t.write_file(path, "secret")
        assert "protected" in str(err.value), path


def test_the_session_agent_refuses_a_blocked_command(session):
    t = session["make"]()
    for command in (["rm", "-rf", "/"], ["git", "push", "--force"]):
        with pytest.raises(ToolDenied) as err:
            t.run(command)
        assert "blocked" in str(err.value), command


def test_the_session_agent_runs_when_the_policy_allows_it(session):
    t = session["make"]()
    out = t.run(["git", "log", "--oneline", "-n", "1"])
    assert out["exit_code"] == 0, out


def test_the_session_agent_reads_when_the_policy_allows_it(session):
    t = session["make"]()
    out = t.read_file("src/app.py")
    assert "x = 1" in out["text"]


# ── the browser ────────────────────────────────────────────────────────────

def test_the_browse_tool_refuses_to_act_under_strict_readonly(machine, monkeypatch):
    safety_policy.apply_preset("strict_readonly")
    monkeypatch.setattr(browse_tools.platform_caps, "browser_supported", lambda: True)
    out = browse_tools.browse(dict(task="fill the form", mode="act"))
    assert out["ok"] is False
    assert out["error"] == safety_policy.REFUSAL_CODE
    assert "browser_write" in out["message"]


def test_the_browse_tool_reads_when_the_policy_allows_it(machine, monkeypatch):
    """The read of a page is not the policy: the tool goes on and fails
    later (here: the platform says there is no browser)."""
    monkeypatch.setattr(browse_tools.platform_caps, "browser_supported", lambda: False)
    monkeypatch.setattr(browse_tools.platform_caps, "browser_message", lambda: "no browser")
    out = browse_tools.browse(dict(task="look up the docs"))
    assert out.get("error") != safety_policy.REFUSAL_CODE


def test_the_browse_tool_acts_when_the_policy_allows_it(machine, monkeypatch):
    safety_policy.apply_preset("autonomous_dev")
    called = dict(hit=False)

    def _boom(*a, **k):
        called["hit"] = True
        return dict(ok=True, summary="done")

    monkeypatch.setattr(browse_tools.platform_caps, "browser_supported", lambda: True)
    monkeypatch.setattr(browse_tools, "_run_delegated", _boom)
    out = browse_tools.browse(dict(task="fill the form", mode="act"))
    assert out["ok"] is True, out
    assert called["hit"] is True


# ── the email of a connector ───────────────────────────────────────────────

def _mail_connector():
    spec = connector_registry.ConnectorSpec(
        id="gmail", name="Gmail", auth="token", allowed_hosts=("api.gmail.test",),
        actions={"send_message": connector_registry.ActionSpec(
            "send_message", "write", "Send an email",
            handler=lambda c, p: dict(ok=True),
            input_schema=dict(type="object", properties=dict(to=dict(type="string")),
                              required=["to"]))})
    return spec


@pytest.fixture()
def mail_connector(machine, monkeypatch):
    saved = dict(connector_registry._REGISTRY)
    for cid in list(connector_registry._REGISTRY):
        connector_registry.unregister(cid)
    connector_registry.register(_mail_connector())
    connector_store.upsert_account("gmail", status="connected", permission="write",
                                    granted_scopes=[], account_label="ana",
                                    client_id=None, last_error=None, connected_at=1)
    yield
    connector_registry._REGISTRY.clear()
    connector_registry._REGISTRY.update(saved)


def test_the_agents_may_not_send_an_email_when_the_policy_is_closed(mail_connector):
    out = connector_tools.call("connector_gmail_send_message", dict(to="ana@example.test"))
    assert out["ok"] is False
    assert out["error"] == safety_policy.REFUSAL_CODE
    assert "send_email" in out["message"]


def test_the_agents_may_send_an_email_when_the_policy_allows_it(mail_connector):
    safety_policy.apply_preset("autonomous_dev")
    out = connector_tools.call("connector_gmail_send_message", dict(to="ana@example.test"))
    assert out["ok"] is True, out
    assert out["status"] == "confirmation_required"


# ── the run of a TaskFlow, over HTTP ───────────────────────────────────────

def test_the_api_refuses_a_run_when_the_agents_may_not_write(machine):
    safety_policy.apply_preset("strict_readonly")
    handler = _FakeHandler(body=b'{"template_id": "lead_to_proposal"}')
    routes_taskflows.taskflows_run(handler)
    assert handler.status == 403
    body = handler.json()
    assert body["ok"] is False
    assert body["error"] == safety_policy.REFUSAL_CODE
    assert "write_workspace" in body["message"]


def test_the_api_runs_a_taskflow_when_the_policy_allows_it(machine):
    handler = _FakeHandler(body=b'{"template_id": "lead_to_proposal"}')
    routes_taskflows.taskflows_run(handler)
    assert handler.status == 200, handler.sent
    assert handler.json()["ok"] is True

"""What the chat shows while a task is being worked on.

Three things are checked here:

* the plan of a task (the todo list of Claude Code, the checklist the built-in
  runner writes) becomes the same list of steps, so the card can paint it;
* those steps are kept as events, so the card can follow them while they move;
* the card of the chat draws the checklist, the bar of progress, the estimate
  and one row per agent, and the words it uses exist in both languages.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from ops_dashboard.sessions import plans
from ops_dashboard.sessions.agent_cli import AgentCliRunner

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
CHAT_JS = (WEB / "chat.js").read_text(encoding="utf-8")
CHAT_CSS = (WEB / "chat.css").read_text(encoding="utf-8")
NODE = shutil.which("node")


# ── the plan of a task becomes a list of steps ──────────────────────────────

def test_a_plan_written_as_a_checklist_becomes_steps():
    text = ("I will change the reader and the test.\n"
            "- [x] read the reader\n"
            "- [~] change the reader\n"
            "- [ ] run the tests\n")
    steps = plans.parse_plan_steps(text)
    assert [s["title"] for s in steps] == ["read the reader", "change the reader",
                                           "run the tests"]
    assert [s["status"] for s in steps] == ["done", "in_progress", "pending"]


def test_a_plan_written_as_a_list_is_a_list_of_pending_steps():
    steps = plans.parse_plan_steps("1. read the file\n2. change it\n3. run the tests")
    assert len(steps) == 3
    assert all(s["status"] == "pending" for s in steps)
    # Prose is not a step.
    assert plans.parse_plan_steps("I will do it now, carefully.") == []
    assert plans.parse_plan_steps("") == []


def test_the_todo_list_of_the_agent_becomes_steps():
    todos = [
        dict(content="read the reader", status="completed"),
        dict(content="change the reader", status="in_progress"),
        dict(content="run the tests", status="pending"),
    ]
    steps = plans.normalize_todos(todos)
    assert [s["status"] for s in steps] == ["done", "in_progress", "pending"]
    assert steps[1]["title"] == "change the reader"
    # Anything broken is dropped: a checklist with a broken step is worse
    # than no checklist.
    assert plans.normalize_todos("nope") == []
    assert plans.normalize_todos([dict(status="pending")]) == []
    assert plans.normalize_todos([None, 3]) == []


def test_the_progress_and_the_estimate_of_a_plan():
    steps = [dict(title="a", status="done"),
             dict(title="b", status="in_progress"),
             dict(title="c", status="pending"),
             dict(title="d", status="pending")]
    info = plans.progress(steps)
    assert info["total"] == 4 and info["done"] == 1 and info["percent"] == 25
    assert info["active"] == "b"
    # One step in 60 s, three to go: about three minutes left.
    assert plans.estimate_eta(steps, 60) == 180
    # Nothing finished yet: no pace, so no estimate (a made-up one would lie).
    assert plans.estimate_eta([dict(title="a", status="pending")], 60) is None
    # Everything done: nothing left.
    done = [dict(title="a", status="done")]
    assert plans.estimate_eta(done, 60) == 0
    assert plans.estimate_eta([], 60) is None


# ── the steps are kept as events ────────────────────────────────────────────

@pytest.fixture()
def store(tmp_path, monkeypatch):
    path = tmp_path / "live.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(path))
    from ops_dashboard import db
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db()
    from ops_dashboard.sessions import SessionStore
    st = SessionStore()
    repo = st.mark_repo(str(tmp_path / "repo"))
    sid = st.create_session(name="s", role="engineer", provider="openai", model="m",
                            repo_path=repo, base_ref="main", budget_cost_cents=100)
    tid = st.enqueue_task(title="read the reader", prompt="read it",
                          assigned_session_id=sid)
    st.claim_task(sid, tid)
    return st, sid, tid


def test_the_todo_write_of_claude_code_is_kept_as_an_event(store):
    st, sid, tid = store
    runner = AgentCliRunner(st, sid)
    runner._tool_event("TodoWrite", dict(todos=[
        dict(content="read the reader", status="completed"),
        dict(content="change the reader", status="in_progress"),
    ]), "/tmp", tid)
    events = [e for e in st.list_events(sid) if e["kind"] == "task.plan"]
    assert len(events) == 1
    payload = events[0]["payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    assert payload["source"] == "todowrite"
    assert [s["status"] for s in payload["steps"]] == ["done", "in_progress"]
    assert payload["steps"][1]["title"] == "change the reader"


def test_a_subagent_is_kept_as_an_event(store):
    st, sid, tid = store
    runner = AgentCliRunner(st, sid)
    runner._tool_event("Task", dict(description="look at the tests"), "/tmp", tid)
    events = [e for e in st.list_events(sid) if e["kind"] == "agent.subtask"]
    assert len(events) == 1
    payload = events[0]["payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    assert payload["name"] == "look at the tests"


def test_the_plan_of_the_built_in_runner_is_kept_as_steps(store):
    st, sid, _tid = store
    st.record_event(sid, "agent.plan", dict(plan="- [x] one\n- [ ] two"))
    steps = plans.parse_plan_steps("- [x] one\n- [ ] two")
    assert [s["status"] for s in steps] == ["done", "pending"]
    events = [e for e in st.list_events(sid) if e["kind"] == "agent.plan"]
    assert len(events) == 1


# ── the card draws it ───────────────────────────────────────────────────────

@pytest.mark.parametrize("needle", [
    "code-progress",             # the bar of progress
    "code-progress-fill",
    "code-progress-count",
    "chat.code_progress_count",
    "chat.code_elapsed",
    "chat.code_eta",
    "code-todo-",                # the checklist: done / in progress / pending
    "etaSeconds",
    "normalizeSteps",
])
def test_the_card_of_the_code_session_draws_the_checklist(needle):
    assert needle in CHAT_JS


@pytest.mark.parametrize("needle", [
    "code-agent-row",            # one row per agent
    "code-agent-status",
    "chat.agent_working",
    "chat.agent_waiting",
    "chat.agent_last_step",
    "chat.agent_ago",
    "data-age-ts",
])
def test_the_card_draws_one_row_per_agent(needle):
    assert needle in CHAT_JS


def test_the_finished_steps_are_struck_through_and_the_active_one_is_marked():
    assert ".code-todo-done .code-todo-text" in CHAT_CSS
    done = CHAT_CSS.split(".code-todo-done .code-todo-text")[1].split("}")[0]
    assert "line-through" in done
    assert ".code-todo-in_progress" in CHAT_CSS
    assert ".code-todo-pending" in CHAT_CSS


def test_the_card_has_no_inline_code():
    """The chat page is served with a strict CSP: no inline styles, no
    handlers, nothing that runs a string as code."""
    import re
    assert not re.search(r"""\sstyle\s*=\s*\\?["']""", CHAT_JS)
    assert not re.search(r"""\bon[a-z]{3,}\s*=\s*(?:\\?["'])""", CHAT_JS, re.I)
    assert not re.search(r"\beval\s*\(|\bnew\s+Function\b", CHAT_JS)


# ── the words exist in both languages ───────────────────────────────────────

def test_the_new_words_are_written_in_both_languages():
    es = json.loads((WEB / "i18n" / "chat.es.json").read_text(encoding="utf-8"))["chat"]
    en = json.loads((WEB / "i18n" / "chat.en.json").read_text(encoding="utf-8"))["chat"]
    assert set(es) == set(en)
    for key in ("agent_working", "agent_waiting", "agent_last_step", "agent_ago",
                "code_progress_count", "code_elapsed", "code_eta", "code_agents",
                "code_subagent", "code_step_subagent"):
        assert es[key] and en[key], key


# ── the maths of the card, run under node ───────────────────────────────────

@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_card_maths_is_the_same_as_the_server():
    start = CHAT_JS.index("  function agoSeconds(ts)")
    end = CHAT_JS.index("  function scrollDown(force)")
    chunk = CHAT_JS[start:end]
    chunk = chunk.replace("function agentStatusText(status)", "function unusedStatus(status)")
    chunk = chunk.replace("function sessionStatus(st)", "function unusedSession(st)")
    out = subprocess.run(
        [NODE, "-e", chunk + "\nconst steps=[{title:'a',status:'done'},"
         "{title:'b',status:'in_progress'},{title:'c',status:'pending'}];"
         "process.stdout.write(JSON.stringify([etaSeconds(steps, 60), "
         "etaSeconds([{title:'a',status:'pending'}], 60), "
         "etaSeconds([{title:'a',status:'done'}], 60), "
         "normalizeSteps([{title:'x',status:'weird'},{title:'',status:'done'}]), "
         "fmtDur(95)]));"],
        capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    eta, no_pace, all_done, steps, dur = json.loads(out.stdout)
    assert eta == 120                      # one step in 60 s, two to go
    assert no_pace is None
    assert all_done == 0
    assert steps == [dict(title="x", status="pending")]
    assert dur == "1m 35s"


# ── the built-in runner keeps the plan it writes ────────────────────────────

GIT_ENV = dict(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_NOSYSTEM="1")


def _git(cwd, *args):
    env = dict(os.environ)
    env.update(GIT_ENV)
    env["HOME"] = str(cwd)
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, env=env).stdout


class Scripted:
    """A provider without native tool calling: the JSON protocol."""

    name = "openai"
    model = "m"
    last_usage = None

    def __init__(self, replies):
        self.replies = list(replies)

    def ask(self, system, messages, **kw):
        return self.replies.pop(0) if self.replies else "done"


@pytest.fixture()
def repo_env(tmp_path, monkeypatch):
    from ops_dashboard.sessions import SessionStore, limits
    from ops_dashboard.sessions import worktrees as W

    dbp = tmp_path / "run.db"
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
    sid = store.create_session(name="a", role="a", provider="openai", model="m",
                               repo_path=str(repo), base_ref="main",
                               budget_cost_cents=10_000,
                               max_iterations=limits.DEFAULT_MAX_ITERATIONS)
    info = W.create(repo, "main", session_id=sid, role="a")
    store.set_session_worktree(sid, info.path, info.branch)
    return store, sid


def test_the_built_in_runner_keeps_the_plan_it_writes_as_steps(repo_env):
    from ops_dashboard.sessions.runner import SessionRunner

    store, sid = repo_env
    prov = Scripted([
        "I will do it in three steps.\n"
        "- [x] read the file\n"
        "- [ ] change the file\n"
        "- [ ] run the tests\n",
        '{"final{": "changed the file"}',
    ])
    store.enqueue_task(title="t", prompt="do it", assigned_session_id=sid)
    runner = SessionRunner(store, sid, provider_factory=lambda s: prov)
    runner.run_task(store.claim_task(sid))
    events = [e for e in store.list_events(sid) if e["kind"] == "task.plan"]
    assert len(events) == 1
    payload = events[0]["payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    assert payload["source"] == "text"
    assert [s["status"] for s in payload["steps"]] == ["done", "pending", "pending"]
    assert payload["steps"][1]["title"] == "change the file"

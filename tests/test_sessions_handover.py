"""The work a session leaves when it cannot go on (task #180).

A third of the verdicts of the loop were rescues: 25 of the 75 tasks that
were measured ended with the session failed and a hand carrying it — the
owner, or the director, finishing in the worktree what the agent had
started. Three reasons ended a session before its work was done, and none
of them is a reason to lose the work:

* the **cap of iterations**: the session ran out of turns with the work half
  done in the worktree;
* the **quota of the provider**, spent: the session stopped with an error of
  the provider, not with its work finished;
* a **CLI that could not be resumed**: the task was started again from zero
  and the context of the run that failed was lost with it.

These tests are the cases of the task:

* the cap leaves the branch with its commits and a summary that says what
  the session did and what it did not;
* the quota that is spent is a wait: the task is queued, the reason is in
  the timeline and the work is kept;
* a task that is started again carries the context of the run that failed,
  and so does a CLI that could not be resumed;
* the task a hand took is not a rescue of the loop — and a task that was
  rescued after a failure still is one: the number stays honest.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys

import pytest

from ops_dashboard.sessions import SessionStore, limits, providers
from ops_dashboard.sessions import worktrees as W
from ops_dashboard.sessions.agent_cli import AgentCliRunner
from ops_dashboard.sessions.runner import SessionRunner

GIT_ENV = dict(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_NOSYSTEM="1")

# The error a provider answers when its quota is spent.
QUOTA_ERROR = RuntimeError("API Error: Request rejected (429) · Token Plan usage limit reached")


def _git(cwd, *args):
    env = dict(os.environ)
    env.update(GIT_ENV)
    env["HOME"] = str(cwd)
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, env=env).stdout
def _fake_cli(tmp_path, body: str):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    script = bindir / "claude_script.py"
    script.write_text(body.replace("#!PYTHON", ""), encoding="utf-8")
    if os.name == "nt":
        launcher = bindir / "claude.cmd"
        line = "@echo off\r\n"
        line += '"' + sys.executable + '" "' + str(script) + '" %*\r\n'
        launcher.write_text(line, encoding="utf-8")
        return launcher
    launcher = bindir / "claude"
    launcher.write_text("#!" + sys.executable + "\n" + body.replace("#!PYTHON", ""), encoding="utf-8")
    launcher.chmod(0o755)
    return launcher


# A Claude Code whose transcript is gone: the session cannot continue the
# conversation it was having, and the task starts again.
FAKE_CLI = r'''#!PYTHON
import json, os, sys
args = sys.argv[1:]
dump = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dump.json")
runs = json.load(open(dump)) if os.path.exists(dump) else []
n = len(runs)
# The prompt is read back with its words joined: on Windows the launcher
# of the test hands the arguments over one by one, and the prompt (which
# has lines) arrives split. What the test wants to see is the prompt.
prompt = " ".join(args[args.index("-p") + 1:]) if "-p" in args else ""
runs.append(dict(prompt=prompt, resumed="--resume" in args))
json.dump(runs, open(dump, "w"))
def emit(obj):
    print(json.dumps(obj), flush=True)
if "--resume" in args:
    # It says which session it is and then dies: its transcript is not there
    # and it cannot continue the session it had.
    emit(dict(type="system", subtype="init", session_id="agent-1",
              tools=["Read", "Edit", "Write", "Bash"]))
    sys.exit(1)
with open("notes.txt", "w") as f:
    f.write("the work of the agent\n")
emit(dict(type="system", subtype="init", session_id="agent-1",
          tools=["Read", "Edit", "Write", "Bash"]))
if n == 0:
    emit(dict(type="assistant", message=dict(
        usage=dict(input_tokens=10, output_tokens=5),
        content=[dict(type="text", text="Now let me write the file.")])))
    emit(dict(type="result", subtype="success", num_turns=1, session_id="agent-1",
              result="Now let me write the file."))
    sys.exit(0)
emit(dict(type="assistant", message=dict(
    usage=dict(input_tokens=20, output_tokens=10),
    content=[dict(type="tool_use", name="Write",
                  input=dict(file_path=os.path.join(os.getcwd(), "notes.txt")))])))
emit(dict(type="result", subtype="success", num_turns=2, session_id="agent-1",
          result="Informe: escribi notes.txt."))
'''

# A Claude Code that dies at once: the session fails and the task is blocked.
FAKE_CLI_DEAD = r'''#!PYTHON
import sys
sys.exit(1)
'''


class Scripted:
    name = "openai"
    model = "m"
    last_usage = None
    api_key = "sk-test"

    def __init__(self, replies=None, error=None):
        self.replies = list(replies or [])
        self.error = error
        self.calls: list[dict] = []

    def ask(self, system, messages, **kw):
        self.calls.append(dict(messages=[dict(m) for m in messages], **kw))
        if self.replies:
            return self.replies.pop(0)
        if self.error:
            raise self.error
        return json.dumps(dict(final="done"))

    def first_prompt(self) -> str:
        if not self.calls:
            return ""
        return "\n".join(str(m.get("content") or "") for m in self.calls[0]["messages"])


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
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("x = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    monkeypatch.setenv(W.WORKTREES_ENV, str(tmp_path / "wt-root"))
    store = SessionStore()
    store.mark_repo(str(repo))
    store.set_model_price("openai", "m", in_cents_per_mtok=0, out_cents_per_mtok=10_000)
    store.set_model_price("anthropic", "m", in_cents_per_mtok=0, out_cents_per_mtok=10_000)

    def session(name="s", *, provider="openai", max_iterations=limits.DEFAULT_MAX_ITERATIONS):
        sid = store.create_session(name=name, role=name, provider=provider, model="m",
                                   repo_path=str(repo), base_ref="main",
                                   budget_cost_cents=10_000, max_iterations=max_iterations)
        info = W.create(repo, "main", session_id=sid, role=name)
        store.set_session_worktree(sid, info.path, info.branch)
        return sid

    yield dict(store=store, repo=repo, session=session)


def _kinds(store, sid):
    return [e["kind"] for e in store.list_events(sid, limit=1000)]


def _payload(store, sid, kind):
    for e in store.list_events(sid, limit=1000):
        if e["kind"] == kind:
            raw = e["payload"]
            return json.loads(raw) if isinstance(raw, str) else raw
    return None


def _claim_call():
    """The answer of a model that reserves the file it is going to write."""
    return json.dumps(dict(tool="claim", args=dict(patterns=["src/app.py"])))


def _write_call():
    """The answer of a model that writes a file."""
    return json.dumps(dict(tool="write_file",
                           args=dict(path="src/app.py", content="x = 2\n")))


def _working_replies():
    """The turns of a model that writes a file: the plan, the reservation, the
    file itself."""
    return ["I will change src/app.py.", _claim_call(), _write_call()]


def _run_cap(env, **kw):
    """A session that runs out of iterations with its work half done.

    It writes a file and the cap arrives before it can finish the task.
    """
    store = env["store"]
    prov = Scripted(_working_replies(), **kw)
    sid = env["session"]("a", max_iterations=3)
    tid = store.enqueue_task(title="t", prompt="do it", assigned_session_id=sid)
    out = SessionRunner(store, sid, provider_factory=lambda s: prov).run_task(store.claim_task(sid))
    return out, tid, sid


# ── 1. the cap of the iterations ───────────────────────────────────────────
def test_the_cap_leaves_the_branch_and_a_summary_of_what_it_did(env):
    store = env["store"]
    out, tid, sid = _run_cap(env)
    assert out.task_status == "needs_review"
    assert out.session_status == "waiting_human"
    assert "iteration limit" in out.reason
    s = store.get_session(sid)
    log = _git(s["worktree_path"], "log", "-1", "--name-only", "--format=%s")
    assert "src/app.py" in log
    assert _git(s["worktree_path"], "status", "--porcelain") == ""
    summary = store.get_task(tid)["result_summary"]
    assert "The session stopped: iteration limit (3) reached." in summary
    hand = store.task_handover(tid)
    assert len(hand["commits"]) == 1
    assert hand["commits"][0]["sha"]
    assert hand["commits"][0]["branch"].startswith("cl/")
    ev = _payload(store, sid, "work.left_ready")
    assert ev and ev["task_status"] == "needs_review"
    assert ev["commit"] == hand["commits"][0]["sha"]


# ── 2. the quota of the provider ───────────────────────────────────────────

def test_the_quota_that_is_spent_is_a_wait_and_not_a_failure(env):
    """The provider said its quota is spent: the task waits, it does not fail."""
    store = env["store"]
    sid = env["session"]()
    providers.mark_quota_exhausted(store.get_session(sid))
    prov = Scripted()
    tid = store.enqueue_task(title="t", prompt="do it", assigned_session_id=sid)
    out = SessionRunner(store, sid, provider_factory=lambda s: prov).run_task(store.claim_task(sid))

    # It is a wait: the task goes back to the queue.
    assert out.task_status == "queued"
    assert store.get_task(tid)["status"] == "queued"
    assert out.session_status == "waiting_human"
    assert "usage limit reached" in out.reason
    assert prov.calls == []                       # no provider call
    # The reason is in the timeline.
    assert "environment.quota_exhausted" in _kinds(store, sid)


def test_the_quota_that_is_spent_while_the_session_works_keeps_the_work(env):
    """The quota ran out in the middle of the task: the work is not lost."""
    store = env["store"]
    prov = Scripted(_working_replies(), error=QUOTA_ERROR)
    sid = env["session"]("a")
    tid = store.enqueue_task(title="t", prompt="do it", assigned_session_id=sid)
    out = SessionRunner(store, sid, provider_factory=lambda s: prov).run_task(store.claim_task(sid))

    # It is a wait, not a failure.
    assert out.task_status == "queued"
    assert store.get_task(tid)["status"] == "queued"
    assert "usage limit reached" in out.reason
    assert "environment.quota_exhausted" in _kinds(store, sid)

    # The work is kept: the branch carries it and the summary says so.
    s = store.get_session(sid)
    assert "src/app.py" in _git(s["worktree_path"], "log", "-1", "--name-only", "--format=%s")
    summary = store.get_task(tid)["result_summary"]
    assert "What it did:" in summary and "src/app.py" in summary
    assert "What it did not:" in summary
    assert store.task_handover(tid)["commits"]


# ── 3. a task that is started again carries the context ────────────────────

def test_a_task_that_is_started_again_carries_the_context_of_the_run_that_failed(env):
    """A task that starts again from zero loses the work of the run before it."""
    store = env["store"]
    prov = Scripted(_working_replies(), error=QUOTA_ERROR)
    sid = env["session"]("a")
    tid = store.enqueue_task(title="t", prompt="do it", assigned_session_id=sid)
    SessionRunner(store, sid, provider_factory=lambda s: prov).run_task(store.claim_task(sid))
    assert store.get_task(tid)["status"] == "queued"

    # The task is started again: the quota came back and the session picks
    # the task up.
    providers.reset_quotas()
    store.set_session_status(sid, "idle")
    again = Scripted([json.dumps(dict(final="done"))])
    SessionRunner(store, sid, provider_factory=lambda s: again).run_task(store.claim_task(sid))

    prompt = again.first_prompt()
    assert "AN EARLIER RUN OF THIS TASK COULD NOT GO ON" in prompt
    assert "it changed: src/app.py" in prompt
    assert "it left these commits" in prompt
    assert "Do not start from zero: continue from what it left." in prompt


# ── 4. the CLI that could not be resumed ────────────────────────────────────
def test_the_cli_that_could_not_be_resumed_starts_the_task_again_with_the_context(env, tmp_path,
                                                                                 monkeypatch):
    store = env["store"]
    exe = _fake_cli(tmp_path, FAKE_CLI)
    monkeypatch.setenv("CONDUCTLOOP_CLAUDE_BIN", str(exe))
    sid = env["session"]("a", provider="anthropic")
    tid = store.enqueue_task(title="t", prompt="do it", assigned_session_id=sid)
    AgentCliRunner(store, sid, provider_factory=lambda s: Scripted()).run_task(store.claim_task(sid))
    assert "agent.resume_failed" in _kinds(store, sid)
    runs = json.loads((tmp_path / "bin" / "dump.json").read_text())
    restart = next(r["prompt"] for r in runs if "AN EARLIER RUN" in r["prompt"])
    assert "the CLI could not be resumed" in restart
    assert "it changed: notes.txt" in restart
    assert store.get_task(tid)["status"] in ("needs_review", "done")


# ── 5. the task a hand carried ─────────────────────────────────────────────

def test_the_work_the_session_left_ready_is_not_a_rescue(env):
    """The number of the task: 0 tasks of the loop that a hand had to carry.

    The session left the work ready — the branch, the commits, the summary —
    and the person took it in a minute. That is not a rescue: the loop did
    not leave the task half done.
    """
    from ops_dashboard import night

    store = env["store"]
    _out, tid, sid = _run_cap(env)
    assert store.review_task(tid, accept=True, note="taken")
    store.record_event(sid, "task.reviewed", dict(decision="accept"), task_id=tid)
    report = night.build_report(dt.date.today(), store=store)
    assert report["tasks"]["closed"] == 1
    assert report["tasks"]["rescued"] == 0


def test_a_task_that_a_hand_carried_after_a_failure_is_still_a_rescue(env, tmp_path, monkeypatch):
    """The number stays honest: a failure and a hand is a rescue.

    The work of a session that failed is not ready to be taken: somebody
    has to finish it, and the report says so.
    """
    from ops_dashboard import night

    store = env["store"]
    exe = _fake_cli(tmp_path, FAKE_CLI_DEAD)
    monkeypatch.setenv("CONDUCTLOOP_CLAUDE_BIN", str(exe))

    sid = env["session"]("a", provider="anthropic")
    tid = store.enqueue_task(title="t", prompt="do it", assigned_session_id=sid)
    out = AgentCliRunner(store, sid, provider_factory=lambda s: Scripted()).run_task(
        store.claim_task(sid))
    assert out.task_status == "blocked"          # the session failed

    # The owner finishes the task by hand and accepts it: the work of a
    # session that failed is not ready to be taken, somebody has to do it.
    assert store.set_task_status(tid, sid, "done", result_summary="finished by hand")
    store.record_event(sid, "task.reviewed", dict(decision="accept"), task_id=tid)

    report = night.build_report(dt.date.today(), store=store)
    assert report["tasks"]["closed"] == 1
    assert report["tasks"]["rescued"] == 1

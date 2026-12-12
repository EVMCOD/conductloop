"""The cycles of a session (task #169).

A session whose gate is red goes on: it starts another cycle, and the first
prompt of that cycle carries what the gate said — which of the three things
is red, with the evidence, and the instruction to fix it before doing
anything else.

The limits of a session are the limits of ONE cycle (the time of a run, the
resumes of a run, the iterations of a session), and the cap of the session is
the number of cycles: a setting whose default of one leaves the sessions
that exist exactly as they are.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading

import pytest

from ops_dashboard.sessions import SessionStore, cycles, limits
from ops_dashboard.sessions import worktrees as W
from ops_dashboard.sessions.runner import SessionRunner

GIT_ENV = dict(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_NOSYSTEM="1")


def _git(cwd, *args):
    env = dict(os.environ)
    env.update(GIT_ENV)
    env["HOME"] = str(cwd)
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, env=env).stdout


def J(tool=None, final=None, **args):
    """One reply of the model: a tool call, or the report of the run."""
    payload = dict(final=final) if final is not None else dict(tool=tool, args=args)
    return json.dumps(payload)


class Scripted:
    """Replies from a list (then a default that never finishes the task)."""

    name = "openai"
    model = "m"
    last_usage = None

    def __init__(self, replies, default=None, usage=None):
        self.replies, self.default, self.usage = list(replies), default, usage
        self.calls: list[list[dict]] = []

    def ask(self, system, messages, **kw):
        self.calls.append([dict(m) for m in messages])
        # The usage of this call: one for every call, or the same for all.
        if isinstance(self.usage, list):
            self.last_usage = self.usage.pop(0) if self.usage else None
        else:
            self.last_usage = self.usage
        if self.replies:
            return self.replies.pop(0)
        return self.default or J("list_dir")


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
    (repo / "src" / "app.py").write_text("VALUE = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    monkeypatch.setenv(W.WORKTREES_ENV, str(tmp_path / "wt-root"))
    store = SessionStore()
    store.mark_repo(str(repo))
    store.set_model_price("openai", "m", in_cents_per_mtok=0, out_cents_per_mtok=10_000)

    def session(name="a", **kw):
        budget = kw.pop("budget_cost_cents", 10_000)
        sid = store.create_session(name=name, role=name, provider="openai", model="m",
                                   repo_path=str(repo), base_ref="main",
                                   budget_cost_cents=budget,
                                   max_iterations=kw.pop("max_iterations",
                                                         limits.DEFAULT_MAX_ITERATIONS),
                                   **kw)
        info = W.create(repo, "main", session_id=sid, role=name)
        store.set_session_worktree(sid, info.path, info.branch)
        return sid

    def task(sid, title="t", prompt="do it"):
        return store.enqueue_task(title=title, prompt=prompt, assigned_session_id=sid)

    return dict(store=store, repo=repo, session=session, task=task)


def _run(env, replies, **kw):
    """Run one task with a scripted model. Returns (outcome, session id, task id)."""
    store = env["store"]
    prov = Scripted(replies)
    sid = env["session"](**kw)
    tid = env["task"](sid)
    runner = SessionRunner(store, sid, provider_factory=lambda s: prov)
    out = runner.run_task(store.claim_task(sid))
    env["prov"] = prov
    return out, sid, tid


def _kinds(store, sid):
    return [e["kind"] for e in store.list_events(sid, limit=1000)]


def _events(store, sid, kind):
    return [e for e in store.list_events(sid, limit=1000) if e["kind"] == kind]


def _payload(ev):
    p = ev["payload"]
    return p if isinstance(p, dict) else json.loads(p)


def _sent(env, call_index):
    """What the model was sent in one call of the session."""
    return json.dumps(env["prov"].calls[call_index])


def _evals_that_do_not_hold(repo):
    """A repository with evals: a required case that cannot pass."""
    evals = repo / "evals"
    (evals / "mini").mkdir(parents=True)
    suite = dict(
        conductloop=dict(suite="mini", target="db.search"),
        evals=[dict(id=1, prompt="a note that is not there",
                    expected_output="nothing is found",
                    files=[], assertions=[],
                    conductloop=dict(key="mini-never", required=True,
                                     checks=[dict(type="results_count", min=1)]))],
    )
    (evals / "mini" / "evals.json").write_text(json.dumps(suite, indent=2), encoding="utf-8")
    cases = dict()
    cases["mini/mini-never"] = True
    baseline = dict(
        version=1,
        policy="fail if any required case fails or any score drops > 5 points",
        overall=dict(passed=1, total=1, score=100.0),
        suites=dict(mini=dict(passed=1, total=1, score=100.0)),
        cases=cases,
    )
    (evals / "baseline.json").write_text(json.dumps(baseline, indent=2), encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "the evals of the repository")


# ── the setting ────────────────────────────────────────────────────────────

def test_the_number_of_cycles_is_a_setting_with_a_default_of_one(monkeypatch):
    """The cap of the session is the number of cycles, and the default is
    one: the behaviour of today."""
    assert limits.DEFAULT_MAX_CYCLES == 1
    assert limits.MAX_CYCLES_ENV == "CONDUCTLOOP_SESSIONS_MAX_CYCLES"
    assert limits.MAX_CYCLES_CONFIG_KEY == "code_agent_max_cycles"
    assert limits.resolve_max_cycles(None) == 1
    assert limits.resolve_max_cycles("3") == 3
    assert limits.resolve_max_cycles(99) == limits.HARD_MAX_CYCLES
    assert cycles.max_cycles() == 1
    # The environment wins over the default.
    monkeypatch.setenv(limits.MAX_CYCLES_ENV, "4")
    assert cycles.max_cycles() == 4


def test_the_default_leaves_the_sessions_exactly_as_they_are(env, monkeypatch):
    """One cycle is the behaviour of today: one run, the gate, and the
    verdict the gate says."""
    monkeypatch.delenv(limits.MAX_CYCLES_ENV, raising=False)
    monkeypatch.setattr(cycles, "_config", lambda: dict())
    assert cycles.max_cycles() == 1
    out, sid, tid = _run(env, [J("claim", patterns=["src/app.py"]),
                                J("edit_file", path="src/app.py", old="VALUE = 1", new="VALUE = 2"),
                                J(final="the value is 2 now")])
    kinds = _kinds(env["store"], sid)
    assert kinds.count("run.measured") == 1
    assert kinds.count("run.cycle") == 1
    assert kinds.count("run.cycle_started") == 1
    assert out.task_status == "needs_review"
    assert env["store"].get_session(sid)["status"] == "idle"


# ── the gate is red: the session goes on ───────────────────────────────────

def test_a_red_gate_starts_another_cycle_with_the_evidence_in_the_first_prompt(env, monkeypatch):
    """The gate is red: the session starts another cycle, and the first
    prompt of that cycle carries what the gate said."""
    monkeypatch.setenv(limits.MAX_CYCLES_ENV, "3")
    _evals_that_do_not_hold(env["repo"])
    out, sid, tid = _run(env, [J("claim", patterns=["src/app.py"]),
                                J("edit_file", path="src/app.py", old="VALUE = 1", new="VALUE = 2"),
                                J(final="the value is 2 now"),
                                J("claim", patterns=["src/app.py"]),
                                J("edit_file", path="src/app.py", old="VALUE = 2", new="VALUE = 3"),
                                J(final="the value is 3 now")])
    store = env["store"]
    kinds = _kinds(store, sid)
    # Two cycles: the gate was red in the first one.
    assert kinds.count("run.cycle_started") == 2
    assert kinds.count("run.measured") == 2
    seen = [_payload(e) for e in _events(store, sid, "run.cycle")]
    assert seen[0]["kind"] == "red"
    assert seen[0]["red"] is True
    assert seen[0]["next"] == "another cycle"
    assert seen[0]["what"]
    assert seen[0]["red_what"]
    # The first prompt of the second cycle carries the evidence of the gate.
    sent = _sent(env, 3)
    assert "The gate of the previous cycle is RED" in sent
    assert "the evals of the repository do not hold" in sent
    assert "mini/mini-never" in sent
    assert "Before doing anything else" in sent
    # The second cycle is red too: the work is kept for the person.
    assert out.task_status == "needs_review"
    assert store.get_session(sid)["status"] == "idle"


def test_a_green_gate_ends_the_session_as_today(env, monkeypatch):
    """The gate is green: the session ends as it always did — the commit,
    the dry-merge and the task waiting for the person."""
    monkeypatch.setenv(limits.MAX_CYCLES_ENV, "3")
    out, sid, tid = _run(env, [J("claim", patterns=["src/app.py"]),
                                J("edit_file", path="src/app.py", old="VALUE = 1", new="VALUE = 2"),
                                J(final="the value is 2 now")])
    store = env["store"]
    assert _kinds(store, sid).count("run.cycle_started") == 1
    assert out.task_status == "needs_review"
    assert store.get_session(sid)["status"] == "idle"
    assert "ready for human review" in out.reason


def test_a_cycle_that_did_not_advance_ends_the_session(env, monkeypatch):
    """A cycle that did not advance the branch ends the session: the gate of
    the task before this one."""
    monkeypatch.setenv(limits.MAX_CYCLES_ENV, "3")
    out, sid, tid = _run(env, [J(final="there was nothing to do here")])
    store = env["store"]
    assert _kinds(store, sid).count("run.cycle_started") == 1
    assert out.task_status == "needs_review"
    assert "the run did not advance the branch" in out.reason
    # The task is not in the queue any more: no other run of it.
    assert store.claim_task(sid) is None


def test_two_cycles_in_a_row_with_a_red_gate_end_the_session_with_the_reason(env, monkeypatch):
    """A gate that stays red ends the session: two cycles in a row, and the
    reason says so. The work of the task is kept."""
    monkeypatch.setenv(limits.MAX_CYCLES_ENV, "5")
    _evals_that_do_not_hold(env["repo"])
    out, sid, tid = _run(env, [J("claim", patterns=["src/app.py"]),
                                J("edit_file", path="src/app.py", old="VALUE = 1", new="VALUE = 2"),
                                J(final="the value is 2 now"),
                                J("claim", patterns=["src/app.py"]),
                                J("edit_file", path="src/app.py", old="VALUE = 2", new="VALUE = 3"),
                                J(final="the value is 3 now")])
    store = env["store"]
    # Two cycles, not five: a gate that stays red is not fixed by a third one.
    assert _kinds(store, sid).count("run.cycle_started") == 2
    assert "two cycles in a row" in out.reason
    assert "the evals of the repository do not hold" in out.reason
    # The work is kept: the task waits for the person, it is not a failure.
    assert out.task_status == "needs_review"
    assert store.get_session(sid)["status"] == "idle"
    assert "the gate is red" in store.get_task(tid)["result_summary"]


# ── the limits are per cycle ───────────────────────────────────────────────

def test_the_iterations_are_the_iterations_of_one_cycle(env, monkeypatch):
    """The iterations of a session are the iterations of ONE cycle: the
    second cycle starts with a full budget of turns."""
    monkeypatch.setenv(limits.MAX_CYCLES_ENV, "2")
    _evals_that_do_not_hold(env["repo"])
    out, sid, tid = _run(env, [J("claim", patterns=["src/app.py"]),
                                J("edit_file", path="src/app.py", old="VALUE = 1", new="VALUE = 2"),
                                J(final="the value is 2 now"),
                                J("claim", patterns=["src/app.py"]),
                                J("edit_file", path="src/app.py", old="VALUE = 2", new="VALUE = 3"),
                                J(final="the value is 3 now")],
                           max_iterations=3)
    store = env["store"]
    # Six turns: three in each cycle. With the limit of the whole session the
    # second cycle would have had no turns left and the session would have
    # stopped with the iteration limit.
    assert len(env["prov"].calls) == 6
    assert "limit.iterations" not in _kinds(store, sid)
    assert _kinds(store, sid).count("run.cycle_started") == 2


# ── the budget and the cancellation stop a persistent session ──────────────

def test_the_budget_stops_a_persistent_session_with_the_work_kept(env, monkeypatch):
    """The budget is the limit the product already enforces: the session is
    paused with its work kept, never blocked."""
    monkeypatch.setenv(limits.MAX_CYCLES_ENV, "3")
    store = env["store"]
    prov = Scripted([J("claim", patterns=["src/app.py"]),
                     J("edit_file", path="src/app.py", old="VALUE = 1", new="VALUE = 2"),
                     J(final="the value is 2 now")],
                    usage=[dict(input_tokens=100, output_tokens=100),
                           dict(input_tokens=100, output_tokens=100),
                           dict(input_tokens=100, output_tokens=20000)])
    sid = env["session"](budget_cost_cents=100)
    tid = env["task"](sid)
    runner = SessionRunner(store, sid, provider_factory=lambda s: prov)
    out = runner.run_task(store.claim_task(sid))
    session = store.get_session(sid)
    assert session["status"] == "paused"
    assert out.task_status is None                       # the task stays in flight
    assert store.get_task(tid)["status"] == "running"
    # The work of the session is kept in its worktree.
    assert os.path.isfile(os.path.join(session["worktree_path"], "src", "app.py"))


def test_the_cancellation_stops_a_persistent_session_with_the_work_kept(env, monkeypatch):
    """The person cancels the session: the task goes back to the queue and
    the work is kept."""
    monkeypatch.setenv(limits.MAX_CYCLES_ENV, "3")
    _evals_that_do_not_hold(env["repo"])
    store = env["store"]
    cancel = threading.Event()
    prov = Scripted([J("claim", patterns=["src/app.py"]),
                     J("edit_file", path="src/app.py", old="VALUE = 1", new="VALUE = 2"),
                     J(final="the value is 2 now"),
                     J("claim", patterns=["src/app.py"]),
                     J("edit_file", path="src/app.py", old="VALUE = 2", new="VALUE = 3"),
                     J(final="the value is 3 now")])
    sid = env["session"]()
    tid = env["task"](sid)

    def factory(s):
        # The person cancels while the second cycle works.
        if len(prov.calls) >= 3:
            cancel.set()
        return prov

    runner = SessionRunner(store, sid, provider_factory=factory, cancel=cancel)
    out = runner.run_task(store.claim_task(sid))
    session = store.get_session(sid)
    assert session["status"] == "idle"
    assert out.reason == "cancelled"
    assert store.get_task(tid)["status"] == "queued"
    # The work of the session is kept in its worktree.
    assert os.path.isfile(os.path.join(session["worktree_path"], "src", "app.py"))

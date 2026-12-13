"""The cap of the day (task #179).

On the night of the 12th of December the loop hit the limit of the provider
twice: the sessions it opens were created with ``budget_cost_cents = 0``,
which means "no limit", so the only thing that stopped the work was the
answer of the provider.

The loop has a budget now: **the budget of the app** is the cap of the day,
every session of the loop carries it, and the day cannot cost more than the
person allowed. When the cap is reached the loop **waits**: it does not fail,
it does not spend, and the work in the worktree is kept for the next day.

This file pins the four things of the task:

* a session of the loop that fits in the cap carries the cap and starts;
* a session that does not fit in what is left of the cap does not start, and
  the reason is said out loud;
* a session that waits when the cap is reached keeps its task in the queue
  and its work in the worktree, with the reason in its timeline;
* the person sees the cap of the day, what has been spent and what is left.
"""
from __future__ import annotations

import json
import os
import subprocess

import pytest

from ops_dashboard.sessions import SessionStore
from ops_dashboard.sessions import worktrees as W

GIT_ENV = dict(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_NOSYSTEM="1")


def _git(cwd, *args):
    env = dict(os.environ)
    env.update(GIT_ENV)
    env["HOME"] = str(cwd)
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, env=env).stdout


class FakeSupervisor:
    """The supervisor, without the CLI: it remembers what it was asked.

    The real supervisor carries the store of the sessions (``routes_sessions
    ._store()`` reads it from there), so the stand-in carries it too.
    """

    def __init__(self):
        self.started: list[tuple[int, bool]] = []
        self.live: list[int] = []
        self.store = SessionStore()

    def start(self, session_id: int, *, stop_when_idle: bool = False) -> None:
        self.started.append((int(session_id), bool(stop_when_idle)))

    def running(self) -> list[int]:
        return list(self.live)

    def provider_factory(self, session: dict):
        return object()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """The database, a repository marked for sessions and the price of a model."""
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

    from ops_dashboard import routes_sessions as rs

    fake = FakeSupervisor()
    monkeypatch.setattr(rs, "supervisor", lambda: fake)

    return dict(store=store, repo=repo, fake=fake)


# ── the helpers ─────────────────────────────────────────────────────────────

def _open(env, *, budget: int = 0, name: str = "loop") -> int:
    """Open a session of the loop the way the loop opens one."""
    from ops_dashboard import routes_sessions as rs

    return rs.open_code_session(name=name, role="dev", provider="openai", model="m",
                                repo_path=str(env["repo"]), base_ref="main",
                                budget_cost_cents=budget)


def _spend(env, cents: float, *, sid: int | None = None, name: str = "spender") -> int:
    """Make the day cost something: a turn of a session with a price."""
    store = env["store"]
    if sid is None:
        sid = _open(env, name=name)
    # 10_000 cents per million tokens out: 100 tokens out cost one cent.
    store.record_event(sid, "turn.done", {"ok": True}, tokens_out=int(cents * 100))
    return sid


def _task(env, sid: int) -> int:
    """A task of the loop, waiting in the queue."""
    return env["store"].enqueue_task(title="fix the evals", prompt="make them pass",
                                     assigned_session_id=sid)


def _events(env, sid: int) -> list[dict]:
    return env["store"].list_events(sid, limit=200)


def _payload(event: dict) -> dict:
    payload = event.get("payload")
    if isinstance(payload, dict):
        return payload
    return json.loads(payload) if payload else {}


# ── (1) a session that fits carries the cap of the app ─────────────────────

def test_a_session_of_the_loop_carries_the_cap_of_the_app(env):
    """The session that comes with no budget of its own carries the budget of
    the app: the day cannot cost more than the person allowed."""
    from ops_dashboard import agent_jobs, loop_budget

    agent_jobs.set_app_budget_cents(1000)
    sid = _open(env, budget=0)
    session = env["store"].get_session(sid)
    assert session is not None
    assert session["budget_cost_cents"] == 1000
    assert loop_budget.budget_for(0) == 1000


def test_a_session_that_fits_starts_and_works(env):
    """The session that fits in the cap starts: the loop is not stopped by a
    cap it has not reached."""
    from ops_dashboard import agent_jobs
    from ops_dashboard import routes_sessions as rs

    agent_jobs.set_app_budget_cents(1000)
    sid = _open(env, budget=0)
    started, reason = rs.start_or_wait(sid, stop_when_idle=True)
    assert started is True
    assert reason == ""
    assert env["fake"].started == [(sid, True)]


def test_without_a_cap_the_session_keeps_the_budget_it_came_with(env):
    """No cap, no cap: the session of the loop is the one it asked for."""
    from ops_dashboard import agent_jobs, loop_budget

    agent_jobs.set_app_budget_cents(0)
    sid = _open(env, budget=0)
    session = env["store"].get_session(sid)
    assert session is not None
    assert session["budget_cost_cents"] == 0
    assert loop_budget.budget_for(0) == 0


# ── (2) a session that does not fit does not start ─────────────────────────

def test_a_session_that_does_not_fit_in_the_cap_does_not_start(env):
    """The session asks for more than what is left of the cap of the day: it
    does not start, and the reason is said."""
    from ops_dashboard import agent_jobs, loop_budget
    from ops_dashboard import routes_sessions as rs

    agent_jobs.set_app_budget_cents(100)
    sid = _open(env, budget=200)
    started, reason = rs.start_or_wait(sid, stop_when_idle=True)
    assert started is False
    assert reason == loop_budget.SPENT
    # The supervisor was never asked: nothing ran, nothing was spent.
    assert env["fake"].started == []


def test_a_session_opened_before_the_cap_gets_it_when_it_starts(env):
    """A session opened before the person set the cap carries none (a budget
    of zero means "no limit"): it gets what is left of the cap of the day
    before it starts, so it cannot spend without a cap."""
    from ops_dashboard import agent_jobs
    from ops_dashboard import routes_sessions as rs

    sid = _open(env, budget=0)        # opened with no cap in place
    agent_jobs.set_app_budget_cents(1000)
    started, reason = rs.start_or_wait(sid)
    assert started is True
    assert reason == ""
    session = env["store"].get_session(sid)
    assert session is not None
    assert session["budget_cost_cents"] == 1000


def test_a_session_that_already_spent_more_than_the_day_has_left_does_not_start(env):
    """The session was opened before the cap and already spent more than what
    is left of the day: it does not start, because it would spend without a
    cap."""
    from ops_dashboard import agent_jobs, loop_budget
    from ops_dashboard import routes_sessions as rs

    sid = _open(env, budget=0)
    _spend(env, 100, sid=sid)                 # it spent before the cap existed
    agent_jobs.set_app_budget_cents(150)      # 50 cents are left of the day
    started, reason = rs.start_or_wait(sid)
    assert started is False
    assert reason == loop_budget.UNBOUNDED
    assert env["fake"].started == []


# ── (3) the loop waits when the cap is reached ──────────────────────────────

def test_the_loop_waits_when_the_cap_is_reached(env):
    """The cap is spent: the session waits. It does not fail, it does not
    spend, the reason is in its timeline, its task stays in the queue and
    the work in its worktree is kept."""
    from ops_dashboard import agent_jobs, loop_budget
    from ops_dashboard import routes_sessions as rs

    agent_jobs.set_app_budget_cents(100)
    _spend(env, 100)          # the day is over: the cap is spent
    sid = _open(env, budget=0)
    tid = _task(env, sid)
    started, reason = rs.start_or_wait(sid, stop_when_idle=True)
    assert started is False
    assert reason == loop_budget.SPENT
    # Nothing ran.
    assert env["fake"].started == []
    # The reason is in the timeline of the session, with the numbers.
    kinds = [e["kind"] for e in _events(env, sid)]
    assert "budget.exhausted" in kinds
    event = next(e for e in _events(env, sid) if e["kind"] == "budget.exhausted")
    payload = _payload(event)
    assert payload["reason"] == loop_budget.SPENT
    assert payload["cap_cents"] == 100
    assert payload["spent_cents"] == 100
    assert payload["left_cents"] == 0
    # The session waits: it is paused, not failed.
    session = env["store"].get_session(sid)
    assert session is not None
    assert session["status"] == "paused"
    assert session["last_error"] == loop_budget.SPENT
    # The work is kept: the task waits in the queue and the worktree is there.
    task = env["store"].get_task(tid)
    assert task is not None and task["status"] == "queued"
    assert session["worktree_path"]
    assert os.path.isdir(session["worktree_path"])


def test_a_session_that_waits_starts_when_there_is_money_again(env):
    """The wait is not a failure: the next day, with money, it starts."""
    from ops_dashboard import agent_jobs
    from ops_dashboard import routes_sessions as rs

    agent_jobs.set_app_budget_cents(100)
    _spend(env, 100)
    sid = _open(env, budget=0)
    assert rs.start_or_wait(sid)[0] is False
    # The next day: the cap of the day is the cap of that day, and the
    # money of yesterday is yesterday's.
    tomorrow = loop_budget_now_tomorrow()
    from ops_dashboard import loop_budget

    assert loop_budget.state(tomorrow)["left_cents"] == 100
    assert loop_budget.reason_for(env["store"].get_session(sid), now=tomorrow) == ""


def loop_budget_now_tomorrow() -> int:
    """The first minute of the next day, in the clock of this machine."""
    import time

    now = int(time.time())
    return now + 60 * 60 * 24


# ── (4) the cap the person sees ────────────────────────────────────────────

def test_the_person_sees_the_cap_of_the_day(env):
    """The panel says the cap of the day, what has been spent and what is
    left."""
    from ops_dashboard import agent_jobs, system_jobs

    agent_jobs.set_app_budget_cents(1000)
    _spend(env, 250)
    budget = system_jobs.overview()["budget"]
    assert budget["cap_cents"] == 1000
    assert budget["spent_cents"] == 250
    assert budget["left_cents"] == 750
    assert budget["spent"] is False


def test_the_page_of_the_jobs_says_the_cap_and_what_is_left(env):
    """The API the page of the jobs reads carries the three numbers."""
    from ops_dashboard import agent_jobs, routes_jobs

    agent_jobs.set_app_budget_cents(1000)
    _spend(env, 250)
    out = routes_jobs._agent_jobs()
    assert out["app_budget_cents"] == 1000
    assert out["spent_cents"] == 250
    assert out["left_cents"] == 750


def test_the_panel_says_the_cap_is_spent(env):
    """When the cap is reached, the panel says so."""
    from ops_dashboard import agent_jobs, system_jobs

    agent_jobs.set_app_budget_cents(100)
    _spend(env, 100)
    budget = system_jobs.overview()["budget"]
    assert budget["spent"] is True
    assert budget["reason"]
    assert budget["left_cents"] == 0


# ── the same money ──────────────────────────────────────────────────────────

def test_the_sessions_and_the_jobs_of_the_agent_spend_the_same_money(env):
    """One account for the whole loop: what the sessions of the day spent is
    what the jobs of the agent have left."""
    from ops_dashboard import agent_jobs, loop_budget

    agent_jobs.set_app_budget_cents(1000)
    _spend(env, 400)
    # A run of the agent that never opened a session: it spent money too.
    job = agent_jobs.save_job(name="nightly", cron="0 3 * * *", task_kind="named",
                               task_title="fix the evals", task_prompt="make them pass",
                               metric="the evals go from 48/48 to 52/52",
                               repo_path=str(env["repo"]), base_ref="main",
                               provider="openai", model="m", budget_cost_cents=200,
                               max_iterations=30, enabled=True)
    agent_jobs.record_run(job, status="ok", kind="scheduled", cost_cents=100, started=True)
    assert loop_budget.spent_cents() == 500
    assert loop_budget.left_cents() == 500


def test_a_run_of_the_agent_with_a_session_is_not_counted_twice(env):
    """The money of a session is the money of its run: it is counted once."""
    from ops_dashboard import agent_jobs, loop_budget

    agent_jobs.set_app_budget_cents(1000)
    sid = _spend(env, 300)
    job = agent_jobs.save_job(name="nightly", cron="0 3 * * *", task_kind="named",
                               task_title="fix the evals", task_prompt="make them pass",
                               metric="the evals go from 48/48 to 52/52",
                               repo_path=str(env["repo"]), base_ref="main",
                               provider="openai", model="m", budget_cost_cents=200,
                               max_iterations=30, enabled=True)
    agent_jobs.record_run(job, status="running", kind="scheduled", session_id=sid,
                          cost_cents=300)
    assert loop_budget.spent_cents() == 300


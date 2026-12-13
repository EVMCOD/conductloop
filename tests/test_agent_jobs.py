"""The jobs of the agent (task #171).

The scheduler of the app runs seven chores of its own and no work of an
agent: every session of the loop waits for the director to launch it. The
jobs of the agent (``ops_dashboard/agent_jobs.py``) are the other half — a
job says what it runs and when, and it opens a session the way the director
does.

This file pins the three things that make a job of the agent different from a
chore of the app, and the rule of the loop that applies to it:

* **it costs money** — no price, no budget, no start; and it does not start
  when the budget of the app is spent;
* **it is recovered** — a job that missed its slot (the Mac was asleep) runs
  when the app wakes, and a job does not run for a slot that came before it
  existed;
* **the person can turn it off** — and the panel says what state it is in.

And the rule that no job of the agent breaks: the task declares the number of
the product it moves. A job whose task names no number does not start, because
the session would ask the person for it, and a job exists to work without
them.

The supervisor is replaced by a stand-in: a job that opened a session for real
would launch a real CLI, and this file is about *when* a job runs and *what it
says*, not about the agent that runs inside.
"""
from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime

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

    def job(name="nightly", **kw):
        from ops_dashboard import agent_jobs

        return agent_jobs.save_job(
            name=name,
            cron=kw.pop("cron", "0 3 * * *"),
            task_kind=kw.pop("task_kind", "named"),
            task_title=kw.pop("task_title", "fix the evals"),
            task_prompt=kw.pop("task_prompt", "the evals go from 48/48 to 52/52"),
            metric=kw.pop("metric", "the evals go from 48/48 to 52/52"),
            repo_path=kw.pop("repo_path", str(repo)),
            base_ref="main",
            provider=kw.pop("provider", "openai"),
            model=kw.pop("model", "m"),
            budget_cost_cents=kw.pop("budget_cost_cents", 200),
            max_iterations=kw.pop("max_iterations", 30),
            enabled=kw.pop("enabled", True),
        )

    def created_at(name: str, when: datetime) -> None:
        """Pin the moment the job was created, so the tests of the schedule do
        not depend on the hour the suite happens to run at."""
        with store._tx() as c:
            c.execute("UPDATE agent_jobs SET created_at = ? WHERE name = ?",
                      (int(when.timestamp()), name))

    return dict(store=store, repo=repo, job=job, created_at=created_at, fake=fake)


def _run_of(env, name="nightly"):
    from ops_dashboard import agent_jobs

    return agent_jobs.last_run(name)


# ── the migration ───────────────────────────────────────────────────────────

def test_the_migration_of_the_jobs_is_there(env):
    """Migration 53: the jobs, their runs and the budget of the app."""
    from ops_dashboard import migrations

    assert 53 in {number for number, _title, _fn in migrations.MIGRATIONS}
    with env["store"]._read() as c:
        names = {r[0] for r in c.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"agent_jobs", "agent_job_runs", "agent_job_settings"} <= names


# ── the money: a job of the agent costs money ───────────────────────────────

def test_a_job_without_a_budget_does_not_start(env):
    """No budget, no start. The run says why."""
    from ops_dashboard import agent_jobs

    env["job"](budget_cost_cents=0)
    out = agent_jobs.run_job(agent_jobs.get_job("nightly"))
    assert out["ok"] is False
    assert out["error"] == agent_jobs.NO_BUDGET
    assert _run_of(env)["status"] == "skipped"


def test_a_job_without_a_price_does_not_start(env):
    """The price of the model is needed too: nobody knows what it costs."""
    from ops_dashboard import agent_jobs

    env["job"](model="unknown-model")
    out = agent_jobs.run_job(agent_jobs.get_job("nightly"))
    assert out["ok"] is False
    assert out["error"] == agent_jobs.NO_PRICE


def test_a_job_does_not_start_when_the_budget_of_the_app_is_spent(env):
    """The cap the person gave the app for the work that happens without them."""
    from ops_dashboard import agent_jobs

    env["job"](budget_cost_cents=200)
    agent_jobs.set_app_budget_cents(100)
    out = agent_jobs.run_job(agent_jobs.get_job("nightly"))
    assert out["ok"] is False
    assert out["error"] == agent_jobs.APP_BUDGET_SPENT
    # Without the cap it runs.
    agent_jobs.set_app_budget_cents(0)
    assert agent_jobs.run_job(agent_jobs.get_job("nightly"))["ok"] is True


def test_a_job_that_is_off_does_not_start(env):
    """The switch of the person: a job that is off never starts."""
    from ops_dashboard import agent_jobs

    env["job"](enabled=False)
    out = agent_jobs.run_job(agent_jobs.get_job("nightly"))
    assert out["ok"] is False
    assert out["error"] == agent_jobs.OFF


# ── the rule of the loop: the task names the number it moves ───────────────

def test_a_job_whose_task_names_no_number_does_not_start(env):
    """The number of the product: a job exists to work without the person, so
    it cannot wait for the person to say what it moves."""
    from ops_dashboard import agent_jobs

    env["job"](metric="", task_title="fix the evals", task_prompt="make it better")
    out = agent_jobs.run_job(agent_jobs.get_job("nightly"))
    assert out["ok"] is False
    assert out["error"] == agent_jobs.NO_METRIC


def test_the_number_of_the_job_is_the_number_it_moves(env):
    """The number the job declares is the one that travels to the task."""
    from ops_dashboard import agent_jobs

    env["job"](metric="the evals go from 48/48 to 52/52")
    out = agent_jobs.run_job(agent_jobs.get_job("nightly"))
    assert out["ok"] is True
    assert out["metric"] == "the evals go from 48/48 to 52/52"
    session = env["store"].get_session(out["session_id"])
    assert session is not None
    task = env["store"].list_tasks(session_id=out["session_id"])[0]
    assert task["metric"] == "the evals go from 48/48 to 52/52"


# ── the job opens a session the way the director does ───────────────────────

def test_the_job_opens_a_session_and_the_timeline_says_which_job(env):
    """The same door the chat uses: a session, a worktree and a branch. The
    timeline of the session says which job opened it."""
    from ops_dashboard import agent_jobs

    env["job"]()
    out = agent_jobs.run_job(agent_jobs.get_job("nightly"))
    assert out["ok"] is True
    sid = out["session_id"]
    session = env["store"].get_session(sid)
    assert session["branch"].startswith("cl/")
    assert session["worktree_path"]
    # The supervisor was asked to start it, and the loop does not nest: the
    # job started one session, not a session that starts jobs.
    assert env["fake"].started == [(sid, True)]
    events = env["store"].list_events(sid, limit=100)
    kinds = [e["kind"] for e in events]
    assert "job.started" in kinds
    started = next(e for e in events if e["kind"] == "job.started")
    payload = started["payload"]
    payload = payload if isinstance(payload, dict) else json.loads(payload)
    assert payload["job"] == "nightly"
    assert payload["metric"] == "the evals go from 48/48 to 52/52"
    # The run of the job is written down: it says it is running.
    run = _run_of(env)
    assert run["status"] == "running" and run["session_id"] == sid


def test_the_end_of_the_session_says_what_it_moved_and_what_it_cost(env):
    """When the session of the job ends, the job says what the run moved and
    what it cost — the words of the gate, in one line."""
    from ops_dashboard import agent_jobs

    env["job"]()
    out = agent_jobs.run_job(agent_jobs.get_job("nightly"))
    sid = out["session_id"]
    # The gate measured the run of the session (task #168).
    env["store"].record_event(sid, "run.measured", {
        "advanced": True, "advanced_by": 2, "integrates": True, "evals": True,
        "evals_score": 52, "commits": 2,
    })
    env["store"].set_session_status(sid, "idle")
    agent_jobs.session_finished(sid)
    run = _run_of(env)
    assert run["status"] == "ok"
    assert "the branch advanced" in run["summary"]
    assert "the dry-merge is clean" in run["summary"]
    assert "the evals of the repository hold" in run["summary"]
    assert run["cost_cents"] is not None
    # The timeline of the session says it too.
    kinds = [e["kind"] for e in env["store"].list_events(sid, limit=200)]
    assert "job.finished" in kinds


def test_the_loop_never_nests(env):
    """While a job of the agent runs, no other one starts."""
    from ops_dashboard import agent_jobs

    env["job"]()
    out = agent_jobs.run_job(agent_jobs.get_job("nightly"))
    sid = out["session_id"]
    env["fake"].live = [sid]
    assert agent_jobs.busy() is True
    env["fake"].live = []
    assert agent_jobs.busy() is False


# ── the schedule ────────────────────────────────────────────────────────────

def test_the_tick_runs_the_job_of_this_minute(env):
    """The cron of the job, and the tick of the scheduler."""
    from ops_dashboard import agent_jobs

    env["job"](cron="0 3 * * *")
    out = agent_jobs.tick(datetime(2026, 12, 13, 3, 0))
    assert [r["agent_job"] for r in out if r.get("ok")] == ["nightly"]
    # A minute that does not match is not the minute of the job.
    assert agent_jobs.tick(datetime(2026, 12, 13, 3, 1)) == []


def test_the_tick_does_not_run_the_job_twice_in_the_same_minute(env):
    """The claim of the minute: two schedulers on one database do not both
    start a session for the same slot."""
    from ops_dashboard import agent_jobs

    env["job"](cron="0 3 * * *")
    now = datetime(2026, 12, 13, 3, 0)
    first = agent_jobs.tick(now)
    second = agent_jobs.tick(now)
    assert [r for r in first if r.get("ok")]
    assert not [r for r in second if r.get("ok")]


def test_a_job_that_missed_its_slot_runs_when_the_app_wakes(env):
    """The recovery: a job of the agent that never ran is worse than one that
    ran late, because the person was told it would happen."""
    from ops_dashboard import agent_jobs

    env["job"](cron="0 3 * * *")
    # The job existed before the slot of 03:00, and the app wakes at 09:15.
    env["created_at"]("nightly", datetime(2026, 12, 12, 9, 0))
    out = agent_jobs.catch_up(datetime(2026, 12, 13, 9, 15))
    assert [r["agent_job"] for r in out if r.get("ok")] == ["nightly"]
    assert _run_of(env)["kind"] == "catchup"


def test_a_job_does_not_run_for_a_slot_that_came_before_it_existed(env):
    """A job does not run for a slot that was before it was created."""
    from ops_dashboard import agent_jobs

    env["job"](cron="0 3 * * *")
    # The job was created at 09:00, after the slot of 03:00 of that day.
    env["created_at"]("nightly", datetime(2026, 12, 13, 9, 0))
    assert agent_jobs.catch_up(datetime(2026, 12, 13, 9, 15)) == []


# ── the panel ───────────────────────────────────────────────────────────────

def test_the_panel_says_the_state_of_every_job(env):
    """The shape of a chore of the app, so the panel shows them the same way."""
    from ops_dashboard import agent_jobs

    env["job"](enabled=False)
    off = agent_jobs.overview()
    assert off[0]["state"] == "off"
    assert off[0]["agent"] is True
    assert off[0]["enabled"] is False

    agent_jobs.set_enabled("nightly", True)
    rows = agent_jobs.overview()
    assert rows[0]["state"] in ("never", "overdue")
    assert rows[0]["cron"] == "0 3 * * *"
    assert rows[0]["budget_eur"] == 2.0


def test_a_job_that_failed_is_an_error_in_the_panel(env):
    """A failure that is not recorded is a failure that never happened."""
    from ops_dashboard import agent_jobs

    env["job"]()
    agent_jobs.record_run(agent_jobs.get_job("nightly"), status="error",
                          error="the model is in cooldown")
    row = agent_jobs.overview()[0]
    assert row["state"] == "error"
    assert "the model is in cooldown" in row["message"]
    assert row["failures_7d"] == 1


def test_the_switch_of_the_person(env):
    """The switch turns the job on and off, and the panel follows."""
    from ops_dashboard import agent_jobs

    env["job"](enabled=False)
    assert agent_jobs.set_enabled("nightly", True)["enabled"] == 1
    assert agent_jobs.get_job("nightly")["enabled"] == 1
    assert agent_jobs.set_enabled("nightly", False)["enabled"] == 0
    assert agent_jobs.set_enabled("nightly", True) is not None
    assert agent_jobs.set_enabled("nope", True) is None


def test_a_job_of_the_agent_is_not_a_job_that_is_failing(env):
    """The counts of the panel: a job the person turned off is not an alarm."""
    from ops_dashboard import system_jobs

    env["job"](enabled=False)
    counts = system_jobs.overview()["counts"]
    assert counts.get("off", 0) == 0


# ── the routes ──────────────────────────────────────────────────────────────

class _FakeHandler:
    """A handler that only records what it was told to answer."""

    def __init__(self, *, local: bool = True, body: bytes = b"{}"):
        self.local = local
        self.sent: tuple = ()
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = __import__("io").BytesIO(body)

    def _is_local(self) -> bool:
        return self.local

    def _send(self, status, body, content_type="text/html", headers=None):
        self.sent = (status, body, content_type)

    def json(self):
        return json.loads(self.sent[1])


def _post(handler, fn, body: dict, **path):
    """Call a route with a body, the way the router does (the path of the
    route arrives as a keyword)."""
    handler.rfile = __import__("io").BytesIO(json.dumps(body).encode())
    handler.headers = {"Content-Length": str(len(handler.rfile.getvalue()))}
    fn(handler, **path)
    return handler.json()


def test_the_routes_of_the_jobs_of_the_agent_are_registered():
    """The group of the jobs answers on the shared registry."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = set(router.registered())
    for method, path in (("GET", "/api/agent-jobs"),
                         ("POST", "/api/agent-jobs"),
                         ("POST", "/api/agent-jobs/budget"),
                         ("POST", "/api/agent-jobs/<name>/toggle"),
                         ("POST", "/api/agent-jobs/<name>/run")):
        assert (method, path) in registered, (method, path)


def test_the_jobs_of_the_agent_are_listed(env):
    """GET /api/agent-jobs — the jobs, the budget of the app and what it spent."""
    from ops_dashboard import routes_jobs

    env["job"]()
    handler = _FakeHandler()
    routes_jobs.agent_jobs_get(handler)
    status, body, _ = handler.sent
    assert status == 200
    data = json.loads(body)
    assert data["ok"] is True
    assert data["items"][0]["name"] == "nightly"
    assert data["app_budget_cents"] == 0
    assert "openai" in data["providers"]
    assert data["repos"]


def test_a_job_of_the_agent_is_created_off(env):
    """POST /api/agent-jobs — a job that is created is off: the person turns
    it on when they want it to run."""
    from ops_dashboard import routes_jobs

    handler = _FakeHandler()
    data = _post(handler, routes_jobs.agent_jobs_create, {
        "name": "evals", "cron": "0 4 * * *", "task_title": "fix the evals",
        "task_prompt": "the evals go from 48/48 to 52/52",
        "metric": "the evals go from 48/48 to 52/52",
        "repo_path": str(env["repo"]), "budget_cost_cents": 100,
    })
    assert data["ok"] is True
    assert data["job"]["enabled"] == 0
    assert data["job"]["name"] == "evals"


def test_a_job_without_a_name_is_not_created(env):
    """The corners: a body that is not a job is a 400, not a 500."""
    from ops_dashboard import routes_jobs

    handler = _FakeHandler()
    _post(handler, routes_jobs.agent_jobs_create, {"cron": "0 4 * * *"})
    assert handler.sent[0] == 400


def test_a_cron_that_is_not_a_cron_is_not_accepted(env):
    from ops_dashboard import routes_jobs

    handler = _FakeHandler()
    _post(handler, routes_jobs.agent_jobs_create, {"name": "x", "cron": "every day"})
    assert handler.sent[0] == 400


def test_a_job_of_a_repository_that_is_not_marked_is_refused(env):
    """A repository that is not marked cannot open a session: the job would
    fail every time it runs, and the panel would say so every time."""
    from ops_dashboard import routes_jobs

    handler = _FakeHandler()
    _post(handler, routes_jobs.agent_jobs_create, {
        "name": "x", "cron": "0 4 * * *", "repo_path": "/tmp/not-marked",
        "budget_cost_cents": 100})
    assert handler.sent[0] == 400


def test_the_switch_through_the_route(env):
    """POST /api/agent-jobs/<name>/toggle — the answer says the state after."""
    from ops_dashboard import routes_jobs

    env["job"](enabled=False)
    handler = _FakeHandler()
    data = _post(handler, routes_jobs.agent_jobs_toggle, {"enabled": True}, name="nightly")
    assert data["ok"] is True
    assert data["job"]["enabled"] == 1


def test_a_job_that_does_not_exist_is_a_404(env):
    from ops_dashboard import routes_jobs

    handler = _FakeHandler()
    _post(handler, routes_jobs.agent_jobs_toggle, {"enabled": True}, name="nope")
    assert handler.sent[0] == 404


def test_the_jobs_of_the_agent_are_local_only(env):
    """The gate of the group: running a job spends money on this machine."""
    from ops_dashboard import routes_jobs

    handler = _FakeHandler(local=False)
    routes_jobs.agent_jobs_get(handler)
    assert handler.sent[0] == 403


def test_the_budget_of_the_app_is_set_through_the_route(env):
    """POST /api/agent-jobs/budget — the cap for the work that happens
    without the person."""
    from ops_dashboard import routes_jobs

    handler = _FakeHandler()
    data = _post(handler, routes_jobs.agent_jobs_budget, {"cents": 250})
    assert data["ok"] is True
    assert data["app_budget_cents"] == 250

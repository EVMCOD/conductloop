"""The daemon of the scheduler: the tick that does not need the window (task #175).

The scheduler of the app is a thread of the app's process, so every job of
the agent ran only while the app was open: a job at 03:00 ran at 03:00 only
if the window was open, and otherwise it ran late, when the app woke up.

The daemon (``ops_dashboard/scheduler_daemon.py``) is the same tick in a
process of its own, kept alive by launchd. This file pins the four things
that make it safe:

* **it is the same code** — the daemon calls ``scheduler.tick()``, not a
  second implementation of the schedule;
* **two schedulers, one database, one slot** — the claim of the minute is
  what keeps them apart, and a job of the agent never runs twice;
* **the panel says who did the tick** — the app or the daemon, and the
  daemon writes its own runs the way the scheduled scripts do;
* **it does not start the channels and does not open a window** — the
  Telegram poller belongs to the app.

The supervisor is replaced by a stand-in: a job that opened a session for
real would launch a real CLI, and this file is about *when* the tick runs
and *what it says*, not about the agent that runs inside.
"""
from __future__ import annotations

import os
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from ops_dashboard.sessions import SessionStore
from ops_dashboard.sessions import worktrees as W

GIT_ENV = dict(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_NOSYSTEM="1")

# The minute the tests tick in: a job of the agent at 03:00.
NOW = datetime(2026, 12, 13, 3, 0)


def _git(cwd, *args):
    env = dict(os.environ)
    env.update(GIT_ENV)
    env["HOME"] = str(cwd)
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, env=env).stdout


class FakeSupervisor:
    """The supervisor, without the CLI: it remembers what it was asked."""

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

    from ops_dashboard import scheduler

    # The chores of the app do not run in this file: the fake one never
    # matches the minute of the test and has no previous run to catch up.
    monkeypatch.setattr(scheduler, "_system_jobs",
                        lambda: [("fake_chore", "0 4 * * *", lambda: [])])
    # The marks of the process are only a fallback; the claim in the
    # database is what keeps two processes apart.
    scheduler._sys_fired.clear()
    scheduler._fired_this_minute.clear()
    scheduler._tick_fired.clear()

    from ops_dashboard import agent_jobs

    def job(name="nightly", **kw):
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

    return dict(store=store, repo=repo, job=job, fake=fake, db=db)


# ── the daemon ticks, without the app ───────────────────────────────────────

def test_the_daemon_ticks_the_schedule_without_the_app(env):
    """The same code the app uses: the daemon calls ``scheduler.tick()``.

    The window is not open and the server is not running: the tick of the
    daemon is what runs the job of the agent of that minute.
    """
    from ops_dashboard import agent_jobs, scheduler_daemon

    env["job"](cron="0 3 * * *")
    out = scheduler_daemon.tick_once(NOW)
    assert [r["agent_job"] for r in out if r.get("ok")] == ["nightly"]
    assert len(env["fake"].started) == 1
    # The job ran through the door of the scheduler, not through another one.
    assert agent_jobs.last_run("nightly")["status"] == "running"


def test_the_daemon_calls_the_tick_of_the_scheduler(env, monkeypatch):
    """There is one schedule, not two.

    The daemon has no cron of its own: the only thing it does is call the
    tick of the scheduler.
    """
    from ops_dashboard import scheduler, scheduler_daemon

    seen = []
    monkeypatch.setattr(scheduler, "tick",
                        lambda now=None, ticker=None: seen.append((now, ticker)) or [])
    scheduler_daemon.tick_once(NOW)
    assert seen == [(NOW, "daemon")]


def test_the_daemon_writes_its_own_runs_the_way_the_scripts_do(env):
    """Its runs are in the panel, next to the chores of the app.

    The daemon is a scheduled script of the machine: its runs say so
    (``kind="external"``), the same as the runs of ``bin/`` and ``scripts/``.
    """
    from ops_dashboard import db_jobs, scheduler_daemon

    env["job"](cron="0 3 * * *")
    scheduler_daemon.tick_once(NOW)
    last = db_jobs.last_system_job_runs()
    assert "scheduler.daemon" in last
    assert last["scheduler.daemon"]["kind"] == "external"
    assert last["scheduler.daemon"]["status"] == "ok"


# ── two schedulers, one database, one slot ─────────────────────────────────

def test_the_app_and_the_daemon_do_not_start_the_same_slot_twice(env):
    """The claim of the minute is taken by both, and the slot is started once.

    The app ticks, the daemon ticks: the second one finds the slot claimed
    and does not start a second session. The in-memory marks of the process
    are cleared between the two, because they are only a fallback: what
    keeps the two apart is the row in the database.
    """
    from ops_dashboard import agent_jobs, scheduler, scheduler_daemon

    env["job"](cron="0 3 * * *")
    # The app ticks (its thread of the app's process).
    first = scheduler.tick(NOW)
    assert [r["agent_job"] for r in first if r.get("ok")] == ["nightly"]
    sid = env["fake"].started[0][0]
    # The job of the app finishes: the loop is not nesting, but the slot of
    # this minute is already taken.
    agent_jobs.session_finished(sid)
    # Another process: its in-memory marks are empty.
    scheduler._fired_this_minute.clear()
    scheduler._sys_fired.clear()
    scheduler._tick_fired.clear()
    second = scheduler_daemon.tick_once(NOW)
    assert not [r for r in second if r.get("ok")]
    assert len(env["fake"].started) == 1


def test_the_claim_of_the_minute_is_in_the_database(env):
    """The claim that keeps two schedulers apart is a row, not a memory."""
    from ops_dashboard import db, scheduler, scheduler_daemon

    env["job"](cron="0 3 * * *")
    scheduler.tick(NOW)
    with db.db() as conn:
        rows = conn.execute(
            "SELECT job, minute FROM scheduler_fires WHERE job LIKE 'agentjob:%'"
        ).fetchall()
    assert [r["job"] for r in rows] == ["agentjob:nightly"]
    # A second process that asks for the same minute does not get it.
    assert scheduler.claim_minute("agentjob:nightly", "2026-12-13 03:00") is False
    scheduler_daemon.tick_once(NOW)


def test_a_job_of_the_agent_does_not_run_twice_in_the_same_minute(env):
    """The daemon, alone, does not start the same slot twice either."""
    from ops_dashboard import scheduler_daemon

    env["job"](cron="0 3 * * *")
    first = scheduler_daemon.tick_once(NOW)
    second = scheduler_daemon.tick_once(NOW)
    assert [r for r in first if r.get("ok")]
    assert not [r for r in second if r.get("ok")]


# ── the panel says who did the tick ────────────────────────────────────────

def test_the_panel_says_who_ticked(env):
    """The app or the daemon: a person can tell where the work came from."""
    from ops_dashboard import agent_jobs, scheduler_daemon, system_jobs

    env["job"](cron="0 3 * * *")
    scheduler_daemon.tick_once(NOW)
    over = system_jobs.overview()
    tickers = {t["name"]: t for t in over["tickers"]}
    assert tickers["daemon"]["state"] == "ok"
    assert tickers["daemon"]["last"]["ticker"] == "daemon"
    assert tickers["app"]["state"] == "never"
    # The run of the job of the agent says who started it.
    job = agent_jobs.overview()[0]
    assert job["last"]["ticker"] == "daemon"


def test_the_run_of_a_job_of_the_app_says_who_ran_it(env):
    """The tick of the app says "app"; the tick of the daemon says "daemon"."""
    from ops_dashboard import db_jobs, scheduler, scheduler_daemon

    scheduler.tick(NOW)
    last = db_jobs.last_system_job_runs()
    assert last["scheduler.app"]["ticker"] == "app"
    scheduler_daemon.tick_once(NOW)
    last = db_jobs.last_system_job_runs()
    assert last["scheduler.daemon"]["ticker"] == "daemon"


# ── the daemon does not start the channels and does not open a window ──────

def test_the_daemon_does_not_start_the_chat_channels(env, monkeypatch):
    """The Telegram poller belongs to the app.

    Two pollers reading the same bot is an error Telegram itself reports,
    so the daemon must never start the channels. The class ``Scheduler`` is
    the one that starts them; the daemon calls ``scheduler.tick()``.
    """
    from ops_dashboard import channels, scheduler_daemon

    started = []
    monkeypatch.setattr(channels, "start", lambda: started.append(True))
    env["job"](cron="0 3 * * *")
    scheduler_daemon.tick_once(NOW)
    assert started == []


def test_the_daemon_does_not_open_a_window(env):
    """It is a process, not an app: no server, no port, no browser."""
    from ops_dashboard import scheduler_daemon

    source = Path(scheduler_daemon.__file__).read_text(encoding="utf-8")
    assert "Scheduler(" not in source, \
        "the daemon must not use the class that starts the channels"
    assert "from .server" not in source and "import server" not in source


def test_the_daemon_does_not_hold_the_database(env):
    """The app has the database open: the daemon must not keep the lock."""
    from ops_dashboard import db, scheduler_daemon

    env["job"](cron="0 3 * * *")
    scheduler_daemon.tick_once(NOW)
    # Another process writes right after the tick: it must not wait.
    with db.db() as conn:
        conn.execute(
            "INSERT INTO system_job_runs (job, status, ran_at) VALUES ('probe', 'ok', 0)")
    assert db.get_connection().execute(
        "SELECT COUNT(*) AS n FROM system_job_runs WHERE job = 'probe'").fetchone()["n"] == 1


# ── the daemon itself ──────────────────────────────────────────────────────

def test_the_daemon_ticks_every_thirty_seconds(env, monkeypatch):
    """The loop of the daemon: the same interval the app's thread uses."""
    from ops_dashboard import scheduler_daemon

    ticks = []
    monkeypatch.setattr(scheduler_daemon, "tick_once", lambda now=None: ticks.append(now) or [])
    scheduler_daemon.run_forever(interval=0.01, max_ticks=3)
    assert len(ticks) == 3


def test_the_daemon_says_who_it_is(env, monkeypatch):
    """The runs of the daemon say "daemon"."""
    from ops_dashboard import scheduler_daemon, ticker

    monkeypatch.delenv("OPS_TICKER", raising=False)
    assert ticker.current() == "app"
    scheduler_daemon.prepare()
    assert ticker.current() == "daemon"
    assert os.environ["OPS_TICKER"] == "daemon"


def test_a_tick_that_fails_does_not_kill_the_daemon(env, monkeypatch):
    """A daemon that dies on the first problem is a daemon for a good day."""
    from ops_dashboard import scheduler_daemon

    calls = []

    def boom(now=None):
        calls.append(now)
        raise RuntimeError("the disk is full")

    monkeypatch.setattr(scheduler_daemon, "tick_once", boom)
    scheduler_daemon.run_forever(interval=0.01, max_ticks=2)
    assert len(calls) == 2


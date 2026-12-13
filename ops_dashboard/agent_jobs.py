"""The jobs of the agent: work that runs on a schedule, without the person.

The scheduler of the app runs seven jobs (``ops_dashboard/scheduler.py``):
the backup, the maintenance of the learning, the briefing, the export to the
vault, the poll of the analytics, the index of the library and the daily
note. Every one of them is a chore of the app: **none of them launches the
work of an agent**. Every session of the loop waits for the director to
launch it, and the loop stops when the person is not there.

This module is the other half. A job of the agent says **what it runs** (a
task of the queue, or a task it carries itself) and **when** (a cron). When
its slot comes the job opens a session the same way the director does
(``routes_sessions.open_code_session`` and the supervisor), and the rules of
the loop apply to it:

* the task declares the number of the product it moves;
* the gate decides whether the session goes on (``sessions/gate.py``);
* the budget caps it (``sessions/limits.py``).

Three things make a job of the agent different from a chore of the app, and
they are the whole point of this module:

* **it costs money.** A job needs the price of its model and a budget, and
  it does not start when the budget of the app is spent. A job with no price
  or no budget does not start at all, and the panel says why.
* **it is recovered.** A job that missed its slot (the Mac was asleep) runs
  when the app wakes, like the chores do. A job of the agent that never ran
  is worse than one that ran late, because the person was told it would
  happen.
* **the person can turn it off**, and the switch is visible in the panel of
  the jobs, next to the chores of the app.

The loop never nests: a job starts a session, and that session never starts
a job. While a job of the agent is running, no other one starts
(``busy()``), so the loop of the sessions can never start a job that starts
a session that starts a job.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from datetime import datetime
from typing import Any

from . import loop_budget
from . import ticker as ticker_module

log = logging.getLogger("conductloop.agent_jobs")

# The setting that holds the budget of the app for the jobs of the agent.
APP_BUDGET_KEY = "daily_budget_cents"

# The kinds of task a job can run.
TASK_KINDS = ("named", "queue")

# How many runs of each job are kept. The history tells a broken job from a
# job that broke once; it does not need to be a log forever.
KEEP_PER_JOB = 30

# The reasons a job does not start. The panel shows them as they are.
NO_BUDGET = "the job has no budget"
NO_PRICE = "the model of the job has no price"
# The cap of the app is the cap of the day, and it is one account for the
# whole loop (task #179): the same words the loop waits with.
APP_BUDGET_SPENT = loop_budget.SPENT
NO_TASK = "there is no task to run"
NO_METRIC = "the task names no number of the product"
OFF = "the job is off"

# The jobs that are being started right now, and the sessions they opened.
# The set is what keeps the loop from nesting: while a job of the agent is
# running, no other one starts.
_lock = threading.Lock()
_starting: set[str] = set()
_sessions: set[int] = set()


# ── the store ────────────────────────────────────────────────────────────────

def _db():
    """The database module (imported late: db.py re-exports this module)."""
    from . import db

    return db


def _store():
    """The store of the sessions (the same tables the loop uses)."""
    from .sessions.store import SessionStore

    return SessionStore()


def _now() -> int:
    return int(time.time())


def list_jobs(*, enabled_only: bool = False) -> list[dict]:
    """Every job of the agent, by name."""
    sql = "SELECT * FROM agent_jobs"
    if enabled_only:
        sql += " WHERE enabled = 1"
    sql += " ORDER BY name"
    with _db().db() as conn:
        rows = conn.execute(sql).fetchall()
    return [dict(r) for r in rows]


def get_job(name: str) -> dict | None:
    """One job of the agent, by name."""
    with _db().db() as conn:
        row = conn.execute("SELECT * FROM agent_jobs WHERE name = ?",
                           (str(name or ""),)).fetchone()
    return dict(row) if row is not None else None


def save_job(*, name: str, cron: str, task_kind: str = "named", task_title: str = "",
             task_prompt: str = "", metric: str | None = None, repo_path: str = "",
             base_ref: str = "main", provider: str = "", model: str = "",
             budget_cost_cents: int = 0, max_iterations: int = 60,
             enabled: bool = False) -> dict:
    """Create a job of the agent, or change the one that has that name.

    The name is the key the person sees in the panel and the one the switch
    uses. A job that is created is off: the person turns it on when they
    want it to run (and the panel says so).
    """
    from .sessions import limits

    clean = str(name or "").strip()
    if not clean:
        raise ValueError("the job needs a name")
    if len(clean) > 60:
        raise ValueError("the name of the job is too long")
    kind = str(task_kind or "named").strip().lower()
    if kind not in TASK_KINDS:
        raise ValueError("a job runs a task of the queue or a task of its own")
    spec = str(cron or "").strip()
    if len(spec.split()) != 5:
        raise ValueError("the schedule of the job is not a cron expression")
    budget = int(budget_cost_cents or 0)
    if budget < 0:
        raise ValueError("the budget of the job cannot be negative")
    limits.validate_iterations(int(max_iterations or 60), None)
    now = _now()
    with _db().db() as conn:
        row = conn.execute("SELECT id FROM agent_jobs WHERE name = ?", (clean,)).fetchone()
        if row is None:
            cur = conn.execute(
                "INSERT INTO agent_jobs (name, enabled, cron, task_kind, task_title, "
                "task_prompt, metric, repo_path, base_ref, provider, model, "
                "budget_cost_cents, max_iterations, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (clean, 1 if enabled else 0, spec, kind, task_title or None,
                 task_prompt or None, (metric or None), repo_path or "",
                 base_ref or "main", provider or "", model or "", budget,
                 int(max_iterations or 60), now, now))
            job_id = int(cur.lastrowid or 0)
        else:
            job_id = int(row["id"])
            conn.execute(
                "UPDATE agent_jobs SET enabled = ?, cron = ?, task_kind = ?, task_title = ?, "
                "task_prompt = ?, metric = ?, repo_path = ?, base_ref = ?, provider = ?, "
                "model = ?, budget_cost_cents = ?, max_iterations = ?, updated_at = ? "
                "WHERE id = ?",
                (1 if enabled else 0, spec, kind, task_title or None, task_prompt or None,
                 (metric or None), repo_path or "", base_ref or "main", provider or "",
                 model or "", budget, int(max_iterations or 60), now, job_id))
    return get_job(clean) or {}


def set_enabled(name: str, enabled: bool) -> dict | None:
    """Turn a job of the agent on or off. The switch of the person.

    A job that is off never starts, and the panel shows it as off.
    """
    with _db().db() as conn:
        cur = conn.execute("UPDATE agent_jobs SET enabled = ?, updated_at = ? WHERE name = ?",
                           (1 if enabled else 0, _now(), str(name or "")))
        if cur.rowcount == 0:
            return None
    return get_job(name)


def delete_job(name: str) -> bool:
    """Forget a job of the agent (its runs go with it)."""
    with _db().db() as conn:
        cur = conn.execute("DELETE FROM agent_jobs WHERE name = ?", (str(name or ""),))
        return bool(cur.rowcount)


# ── the budget of the app ────────────────────────────────────────────────────

def _setting(key: str, default: str = "") -> str:
    with _db().db() as conn:
        row = conn.execute("SELECT value FROM agent_job_settings WHERE key = ?",
                           (str(key),)).fetchone()
    return str(row["value"]) if row is not None else default


def _set_setting(key: str, value: str) -> None:
    with _db().db() as conn:
        conn.execute(
            "INSERT INTO agent_job_settings (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
            "updated_at = excluded.updated_at",
            (str(key), str(value), _now()))


def app_budget_cents() -> int:
    """The budget of the app for the jobs of the agent, in cents.

    Zero means no cap: the jobs are bounded by their own budget only. It is
    the cap the person gave the app for work that happens without them, and
    a job does not start when it is spent.
    """
    try:
        return max(0, int(float(_setting(APP_BUDGET_KEY, "0") or 0)))
    except (TypeError, ValueError):
        return 0


def set_app_budget_cents(cents: int) -> int:
    """Set the budget of the app for the jobs of the agent."""
    value = max(0, int(cents or 0))
    _set_setting(APP_BUDGET_KEY, str(value))
    return value


def spent_since(since: int) -> float:
    """What the jobs of the agent have spent since a moment, in cents.

    This is the money of the **runs** alone. The money of the loop is one
    account (task #179): the sessions of the day and the runs of the agent
    of the day. That number is ``loop_budget.spent_cents()``.
    """
    with _db().db() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(cost_cents), 0) AS cents FROM agent_job_runs "
            "WHERE started = 1 AND ran_at >= ?", (int(since),)).fetchone()
    return float(row["cents"] if row else 0.0)


def spent_without_session_since(since: int) -> float:
    """What the runs of the agent that never opened a session have spent.

    A run of the agent with a session is the money of that session: it is
    not counted twice. This is the money of the runs that spent something
    without a session of their own.
    """
    with _db().db() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(cost_cents), 0) AS cents FROM agent_job_runs "
            "WHERE started = 1 AND ran_at >= ? AND session_id IS NULL",
            (int(since),)).fetchone()
    return float(row["cents"] if row else 0.0)


def spent_today(now: int | None = None) -> float:
    """What the loop has spent since midnight, in cents.

    It is the **same money** for every part of the loop (task #179): the
    sessions of the day and the runs of the agent of the day. The cap of
    the app is one account, not two: what the sessions spent is what the
    jobs of the agent have left.
    """
    from . import loop_budget

    return loop_budget.spent_cents(now)


# ── the runs ─────────────────────────────────────────────────────────────────

def record_run(job: dict, *, status: str, kind: str = "scheduled", error: str | None = None,
               session_id: int | None = None, task_id: int | None = None,
               metric: str | None = None, summary: str | None = None,
               cost_cents: float = 0.0, duration_ms: int | None = None,
               started: bool = False, ticker: str | None = None) -> int:
    """Write down the run of a job of the agent.

    A run that leaves no trace is a run nobody can see: the panel shows the
    last run of every job, and a failure that is not recorded is a failure
    that never happened.

    ``ticker`` says **who started it**: the thread of the app or the
    daemon that launchd keeps alive (task #175). Two processes can tick the
    same database, and a person has to be able to tell where the work came
    from: a job that ran at 03:00 was run by the daemon, not by an app that
    was closed.
    """
    who = ticker if ticker is not None else ticker_module.current()
    with _db().db() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO agent_job_runs (job_id, job_name, status, error, kind, session_id, "
                "task_id, metric, summary, cost_cents, duration_ms, started, ran_at, ticker) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (int(job.get("id") or 0), str(job.get("name") or ""), str(status), error, kind,
                 session_id, task_id, metric, summary, float(cost_cents or 0.0), duration_ms,
                 1 if started else 0, _now(), who))
        except sqlite3.OperationalError as e:
            # A database that has not been migrated yet: the run is written
            # without the name of the ticker, not lost.
            if "ticker" not in str(e):
                raise
            cur = conn.execute(
                "INSERT INTO agent_job_runs (job_id, job_name, status, error, kind, session_id, "
                "task_id, metric, summary, cost_cents, duration_ms, started, ran_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (int(job.get("id") or 0), str(job.get("name") or ""), str(status), error, kind,
                 session_id, task_id, metric, summary, float(cost_cents or 0.0), duration_ms,
                 1 if started else 0, _now()))
        run_id = int(cur.lastrowid or 0)
        conn.execute(
            "DELETE FROM agent_job_runs WHERE job_id = ? AND id NOT IN ("
            "  SELECT id FROM (SELECT id, ROW_NUMBER() OVER (PARTITION BY job_id "
            "  ORDER BY ran_at DESC, id DESC) AS n FROM agent_job_runs WHERE job_id = ?)"
            "  WHERE n <= ?)", (int(job.get("id") or 0), int(job.get("id") or 0), KEEP_PER_JOB))
    return run_id


def last_run(name: str) -> dict | None:
    """The last run of a job, whatever its outcome."""
    with _db().db() as conn:
        row = conn.execute("SELECT * FROM agent_job_runs WHERE job_name = ? "
                           "ORDER BY ran_at DESC, id DESC LIMIT 1", (str(name or ""),)).fetchone()
    return dict(row) if row is not None else None


def runs(name: str | None = None, *, limit: int = 20) -> list[dict]:
    """The runs of a job (or of all of them), newest first."""
    sql = "SELECT * FROM agent_job_runs"
    params: list[Any] = []
    if name:
        sql += " WHERE job_name = ?"
        params.append(str(name))
    sql += " ORDER BY ran_at DESC, id DESC LIMIT ?"
    params.append(int(limit))
    with _db().db() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def _run_of_session(session_id: int) -> dict | None:
    """The run of the job that opened this session."""
    with _db().db() as conn:
        row = conn.execute("SELECT * FROM agent_job_runs WHERE session_id = ? "
                           "ORDER BY id DESC LIMIT 1", (int(session_id),)).fetchone()
    return dict(row) if row is not None else None


# ── what a session moved ────────────────────────────────────────────────────

def _moved_text(payload: dict) -> str:
    """What the gate said the run moved, in one line.

    The event of the gate (``run.measured``) carries the three measurements
    and their evidence. The panel and the timeline want one line of it.
    """
    if not payload:
        return ""
    parts: list[str] = []
    if payload.get("advanced"):
        by = payload.get("advanced_by") or 0
        parts.append("the branch advanced (" + str(by) + " commit(s) in the cycle)")
    else:
        parts.append("the branch did not advance")
    integrates = payload.get("integrates")
    if integrates is True:
        parts.append("the dry-merge is clean")
    elif integrates is False:
        conflicts = payload.get("conflicts") or []
        names = ", ".join(str(c) for c in conflicts[:5]) or "(the files are not named)"
        parts.append("the dry-merge conflicts in " + names)
    evals = payload.get("evals")
    if evals is True:
        score = payload.get("evals_score")
        if isinstance(score, (int, float)):
            parts.append("the evals of the repository hold (" + format(score, "g") + ")")
        else:
            parts.append("the evals of the repository hold")
    elif evals is False:
        parts.append("the evals of the repository are red")
    return "; ".join(parts)


def _last_measurement(session_id: int) -> dict:
    """The last measurement of the gate in this session."""
    from .sessions import gate

    try:
        events = _store().list_events(int(session_id), limit=400)
    except Exception:
        return {}
    for ev in reversed(events or []):
        if ev.get("kind") != gate.EVENT:
            continue
        payload = ev.get("payload")
        if isinstance(payload, dict):
            return payload
        try:
            data = json.loads(payload or "{}")
        except (TypeError, ValueError):
            data = {}
        return data if isinstance(data, dict) else {}
    return {}


def session_finished(session_id: int) -> None:
    """The session of a job ended: write down what it moved and what it cost.

    The timeline of the session says which job ran it (``job.started``) and
    what it moved and what it cost (``job.finished``). The run of the job in
    the panel says the same thing.
    """
    run = _run_of_session(int(session_id))
    if run is None:
        return
    store = _store()
    session = store.get_session(int(session_id)) or {}
    metric = run.get("metric")
    payload = _last_measurement(int(session_id))
    moved = _moved_text(payload)
    cost = float(session.get("cost_cents_est") or 0.0)
    status = str(session.get("status") or "")
    ok = status in ("idle", "closed")
    error = None
    if not ok:
        error = session.get("last_error") or ("the session ended " + status)
    summary = moved or (str(run.get("summary") or "") or None)
    duration = None
    if run.get("ran_at"):
        duration = int((_now() - int(run["ran_at"])) * 1000)
    with _db().db() as conn:
        conn.execute(
            "UPDATE agent_job_runs SET status = ?, error = ?, summary = ?, cost_cents = ?, "
            "duration_ms = ?, finished_at = ? WHERE id = ?",
            ("ok" if ok else "error", error, summary, cost, duration, _now(),
             int(run["id"])))
    try:
        store.record_event(int(session_id), "job.finished", dict(
            job=run.get("job_name"),
            metric=metric,
            moved=moved,
            commits=payload.get("commits"),
            advanced=payload.get("advanced"),
            red=payload.get("red"),
            cost_cents=cost,
            status="ok" if ok else "error",
            error=error,
        ), task_id=run.get("task_id"))
    except Exception:
        log.warning("could not write the end of the job %s in the timeline",
                    run.get("job_name"), exc_info=True)
    with _lock:
        _sessions.discard(int(session_id))


# ── the rules of the money ───────────────────────────────────────────────────

def _flat_rate(provider: str) -> bool:
    from .sessions import providers

    try:
        return bool(providers.flat_rate(provider))
    except Exception:
        return False


def _money_reason(job: dict) -> str:
    """Why a job of the agent must not start, or an empty string.

    A job that launches an agent costs money: it needs a budget of its own
    and the price of its model, and it does not start when the budget of the
    app is spent. A job with no price or no budget does not start at all.

    The budget of the app is the cap of the day and it is **one account for
    the whole loop** (task #179): what the sessions of the day spent is
    what this job has left.
    """
    budget = int(job.get("budget_cost_cents") or 0)
    if budget <= 0:
        return NO_BUDGET
    provider = str(job.get("provider") or "")
    model = str(job.get("model") or "")
    if not provider or not model:
        return NO_PRICE
    if not _flat_rate(provider):
        try:
            price = _store().model_price(provider, model)
        except Exception:
            price = None
        if price is None:
            return NO_PRICE
    cap = app_budget_cents()
    if cap > 0:
        spent = spent_today()
        if spent >= cap or spent + budget > cap:
            return APP_BUDGET_SPENT
    return ""


# ── the task of a job ────────────────────────────────────────────────────────

def _metric_of(job: dict, task: dict | None) -> str | None:
    """The number of the product the task moves.

    The rule of the loop: a task that names no number is not started. For a
    job of the agent the number comes from the task itself, or from the job
    (a job that carries its own task says what it moves).
    """
    from .sessions import objective

    if task is not None:
        found = objective.from_task(task)
        if found:
            return found
    declared = str(job.get("metric") or "").strip()
    if declared:
        return objective.extract(declared) or declared
    for text in (str(job.get("task_title") or ""), str(job.get("task_prompt") or "")):
        found = objective.extract(text)
        if found:
            return found
    return None


def _next_task_of_the_queue() -> dict | None:
    """The next task of the queue that names a number of the product.

    A task that names none is not work for a job: the session would ask the
    person for the number, and a job exists to work without them.
    """
    from .sessions import objective

    try:
        tasks = _store().list_tasks(status="queued", limit=200)
    except Exception:
        log.warning("the queue of the tasks could not be read", exc_info=True)
        return None
    for task in tasks or []:
        if task.get("assigned_session_id") or task.get("owner_session_id"):
            continue
        if not objective.from_task(task):
            continue
        return task
    return None


def _task_of(job: dict) -> tuple[dict | None, str]:
    """The task a job runs, and the reason when it has none.

    A job of the queue takes the next task that names a number; a job that
    carries its own task runs that one.
    """
    kind = str(job.get("task_kind") or "named")
    if kind == "queue":
        task = _next_task_of_the_queue()
        if task is None:
            return None, NO_TASK
        return task, ""
    title = str(job.get("task_title") or "").strip()
    prompt = str(job.get("task_prompt") or "").strip()
    if not title and not prompt:
        return None, NO_TASK
    return dict(id=None, title=title or "Task of the job", prompt=prompt,
                metric=job.get("metric")), ""


# ── the session of a job ─────────────────────────────────────────────────────

def _open_session(job: dict, task: dict, *, metric: str) -> tuple[int | None, str]:
    """Open the session of a job and start it, the way the director does.

    The same door the chat uses (``routes_sessions.open_code_session`` and
    the supervisor): the same checks, the same worktree, the same branch,
    the same rules of the loop.
    """
    from . import routes_sessions as rs

    store = _store()
    provider = str(job.get("provider") or "")
    model = str(job.get("model") or "")
    repo_path = str(job.get("repo_path") or "")
    base_ref = str(job.get("base_ref") or "main")
    name = "job: " + str(job.get("name"))
    try:
        sid = rs.open_code_session(
            name=name, role="engineer", provider=provider, model=model,
            repo_path=repo_path, base_ref=base_ref,
            budget_cost_cents=int(job.get("budget_cost_cents") or 0),
            max_iterations=int(job.get("max_iterations") or 60))
    except Exception as e:
        return None, "the session could not be opened: " + str(e)[:200]
    # The task of the job: the number it moves goes with it.
    if task.get("id"):
        tid = int(task["id"])
        try:
            store.assign_task(tid, sid)
        except Exception:
            log.warning("the task %s could not be assigned to the session %s", tid, sid,
                        exc_info=True)
    else:
        tid = store.enqueue_task(title=str(task.get("title") or "Task of the job"),
                                 prompt=str(task.get("prompt") or ""),
                                 assigned_session_id=sid, created_by="job", metric=metric)
    # The timeline says which job ran this session, and what it moves.
    store.record_event(sid, "job.started", dict(
        job=str(job.get("name") or ""),
        cron=str(job.get("cron") or ""),
        metric=metric,
        task_id=tid,
        provider=provider,
        model=model,
        budget_cents=int(job.get("budget_cost_cents") or 0),
    ), task_id=tid)
    try:
        rs._preflight_provider(store.get_session(sid) or {})
    except Exception as e:
        store.set_session_status(sid, "waiting_human", last_error=str(e)[:300])
        return sid, "the session cannot run: " + str(e)[:200]
    # The cap of the day: the session starts only if it fits in what is
    # left of the cap of the app. When it does not, it waits: the reason is
    # in its timeline, its task stays in the queue and the work in its
    # worktree is kept (task #179).
    try:
        started, reason = rs.start_or_wait(sid, stop_when_idle=True)
    except Exception as e:
        store.set_session_status(sid, "waiting_human", last_error=str(e)[:300])
        return sid, "the session did not start: " + str(e)[:200]
    if not started:
        return sid, reason
    with _lock:
        _sessions.add(int(sid))
    return sid, ""


# ── running a job ───────────────────────────────────────────────────────────

def busy(ticker: str | None = None) -> bool:
    """Whether a job of the agent is running right now.

    While one runs, no other starts: the loop never nests (a job that starts
    a session that starts a job).

    The question is asked of the whole machine, not of this process: the
    daemon and the app share the database (task #175), and a job that the
    app started is still working when the daemon ticks a minute later.

    ``ticker`` says who is asking: the thread of the app or the daemon.
    Each process knows its own jobs (the sessions it drives are in its
    memory), so it only looks at the runs of the **other** one.
    """
    who = ticker if ticker is not None else ticker_module.current()
    with _lock:
        if _starting:
            return True
        sessions = set(_sessions)
    if sessions:
        try:
            from . import routes_sessions as rs

            live = set(rs.supervisor().running())
        except Exception:
            live = set()
        if live & sessions:
            return True
    return _running_elsewhere(who)


# A run that is older than this is not working any more: the process that
# wrote it is gone (the machine slept, the app was closed). Without this a
# crash would keep the daemon from ever starting a job again.
STALE_RUN_SECONDS = 12 * 3600

# The statuses of a session that is working (or about to): the ones that
# mean the CLI of the session is alive. A session that waits for a human, or
# that is paused, is not working, and the next job may start.
_WORKING_SESSION_STATUSES = ("created", "provisioning", "running")


def _running_elsewhere(who: str) -> bool:
    """Whether a job of the agent is running in another process.

    The in-memory marks of a process say nothing about the other one: the
    daemon cannot see the sessions the app is driving, and the app cannot
    see the ones of the daemon. The database can: the run of the job says
    that it started, who started it, and the session it names says whether
    it is alive.

    The runs of the process that asks are not counted: it knows them (it
    drives those sessions), and a job it started a moment ago must not
    block itself.
    """
    try:
        with _db().db() as conn:
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(agent_job_runs)")}
            if "ticker" in cols:
                rows = conn.execute(
                    "SELECT session_id, ran_at FROM agent_job_runs "
                    "WHERE started = 1 AND status = 'running' AND finished_at IS NULL "
                    "AND (ticker IS NULL OR ticker != ?)", (str(who),)).fetchall()
            else:
                # A database that has not been migrated yet: every run may
                # belong to the other process.
                rows = conn.execute(
                    "SELECT session_id, ran_at FROM agent_job_runs "
                    "WHERE started = 1 AND status = 'running' AND finished_at IS NULL"
                ).fetchall()
    except Exception:
        return False
    if not rows:
        return False
    store = _store()
    now = _now()
    try:
        holders = {int(s["id"]) for s in store.slot_holders()}
    except Exception:
        holders = set()
    for row in rows:
        if now - int(row["ran_at"] or 0) > STALE_RUN_SECONDS:
            continue        # a run left behind by a process that is gone
        sid = row["session_id"]
        if not sid:
            continue
        if holders and int(sid) in holders:
            # The session holds a slot: it is working (or waiting for a
            # human with work in flight), and the job is still running.
            return True
        try:
            session = store.get_session(int(sid)) or {}
        except Exception:
            continue
        if str(session.get("status") or "") in _WORKING_SESSION_STATUSES:
            return True
    return False


def run_job(job: dict, *, kind: str = "scheduled", ticker: str | None = None) -> dict:
    """Run a job of the agent now: open its session and let the loop work.

    The rules of the loop apply to it: the task declares the number it
    moves, the gate decides whether the session goes on, and the budget caps
    it. What the job does not have, it does not start with: no price, no
    budget, no task, no number.

    ``ticker`` says who started it: the thread of the app or the daemon
    that launchd keeps alive (task #175).
    """
    name = str(job.get("name") or "")
    if not int(job.get("enabled") or 0):
        return dict(agent_job=name, ok=False, skipped=True, error=OFF)
    with _lock:
        if name in _starting:
            return dict(agent_job=name, ok=False, skipped=True,
                        error="the job is already starting")
        _starting.add(name)
    try:
        return _run_job_locked(job, kind=kind, ticker=ticker)
    finally:
        with _lock:
            _starting.discard(name)


def _run_job_locked(job: dict, *, kind: str, ticker: str | None = None) -> dict:
    name = str(job.get("name") or "")
    reason = _money_reason(job)
    if reason:
        record_run(job, status="skipped", kind=kind, error=reason, ticker=ticker)
        return dict(agent_job=name, ok=False, error=reason)
    task, why = _task_of(job)
    if task is None:
        record_run(job, status="skipped", kind=kind, error=why or NO_TASK, ticker=ticker)
        return dict(agent_job=name, ok=False, error=why or NO_TASK)
    metric = _metric_of(job, task)
    if not metric:
        record_run(job, status="skipped", kind=kind, error=NO_METRIC, ticker=ticker)
        return dict(agent_job=name, ok=False, error=NO_METRIC)
    started = time.monotonic()
    sid, error = _open_session(job, task, metric=metric)
    duration = int((time.monotonic() - started) * 1000)
    if sid is None:
        record_run(job, status="error", kind=kind, error=error, metric=metric,
                   duration_ms=duration, ticker=ticker)
        return dict(agent_job=name, ok=False, error=error, duration_ms=duration)
    tid = task.get("id")
    if error:
        # The session was opened but it cannot work: the run says so, and the
        # panel shows it next to the chores. A session that waits for the
        # money of the next day is not a failure: it is a wait.
        status = "skipped" if error == APP_BUDGET_SPENT else "error"
        record_run(job, status=status, kind=kind, error=error, session_id=sid,
                   task_id=tid, metric=metric, duration_ms=duration, ticker=ticker)
        return dict(agent_job=name, ok=False, error=error, session_id=sid)
    record_run(job, status="running", kind=kind, session_id=sid, task_id=tid,
               metric=metric, duration_ms=duration, started=True, ticker=ticker)
    return dict(agent_job=name, ok=True, session_id=sid, task_id=tid,
                metric=metric, duration_ms=duration)


# ── the schedule ─────────────────────────────────────────────────────────────

def tick(now: datetime | None = None, *, ticker: str | None = None) -> list[dict]:
    """Run the jobs of the agent whose cron matches this minute.

    The claim of the minute is taken before the job runs, like the chores
    do: two schedulers on one database must not both start a session for the
    same slot.

    ``ticker`` says who is ticking: the thread of the app or the daemon
    that launchd keeps alive (task #175).
    """
    from . import scheduler

    now = now or datetime.now()
    minute_key = now.strftime("%Y-%m-%d %H:%M")
    out: list[dict] = []
    try:
        jobs = list_jobs(enabled_only=True)
    except Exception:
        log.warning("the jobs of the agent could not be read", exc_info=True)
        return out
    for job in jobs:
        spec = str(job.get("cron") or "")
        if not scheduler.cron_matches(spec, now):
            continue
        if not scheduler.claim_minute("agentjob:" + str(job["name"]), minute_key):
            continue
        if busy(ticker):
            log.info("the job %s waits: a job of the agent is already running", job["name"])
            out.append(dict(agent_job=job["name"], ok=False, skipped=True,
                            error="a job of the agent is already running"))
            continue
        log.info("the job of the agent %s runs", job["name"])
        out.append(run_job(job, ticker=ticker))
    return out


def catch_up(now: datetime | None = None, *, limit: int = 1,
             ticker: str | None = None) -> list[dict]:
    """Run the jobs of the agent that missed their slot while the app was away.

    A cron only fires in its own minute: if the Mac was asleep at 03:00,
    the job of that hour simply never happened. The recovery runs it now,
    once, and the panel says it was late.

    **One job per call**, like the chores: the scheduler ticks every thirty
    seconds, and the jobs that piled up are done one at a time.

    **The turn is claimed before the job runs**, so two schedulers on one
    database do not both start a session for the same slot.

    A job of the agent that never ran is caught up too — unlike a chore of
    the app, which waits for its first run: the person was told it would
    happen, and a job that never ran is worse than one that ran late. The
    slot it is caught up for is one that came after the job was created: a
    job does not run for a slot that was before it existed.

    ``ticker`` says who is catching up: the app or the daemon (task #175).
    """
    from . import scheduler

    now = now or datetime.now()
    stamp = int(now.timestamp())
    out: list[dict] = []
    try:
        jobs = list_jobs(enabled_only=True)
    except Exception:
        log.warning("the jobs of the agent could not be read", exc_info=True)
        return out
    for job in jobs:
        if len(out) >= limit:
            break
        spec = str(job.get("cron") or "")
        slot = scheduler.last_slot(spec, stamp)
        if slot is None:
            continue
        if int(slot.timestamp()) < int(job.get("created_at") or 0):
            # The slot is older than the job: there is nothing to catch up.
            continue
        last = last_run(str(job["name"]))
        if last is not None and int(last.get("ran_at") or 0) >= int(slot.timestamp()):
            continue
        slot_key = "catchup:" + str(int(slot.timestamp()))
        if not scheduler.claim_minute("agentjob:" + str(job["name"]), slot_key):
            continue
        if busy(ticker):
            log.info("the job %s waits: a job of the agent is already running", job["name"])
            continue
        log.info("catching up the job of the agent %s: it missed its slot", job["name"])
        out.append(run_job(job, kind="catchup", ticker=ticker))
    return out


# ── the panel ────────────────────────────────────────────────────────────────

def _state_of(job: dict, last: dict | None, now: int) -> str:
    """The state of a job of the agent: off, never, error, overdue or ok."""
    from . import scheduler

    if not int(job.get("enabled") or 0):
        return "off"
    if not last:
        # A job of the agent that never ran is worse than one that ran late:
        # the person was told it would happen. When its slot has passed,
        # the panel says it is late — not "never", which is what a fresh
        # install says.
        slot = scheduler.last_slot(str(job.get("cron") or ""), now)
        if slot is not None and int(slot.timestamp()) > int(job.get("created_at") or 0):
            return "overdue"
        return "never"
    if str(last.get("status")) in ("error", "skipped"):
        return "error"
    ran_at = int(last.get("ran_at") or 0)
    if scheduler.slot_missed(str(job.get("cron") or ""), ran_at, now):
        return "overdue"
    return "ok"


def overview(now: int | None = None) -> list[dict]:
    """Every job of the agent, with its state, what it moved and what it cost.

    The shape is the one of the chores of the app (``system_jobs.overview``),
    so the panel shows them the same way, next to each other.
    """
    now = int(now if now is not None else _now())
    out: list[dict] = []
    try:
        jobs = list_jobs()
    except Exception:
        log.warning("the jobs of the agent could not be read", exc_info=True)
        return out
    for job in jobs:
        name = str(job.get("name") or "")
        last = last_run(name)
        state = _state_of(job, last, now)
        entry = dict(
            name=name,
            label=name,
            cron=str(job.get("cron") or ""),
            state=state,
            agent=True,
            enabled=bool(int(job.get("enabled") or 0)),
            task=_what_it_runs(job),
            metric=job.get("metric") or "",
            provider=job.get("provider") or "",
            model=job.get("model") or "",
            budget_eur=round(int(job.get("budget_cost_cents") or 0) / 100, 2),
            failures_7d=_failures(name),
        )
        if last:
            entry["last"] = dict(
                status=last.get("status"),
                error=last.get("error"),
                duration_ms=last.get("duration_ms"),
                ran_at=last.get("ran_at"),
                kind=last.get("kind") or "scheduled",
                # Who ran it: the thread of the app or the daemon (task #175).
                ticker=last.get("ticker") or "app",
            )
            cost = float(last.get("cost_cents") or 0.0)
            entry["cost_cents"] = cost
            entry["cost_eur"] = round(cost / 100, 2)
            if last.get("summary"):
                entry["did"] = str(last["summary"])
                entry["moved"] = str(last["summary"])
            if last.get("metric"):
                entry["metric"] = last["metric"]
        if state in ("error", "overdue"):
            entry["message"] = _message_of(job, state, (last or {}).get("error"))
        out.append(entry)
    return out


def _failures(name: str, *, since_days: int = 7) -> int:
    since = _now() - int(since_days) * 86400
    with _db().db() as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM agent_job_runs "
                           "WHERE job_name = ? AND status = 'error' AND ran_at >= ?",
                           (str(name), since)).fetchone()
    return int(row["n"] if row else 0)


def _what_it_runs(job: dict) -> str:
    """What the job runs, in one line: the task of the queue or its own."""
    kind = str(job.get("task_kind") or "named")
    if kind == "queue":
        return "the next task of the queue"
    return str(job.get("task_title") or "")


def _message_of(job: dict, state: str, error: str | None) -> str:
    """What happened to the job, for the panel."""
    name = str(job.get("name") or "")
    if state == "overdue":
        return name + " did not run when it should have"
    return (name + " failed: " + (error or "")).strip()

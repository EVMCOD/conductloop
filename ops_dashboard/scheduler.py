"""Agent scheduler: runs in background, fires triggers, wakes agents.

Two trigger types are supported:
  - cron: standard 5-field cron expressions. Matched against current minute.
  - webhook: HTTP-triggered (handled inline in the route, not here).
  - event: future (e.g. url_down, code_todo_done) — TBD.

The scheduler is started by `serve --with-scheduler` and ticks every 30s.
It iterates all enabled triggers, checks if their cron matches the current
minute, and if so wakes the agent with the trigger's prompt.

Each wake:
  1. Logs an `agent_logs` row (action='wake')
  2. Calls brain with the agent's memory + reporting chain as system prompt
  3. Records the response and any artifacts the agent creates
  4. Marks the trigger as fired (last_fired_at, fire_count++)

The arithmetic of a cron expression - does this schedule match this
minute, when was the last time it fired, did the job miss its slot -
lives in ``scheduler_cron.py``: pure functions over a string and a
``datetime``, with no database and no import of the rest of the app.
This module re-exports those names, so every caller that reached for
``scheduler._cron_matches`` (or for ``scheduler.previous_occurrence``,
``scheduler.slot_missed``, ``scheduler.last_slot``, ``scheduler.GRACE``)
keeps working unchanged.

The execution of a built-in job - what its result says about it, and
what is written down about the run - lives in ``scheduler_execution.py``:
the reading of a result is a pure function over a value, and the write
reaches the database through one lazy import. This module re-exports
those names too, so every caller that reached for
``scheduler._problem_in`` (or for ``scheduler._summary_of``,
``scheduler._record_run``, ``scheduler._run_and_record``) keeps working
unchanged.

The jobs that run the work of an agent - a session of the loop, on a
schedule, without the person - live in ``agent_jobs.py``. The tick calls
them like the chores of the app: the same claim of the minute, the same
recovery of the slots missed while the app was not looking.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime

from . import brain, db, provider_errors, scheduler_cron, scheduler_execution
from . import ticker as ticker_module

log = logging.getLogger("scheduler")

# The cron parsing and the next-run computation moved to scheduler_cron.py
# (2026-12-07): the matching of a 5-field expression, the last occurrence
# of a schedule, and the question of whether a job missed its slot. They
# are pure functions of a string and a datetime, so they can be read (and
# tested) without a database. The names are re-exported here, so every
# caller of this module keeps working.
GRACE = scheduler_cron.GRACE
previous_occurrence = scheduler_cron.previous_occurrence
slot_missed = scheduler_cron.slot_missed
last_slot = scheduler_cron.last_slot
# The match of an expression, under its public name too: the jobs of the
# agent (``agent_jobs.py``) ask the scheduler whether a cron matches this
# minute, and they are not the only ones who want to ask.
cron_matches = scheduler_cron.cron_matches
_CRON_BOUNDS = scheduler_cron.CRON_BOUNDS
_CRON_DOW_NAMES = scheduler_cron.CRON_DOW_NAMES
_allowed = scheduler_cron.allowed
_cron_dow_value = scheduler_cron.cron_dow_value
_cron_value = scheduler_cron.cron_value
_cron_matches = scheduler_cron.cron_matches
_match_field = scheduler_cron.match_field

# The running of a built-in job moved to scheduler_execution.py (2026-12-07):
# the reading of what a job said, the writing down of its run, and the run
# itself. The names are re-exported here, so every caller of this module
# keeps working (external_jobs.py reads the result of a scheduled script
# with scheduler._problem_in).
_problem_in = scheduler_execution.problem_in
_summary_of = scheduler_execution.summary_of
_record_run = scheduler_execution.record_run
_run_and_record = scheduler_execution.run_and_record


def _run_as(name: str, fn, *, kind: str = "scheduled", ticker: str | None = None) -> dict:
    """Run a built-in job, saying who is running it when there is someone.

    The name of the ticker is only passed when there is one: the runner is
    also replaced in the tests, and a stand-in that does not know about the
    ticker must not break the job it stands in for.
    """
    if ticker:
        return _run_and_record(name, fn, kind=kind, ticker=ticker)
    return _run_and_record(name, fn, kind=kind)

# "Did this cron already fire this minute?" The scheduler ticks every 30s, so
# a matching minute is seen twice. The mark that counts is the row in
# ``scheduler_fires`` (see ``_claim_minute``): it survives a restart inside
# the same minute, and two processes on one database share it. These dicts
# are only the fallback for when that row cannot be written.
_fired_this_minute: dict[int, str] = {}  # trigger_id -> minute string
_sys_fired: dict[str, str] = {}          # system-job name -> minute string
_tick_fired: dict[str, str] = {}         # ticker name -> minute string

_FIRES_DDL = (
    "CREATE TABLE IF NOT EXISTS scheduler_fires ("
    " job TEXT PRIMARY KEY,"          # 'trigger:<id>' or 'system:<name>'
    " minute TEXT NOT NULL,"          # local 'YYYY-MM-DD HH:MM' it last fired in
    " fired_at INTEGER NOT NULL)"
)


def _claim_minute(job: str, minute_key: str) -> bool:
    """Take ``minute_key`` for ``job``, once, in the database.

    True for the first caller in that minute: this process, a restarted one,
    or another process using the same database. False for every later one.
    Raises if the database cannot be written; ``_should_fire`` falls back to
    the in-memory mark then, so a broken disk does not stop the scheduler.
    """
    conn = db.get_connection()
    try:
        conn.execute(_FIRES_DDL)
        cur = conn.execute(
            "INSERT INTO scheduler_fires (job, minute, fired_at) VALUES (?, ?, ?) "
            "ON CONFLICT(job) DO UPDATE SET minute = excluded.minute, "
            "fired_at = excluded.fired_at WHERE scheduler_fires.minute <> excluded.minute",
            (job, minute_key, int(time.time())),
        )
        conn.commit()
        return cur.rowcount == 1
    finally:
        conn.close()


# The claim of a minute, under a name the jobs of the agent can use too
# (``agent_jobs``): the row in ``scheduler_fires`` is what keeps two
# schedulers on one database from starting two sessions for one slot.
claim_minute = _claim_minute


def _should_fire(job: str, memo: dict, key, minute_key: str) -> bool:
    """Whether a cron that matches this minute still has to run in it."""
    if memo.get(key) == minute_key:
        return False
    try:
        first = _claim_minute(job, minute_key)
    except Exception:
        log.warning("could not record that %s fired; deduping in memory only", job,
                    exc_info=True)
        first = True
    memo[key] = minute_key
    return first


def _system_jobs() -> list[tuple[str, str, object]]:
    """Built-in scheduled jobs. Cron specs overridable via env. Each fn is a
    zero-arg callable run when its cron matches — this is what makes the morning
    briefing / vault export actually fire on their own."""
    from . import briefing, obsidian_sync

    def _briefing():
        chans = [c.strip() for c in os.environ.get("BRIEFING_CHANNELS", "").split(",") if c.strip()]
        return briefing.deliver(channels=chans)

    def _export():
        return obsidian_sync.export_all()

    def _analytics():
        # Refresh GA4 + Search Console daily metrics. Small windows: both
        # sources lag 1-3 days, so a few days of overlap re-upserts cleanly
        # (idempotent on (site_id, date)). Runs before the 08:00 briefing so
        # the briefing sees fresh traffic numbers.
        from .indexers import ga as ga_idx
        from .indexers import gsc as gsc_idx
        ga_res = ga_idx.run(days=3)
        gsc_res = gsc_idx.poll_all(days=7)
        # The sites that failed are named. A source that failed is not a
        # source that worked quietly: the panel has to be able to say that
        # the traffic numbers of one site are missing.
        # The reason of each failed site names the property (the indexers
        # say so): the panel has to be able to say that the traffic numbers
        # of one site are missing, and which one.
        ga_errors = [r.get("error") or r["site"] for r in ga_res.get("results", [])
                     if not r.get("ok")]
        gsc_errors = [r.get("error") or r["site"] for r in gsc_res if not r.get("ok")]
        return {
            "ga": {**{k: ga_res.get(k) for k in ("sites", "fetched", "upserted")},
                   "errors": ga_errors},
            "gsc": {"sites": len(gsc_res),
                    "fetched": sum(r.get("fetched", 0) for r in gsc_res),
                    "errors": gsc_errors},
        }

    def _library_index():
        # Incremental (unchanged files are skipped): without it the library
        # stayed at the last manual index, four months stale on one install.
        from . import library
        return library.refresh()

    def _learning():
        # L8: failure-log retention (D6) + skills curator that only PROPOSES
        # archiving skills unused for 60 days (D14). Never moves or deletes.
        #
        # The loop keeps its numbers (task #178): the same tick that already
        # runs at night writes down the numbers of the night that is over,
        # and the next night finds the ones of the last. The numbers are the
        # ones of the report of the night (task #177) — the loop does not
        # measure anything new.
        #
        # The night does not become a chore that can fail: a night that
        # cannot be written says so in the run of the job, and the night
        # still counts. The numbers are written before the learning runs, so
        # a failure of the learning does not lose the night.
        night_state: dict = {"written": False}
        try:
            from . import trend
            night_state = trend.record_missing_nights()
        except Exception as e:
            log.warning("the numbers of the night could not be written", exc_info=True)
            night_state = {"written": False, "note": str(e)}
        from .learning import metrics
        out = metrics.scheduled_maintenance()
        out["night"] = night_state
        return out

    def _daily_note():
        # The daily note of the vault, with what happened in it. It runs
        # after the library index (which is hourly, at :17) so the notes
        # touched that day are already in the index.
        from . import daily
        out = daily.write_daily()
        return {"note": str(out)}

    def _backup():
        # Hourly check, at most one backup a day: a fixed time of day would be
        # missed every day the Mac sleeps through it.
        from . import backups
        return backups.scheduled()

    def _reconcile():
        # The truth of the queue (task #305): the tasks that wait for a
        # review are compared with the repository, so the queue says what is
        # really waiting. It runs before the report of the night is written,
        # so the night counts the work that was already applied apart from
        # the work that closed that night.
        from .sessions import reconcile
        from .sessions.store import SessionStore
        report = reconcile.reconcile(SessionStore())
        return {"queue": reconcile.summary_line(report),
                "checked": int(report.get("checked") or 0),
                "applied": len(report.get("applied") or []),
                "reviewable": len(report.get("reviewable") or []),
                "lost": len(report.get("lost") or []),
                "unknown": len(report.get("unknown") or [])}

    def _heartbeat():
        # The assistant speaks first (plan step 7): what is new in the
        # businesses and the agenda, each thing once; at night only what is
        # urgent. It decides and keeps; sending it to a channel is 12.2.
        from . import nudges
        told = nudges.beat()
        return {"told": len(told), "kinds": sorted({n["kind"] for n in told})}

    def _goal_work():
        # A goal the business is behind on turns into work every week,
        # without anybody pressing "plan work" (plan step 5). The tasks are
        # queued for their agents, not run.
        from . import business_goals
        return business_goals.plan_all()

    def _goal_runs():
        # The queued work of the goals runs by itself: one task an hour, a
        # few a day (GOAL_RUNS_PER_DAY), never on the mock (plan step 5).
        from . import business_goals
        return business_goals.run_next()

    return [
        ("backup", os.environ.get("BACKUP_CRON", "35 * * * *"), _backup),
        ("learning_maintenance", os.environ.get("LEARNING_MAINTENANCE_CRON", "15 4 * * *"), _learning),
        ("briefing", os.environ.get("BRIEFING_CRON", "0 8 * * *"), _briefing),
        ("obsidian_export", os.environ.get("OBSIDIAN_EXPORT_CRON", "0 3 * * *"), _export),
        ("analytics_poll", os.environ.get("ANALYTICS_POLL_CRON", "30 7 * * *"), _analytics),
        ("library_index", os.environ.get("LIBRARY_INDEX_CRON", "17 * * * *"), _library_index),
        ("daily_note", os.environ.get("DAILY_NOTE_CRON", "40 8 * * *"), _daily_note),
        ("reconcile", os.environ.get("RECONCILE_CRON", "50 3 * * *"), _reconcile),
        ("heartbeat", os.environ.get("HEARTBEAT_CRON", "*/15 * * * *"), _heartbeat),
        ("goal_work", os.environ.get("GOAL_WORK_CRON", "0 9 * * 1"), _goal_work),
        ("goal_runs", os.environ.get("GOAL_RUNS_CRON", "23 * * * *"), _goal_runs),
    ]


# Jobs other jobs depend on, recovered first. The briefing reads the traffic
# the analytics poll brings in, and the daily note covers the notes the
# library index has already seen. Recovering them the other way round would
# deliver a briefing with yesterday's numbers and a daily note about notes
# nobody indexed.
RECOVERED_FIRST = ("analytics_poll", "library_index")


def catch_up_system_jobs(now: datetime | None = None, *, limit: int = 1,
                         ticker: str | None = None) -> list[dict]:
    """Run the jobs that missed their slot while the app was not looking.

    A cron only fires in its own minute: if the Mac was asleep at 08:00,
    the briefing of that day simply never happened, and nothing in the app
    ever recovered it. The panel could say "late", but the work was still
    lost.

    This is the recovery: a job that missed its slot runs now, once. The
    run is written down like any other, so the panel can say what it did.

    **One job per call.** The scheduler ticks every 30 seconds, so the jobs
    that piled up while the app was closed are done one at a time instead
    of all at once when it wakes up.

    **The turn is claimed before the job runs.** Two schedulers on one
    database that wake after the same missed slot must not both deliver
    the briefing: the claim is the same one the scheduled runs use, taken
    before the callback, not after it.

    A job that has never run is not caught up: a fresh installation has
    nothing to catch up on, and the person has not asked for any of it yet.

    ``ticker`` says who is catching up: the app or the daemon (task #175).
    """
    now = now or datetime.now()
    try:
        from .db_jobs import last_system_job_runs

        lasts = last_system_job_runs()
    except Exception:
        log.warning("could not read the last runs of the system jobs",
                    exc_info=True)
        return []
    out: list[dict] = []
    stamp = int(now.timestamp())
    for name, spec, fn in _recovery_order():
        if len(out) >= limit:
            break
        last = lasts.get(name)
        if not last:
            continue
        slot = last_slot(spec, stamp)
        if slot is None:
            continue
        if int(last.get("ran_at") or 0) >= int(slot.timestamp()):
            continue
        # The claim comes first: whoever takes the slot runs the job, the
        # other one does not run it at all.
        slot_key = f"catchup:{int(slot.timestamp())}"
        if not _should_fire(f"system:{name}", _sys_fired, f"catchup:{name}",
                             slot_key):
            continue
        log.info("catching up the system job %s: it missed its slot", name)
        out.append(_run_as(name, fn, kind="catchup", ticker=ticker))
    return out


def _recovery_order() -> list[tuple[str, str, object]]:
    """The jobs in the order their missed slots should be recovered."""
    jobs = _system_jobs()
    first = [j for j in jobs if j[0] in RECOVERED_FIRST]
    rest = [j for j in jobs if j[0] not in RECOVERED_FIRST]
    return first + rest


def system_job_specs() -> list[tuple[str, str]]:
    """The built-in jobs and the cron each one runs on.

    The cron can be overridden with the environment, so the list is built
    when it is asked for, not once at import.
    """
    return [(name, spec) for name, spec, _fn in _system_jobs()]


def run_system_job(name: str) -> dict:
    """Run one built-in job right now, by name, and record the run.

    This is what the "run now" button in the panel calls: the person asks
    for the backup to happen and it happens, in front of them. The run is
    marked as theirs, so the panel does not present it as the schedule's.
    """
    for job_name, _spec, fn in _system_jobs():
        if job_name == name:
            return _run_and_record(job_name, fn, kind="manual")
    return {"system_job": name, "ok": False, "error": "unknown job"}


def run_system_jobs(now: datetime | None = None, *, force: bool = False,
                    ticker: str | None = None) -> list[dict]:
    """Run any system job whose cron matches `now` (or all, if force). Deduped
    per minute like agent triggers.

    ``ticker`` says who is running them: the app or the daemon (task #175).
    """
    now = now or datetime.now()
    minute_key = now.strftime("%Y-%m-%d %H:%M")
    out = []
    for name, spec, fn in _system_jobs():
        if not force:
            if _sys_fired.get(name) == minute_key:
                continue
            if not _cron_matches(spec, now):
                continue
            if not _should_fire(f"system:{name}", _sys_fired, name, minute_key):
                continue
        out.append(_run_as(name, fn, ticker=ticker))
    return out


# Upper bound for OPS_AGENT_WAKE_TIMEOUT: a typo such as 100000 must not turn
# the deadline back into "wait for ever".
_WAKE_TIMEOUT_MAX = 3600.0


def _wake_timeout() -> float:
    """Seconds one agent wake may wait for its provider.

    ``OPS_AGENT_WAKE_TIMEOUT`` overrides it; anything that is not a positive
    number falls back to the brain's own deadline (``BRAIN_LLM_TIMEOUT``).
    """
    default = float(brain.LLM_TIMEOUT)
    raw = (os.environ.get("OPS_AGENT_WAKE_TIMEOUT") or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    if not value > 0:
        return default
    return min(value, _WAKE_TIMEOUT_MAX)


def _skills_of(agent_id: int, task: str) -> str:
    """The skills installed for this agent, as a prompt block.

    '' when the agent has none, or when the skills cannot be read: a broken
    skill must not stop the agent from waking up.
    """
    try:
        from .skills import packs

        return packs.agent_skills_block(agent_id, task=task)
    except Exception:
        log.warning("could not read the skills of agent %s", agent_id, exc_info=True)
        return ""


def _wake_agent(agent_id: int, prompt: str, trigger_id: int | None = None) -> dict:
    """Wake an agent: fetch member + memory + chain, ask brain, log result."""
    t0 = time.time()
    log_id = db.log_agent_action(agent_id, "wake", trigger_id=trigger_id,
                                  summary=(prompt or "")[:200])
    try:
        member = db.get_member(agent_id)
        if not member:
            raise ValueError(f"agent {agent_id} not found")
        # Build system prompt (similar to _member_chat)
        name = member.get("name", "Agent")
        role = member.get("role") or "agent"
        level = member.get("level") or "agent"
        caps = member.get("capabilities") or ""
        model = member.get("model")
        chain = db.get_member_chain(agent_id)
        # A member of the chain without a name must not break the prompt:
        # "".join of a None was a TypeError that killed the wake-up.
        chain_names = [str(m.get("name") or "").strip() for m in chain]
        chain_str = " → ".join(n for n in chain_names if n) or name
        memory_lines = db.top_agent_memory(agent_id, k=15)
        memory_str = "\n".join(str(line) for line in memory_lines) if memory_lines else "(no memories yet)"

        owner = os.environ.get("OPS_OWNER_NAME", "the operator")
        system_prompt = (
            f"You are {name}, role={role}, level={level} in {owner}'s 24/7 ops organization.\n"
            f"Reporting chain (self → top): {chain_str}\n"
            f"Capabilities: {caps or '(none specified)'}\n"
            f"Model: {model or 'auto'}\n"
            f"\n"
            f"## Your memory (top items, by importance)\n{memory_str}\n"
            f"\n"
            f"## Behavior\n"
            f"You were woken automatically by a trigger. Do the work, log outcomes to "
            f"memory if something should persist, and respond concisely. Today's date: "
            f"{datetime.now().strftime('%Y-%m-%d %H:%M')}"
        )
        # The agent wakes up as itself: the skills of its pack are the
        # criteria it judges the work by. Without them it was a generic
        # assistant with a role in a prompt.
        skills_block = _skills_of(agent_id, prompt)
        if skills_block:
            system_prompt += "\n\n## Your skills\n" + skills_block

        # Resolve provider from agent.model ("provider:model" syntax)
        provider_name = None
        if model and ":" in model:
            provider_name = model.split(":", 1)[0]
        prov = brain.resolve_provider(provider_name)
        if not prov.available():
            # Never fake a run: a mock answer was logged as a successful
            # 'run_complete' and persisted in agent_logs as if a real agent
            # had done the work. Fail loudly instead. Fixed 2026-10-23.
            raise brain.ProviderUnavailableError(
                provider_name or "auto", "unavailable",
                f"Provider '{provider_name or 'auto'}' is not available, so the agent "
                f"did not run. No output was produced.",
                model=model,
            )

        messages = [{"role": "user", "content": prompt or "(no prompt) — continue from memory"}]
        # The scheduler ticks on one thread: a call that never returns would
        # stop every later trigger and system job. The abandoned call is not
        # joined; whatever it returns later is dropped, not logged as a run.
        # Triggers and Telegram wakes get connectors + browse when the
        # provider supports tools (same path as team chat / Holding CEO).
        limit = _wake_timeout()
        try:
            import concurrent.futures as _cf
            ex = _cf.ThreadPoolExecutor(max_workers=1)
            fut = ex.submit(
                lambda: brain.ask_with_connector_tools(prov, system_prompt, messages,
                                                       requested_by=agent_id)[0])
            try:
                text = fut.result(timeout=limit)
            except _cf.TimeoutError:
                raise TimeoutError(
                    f"{getattr(prov, 'name', 'llm')} exceeded {limit:.0f}s deadline") from None
            finally:
                ex.shutdown(wait=False, cancel_futures=True)
        except TimeoutError:
            duration = int((time.time() - t0) * 1000)
            msg = (f"the provider did not answer within {limit:g}s, so the agent did not "
                   f"run. No output was produced.")
            db.log_agent_action(agent_id, "error", trigger_id=trigger_id,
                                summary=msg[:200], duration_ms=duration)
            log.warning("agent %s wake timed out after %ss", agent_id, limit)
            return {"ok": False, "error": msg, "timeout": True,
                    "duration_ms": duration, "log_id": log_id}

        # Log completion
        duration = int((time.time() - t0) * 1000)
        db.log_agent_action(agent_id, "run_complete", trigger_id=trigger_id,
                            task_id=None, summary=text[:200],
                            details={"prompt": prompt, "response": text[:1000]},
                            duration_ms=duration)
        return {"ok": True, "response": text, "duration_ms": duration, "log_id": log_id}
    except brain.ProviderUnavailableError as e:
        # Explicit agent provider cooling down: log a stable, parseable line
        # (the UI renders it as "Provider X is unavailable…") and return the
        # same payload the HTTP endpoints use.
        duration = int((time.time() - t0) * 1000)
        db.log_agent_action(agent_id, "error", trigger_id=trigger_id,
                            summary=provider_errors.run_error_text(e)[:200],
                            duration_ms=duration)
        return {**e.payload(), "log_id": log_id}
    except Exception as e:
        duration = int((time.time() - t0) * 1000)
        db.log_agent_action(agent_id, "error", trigger_id=trigger_id,
                            summary=str(e)[:200], duration_ms=duration)
        log.exception("agent %s wake failed", agent_id)
        return {"ok": False, "error": str(e), "log_id": log_id}


def tick(now: datetime | None = None, *, ticker: str | None = None) -> list[dict]:
    """Run one scheduler pass. Returns the list of fired triggers.

    This is the whole truth of the schedule, and there is only one of it:
    the thread of the app calls it, and the daemon that launchd keeps alive
    (task #175) calls it too. The tick writes down who did it, so a person
    can tell where the work came from.

    ``ticker`` says who is ticking: the app (the default: the process that
    runs the tick says it in its environment) or the daemon.
    """
    now = now or datetime.now()
    who = ticker or ticker_module.current()
    minute_key = now.strftime("%Y-%m-%d %H:%M")
    results = []
    triggers = db.list_all_enabled_triggers()
    for t in triggers:
        if t["kind"] != "cron":
            continue
        # Skip if already fired this minute
        if _fired_this_minute.get(t["id"]) == minute_key:
            continue
        if not _cron_matches(t["spec"], now):
            continue
        if not _should_fire(f"trigger:{t['id']}", _fired_this_minute, t["id"], minute_key):
            continue
        # Fire
        log.info("firing trigger %s for agent %s", t["id"], t["agent_id"])
        r = _wake_agent(t["agent_id"], t.get("prompt") or "(scheduled)", trigger_id=t["id"])
        if r["ok"]:
            db.record_trigger_fire(t["id"], status="ok")
        else:
            db.record_trigger_fire(t["id"], status="error", error=r.get("error"))
        results.append({"trigger_id": t["id"], "agent_id": t["agent_id"], **r})
    # Built-in system jobs (briefing, vault export) on their own crons.
    results.extend(run_system_jobs(now, ticker=who))
    # The jobs that missed their slot while the app was not looking (the Mac
    # asleep, the app closed): one per tick, so they do not all pile up at
    # once when it wakes up.
    results.extend(catch_up_system_jobs(now, ticker=who))
    # The jobs of the agent (task #171): the work of an agent on a schedule,
    # without the person in front of the screen. They start a session the
    # same way the director does, and the rules of the loop apply to them.
    try:
        from . import agent_jobs

        results.extend(agent_jobs.tick(now, ticker=who))
        results.extend(agent_jobs.catch_up(now, ticker=who))
    except Exception:
        log.exception("the jobs of the agent failed")
    # Media jobs: a video render that nobody polls is paid for and lost, so
    # every tick finishes the ones that are ready (2026-10-23).
    try:
        from . import media as _media_mod
        reaped = _media_mod.reap_jobs()
        if reaped.get("checked"):
            log.info("media reaper: %s", reaped)
            results.append({"media": reaped})
    except Exception:
        log.debug("media reaper failed", exc_info=True)
    # The TaskFlows (task #286): the recurring schedules that are due and
    # the runs that are waiting in the queue. This is the end of the
    # autonomous loop: a click, a schedule or a webhook writes a run, and
    # the tick of the app works on it. A failure here never stops the
    # tick: the rest of the schedule matters more than one playbook.
    try:
        from . import taskflows

        for run in taskflows.fire_due_schedules(int(now.timestamp())):
            results.append({"taskflow_run": run})
        for run in taskflows.execute_queued_runs():
            results.append({"taskflow_run": run})
    except Exception:
        log.exception("the taskflows of the tick failed")
    # The auto-sync of the connectors (task #291): the connected read-only
    # token connectors sync themselves on the cadence the person chose in
    # /connectors. A failure here never stops the tick: the rest of the
    # schedule matters more than one sync.
    try:
        from . import connector_schedule

        outcome = connector_schedule.run_due_auto_sync(int(now.timestamp()))
        if outcome.get("ran"):
            log.info("the automatic sync of the connectors ran: %s",
                     outcome.get("synced"))
            results.append({"connector_auto_sync": outcome})
    except Exception:
        log.exception("the automatic sync of the connectors failed")
    # The queue of the outreach (task #294): the drafts the owner approved
    # go out within the daily cap of the day and the safety policy of the
    # machine. A failure here never stops the tick: the rest of the
    # schedule matters more than one message.
    try:
        from . import outreach_queue

        outcome = outreach_queue.process_due(now=int(now.timestamp()))
        if outcome.get("processed"):
            log.info("the outreach queue sent %s message(s)", outcome.get("sent"))
            results.append({"outreach_queue": outcome})
    except Exception:
        log.exception("the queue of the outreach failed")
    _record_tick(now, results, ticker=who)
    return results


def _tick_summary(results: list[dict]) -> dict:
    """What the tick did, in numbers the panel can show.

    Four things can happen in a tick: a trigger of an agent fires, a
    chore of the app runs, a job of the agent starts its session, and the
    executor of the TaskFlows works on a queued run (task #286). The
    counts are what the person reads: "1 job of the agent, 2 chores".
    """
    counts = {"triggers": 0, "chores": 0, "agent_jobs": 0, "taskflows": 0}
    for item in results or []:
        if not isinstance(item, dict):
            continue
        if "trigger_id" in item:
            counts["triggers"] += 1
        elif "system_job" in item:
            counts["chores"] += 1
        elif "agent_job" in item:
            counts["agent_jobs"] += 1
        elif "taskflow_run" in item:
            counts["taskflows"] += 1
    return {name: number for name, number in counts.items() if number}


def _record_tick(now: datetime, results: list[dict], *, ticker: str | None = None) -> None:
    """Write down that this process ticked, and what the tick did.

    Two processes can tick the same database: the thread of the app and the
    daemon that launchd keeps alive. A person has to be able to tell where
    the work came from, so the tick leaves a row: ``scheduler.app`` or
    ``scheduler.daemon``, with what it did.

    **Once a minute**, not once every thirty seconds: the tick happens
    twice in a minute, and a row per tick would bury the history of the
    jobs. The claim of the minute is the same one the jobs use, so two
    processes that tick at the same time do not both write the row.
    """
    who = ticker or ticker_module.current()
    minute_key = now.strftime("%Y-%m-%d %H:%M")
    if not _should_fire(f"scheduler:{who}", _tick_fired, who, minute_key):
        return
    summary = _tick_summary(results)
    kind = ticker_module.kind(who)
    try:
        _record_run(f"scheduler.{who}", "ok", kind=kind, ticker=who,
                    summary=json.dumps(summary, ensure_ascii=False) if summary else None)
    except Exception:
        log.warning("the tick of %s could not be written down", who, exc_info=True)


def run_loop(stop_event: threading.Event, interval: float = 30.0) -> None:
    """Background loop: tick every `interval` seconds."""
    log.info("scheduler started, interval=%.1fs", interval)
    while not stop_event.is_set():
        try:
            tick()
        except Exception:
            log.exception("scheduler tick failed")
        stop_event.wait(interval)
    log.info("scheduler stopped")


class Scheduler:
    """Background scheduler thread, started/stopped by the server."""

    def __init__(self, interval: float = 30.0):
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=run_loop, args=(self._stop, self.interval),
                                         daemon=True, name="agent-scheduler")
        self._thread.start()
        # Chat channels (Telegram) live and die with the scheduler. They are
        # off by default and make no network call until the user turns one on.
        try:
            from . import channels
            channels.start()
        except Exception:
            log.exception("chat channels did not start")

    def stop(self) -> None:
        self._stop.set()
        try:
            from . import channels
            channels.stop()
        except Exception:
            pass

"""What state is each of the app's own jobs in.

The scheduler runs the built-in jobs on their cron. This module reads what
happened and turns it into something a person can act on:

- ``ok`` — the last run worked.
- ``error`` — the last run failed. The error is kept, because "the backup
  failed" is only half an answer: "the backup failed because the disk is
  full" is the answer.
- ``never`` — the job has not run yet (a fresh install, or the scheduler
  has never been up).
- ``overdue`` — the last run worked, but it should have run again by now
  and has not. This is the failure that used to be invisible: the app was
  not doing its work and looked perfectly healthy.

The names of the jobs are stable keys, not words: the panel names them in
the language the person chose, without the server having to know it.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

log = logging.getLogger(__name__)

# The words of the messages the server writes about its own jobs. The panel
# shows them as they are, so they are written here in the language of the
# person, like the words of the anomaly alerts.
_WORDS: dict[str, dict[str, str]] = {
    "en": {
        # The scheduled scripts (launchd/cron), named by their job and the
        # command they ran: "script.analytics_poll.gsc".
        "script_ga_poll": "Daily Analytics poll (script)",
        "script_analytics_poll": "Morning analytics poll (script)",
        "script_revenue_poll": "Revenue poll (script)",
        "script_digest": "Daily digest (script)",
        "script_url_watch": "URL watch (script)",
        "script_recap": "Boardroom recap (script)",
        "script_cmd_ga": "Google Analytics",
        "script_cmd_gsc": "Search Console",
        "backup": "Backup",
        "learning_maintenance": "Learning maintenance",
        "reconcile": "Reconcile the queue",
        "briefing": "Morning briefing",
        "heartbeat": "Assistant heartbeat",
        "goal_work": "Weekly work of the goals",
        "goal_runs": "Runs of the goal work",
        "obsidian_export": "Vault export",
        "analytics_poll": "Analytics poll",
        "library_index": "Library index",
        "daily_note": "Daily note",
        "failed": "{name} failed: {error}",
        "late": "{name} did not run when it should have",
        "yes": "yes",
        "no": "no",
        # What a run says it did.
        "sum_sites": "sites",
        "sum_fetched": "rows fetched",
        "sum_upserted": "rows saved",
        "sum_indexed": "notes indexed",
        "sum_skipped": "left as they were",
        "sum_errors": "files that could not be read",
        "sum_proposed": "proposals",
        "sum_purged_failures": "old failures forgotten",
        "sum_curator": "curator",
        "sum_memory": "memory",
        "sum_decisions": "decisions",
        "sum_obsidian": "vault",
        "sum_note": "note",
        "sum_daily_note": "daily note",
        "sum_ga": "Analytics",
        "sum_gsc": "Search Console",
        "sum_backup": "backup",
        "sum_newest": "newest backup",
        "sum_telegram": "Telegram",
        "sum_discord": "Discord",
        # The same key can mean different things in different jobs, so the
        # label follows the type of the value: a list of sites that failed is
        # not a count of files that could not be read.
        "sum_errors_list": "sites that failed",
        "sum_skipped_bool": "skipped",
        "sum_imported": "imported",
        "sum_considered": "considered",
        "sum_assigned": "assigned",
        "sum_repos": "repositories",
        "sum_structure": "structure",
        # What a tick of the scheduler did.
        "sum_triggers": "triggers",
        "sum_chores": "chores of the app",
        "sum_agent_jobs": "jobs of the agent",
        # Who ticked: the app or the daemon (task #175).
        "ticker_app": "The app",
        "ticker_daemon": "The daemon",
        "ticker_late": "the daemon did not tick when it should have",
        "ticker_closed": "the app is closed",
    },
    "es": {
        "script_ga_poll": "Consulta diaria de Analytics (script)",
        "script_analytics_poll": "Consulta de analítica de la mañana (script)",
        "script_revenue_poll": "Consulta de ingresos (script)",
        "script_digest": "Digest diario (script)",
        "script_url_watch": "Vigilancia de URLs (script)",
        "script_recap": "Resumen del consejo (script)",
        "script_cmd_ga": "Google Analytics",
        "script_cmd_gsc": "Search Console",
        "backup": "Copia de seguridad",
        "learning_maintenance": "Mantenimiento del aprendizaje",
        "reconcile": "Reconciliar la cola",
        "briefing": "Briefing de la mañana",
        "heartbeat": "Latido del asistente",
        "goal_work": "Trabajo semanal de los objetivos",
        "goal_runs": "Ejecución del trabajo de los objetivos",
        "obsidian_export": "Exportación a la bóveda",
        "analytics_poll": "Consulta de analítica",
        "library_index": "Índice de la biblioteca",
        "daily_note": "Nota diaria",
        "failed": "{name} falló: {error}",
        "late": "{name} no corrió cuando debía",
        "yes": "sí",
        "no": "no",
        # Lo que dice una corrida que hizo.
        "sum_sites": "sitios",
        "sum_fetched": "filas bajadas",
        "sum_upserted": "filas guardadas",
        "sum_indexed": "notas indexadas",
        "sum_skipped": "sin tocar",
        "sum_errors": "ficheros que no se pudieron leer",
        "sum_proposed": "propuestas",
        "sum_purged_failures": "fallos antiguos olvidados",
        "sum_curator": "curador",
        "sum_memory": "memoria",
        "sum_decisions": "decisiones",
        "sum_obsidian": "bóveda",
        "sum_note": "nota",
        "sum_daily_note": "nota diaria",
        "sum_ga": "Analytics",
        "sum_gsc": "Search Console",
        "sum_backup": "copia",
        "sum_newest": "última copia",
        "sum_telegram": "Telegram",
        "sum_discord": "Discord",
        # La misma clave puede querer decir cosas distintas en trabajos
        # distintos, así que la etiqueta sigue al tipo del valor: una lista
        # de sitios que fallaron no es una cuenta de ficheros ilegibles.
        "sum_errors_list": "sitios que fallaron",
        "sum_skipped_bool": "omitido",
        "sum_imported": "importados",
        "sum_considered": "consideradas",
        "sum_assigned": "asignadas",
        "sum_repos": "repositorios",
        "sum_structure": "estructura",
        # Lo que hizo un tick del planificador.
        "sum_triggers": "disparadores",
        "sum_chores": "chores de la app",
        "sum_agent_jobs": "trabajos del agente",
        # Quién hizo el tick: la app o el demonio (task #175).
        "ticker_app": "La app",
        "ticker_daemon": "El demonio",
        "ticker_late": "el demonio no hizo tick cuando debía",
        "ticker_closed": "la app está cerrada",
    },
}

# The grace period lives with the schedule, in the scheduler: the panel and
# the recovery ask the same question and have to get the same answer.


def _words() -> dict[str, str]:
    """The words of the job messages, in the language of the person."""
    from . import i18n

    try:
        return _WORDS[i18n.current_locale()]
    except Exception:
        return _WORDS["en"]


def name_of(job: str) -> str:
    """The name of a job, in the language of the person."""
    words = _words()
    from .external_jobs import PREFIX

    if job.startswith(PREFIX):
        # "script.analytics_poll.gsc" reads "Morning analytics poll (script) ·
        # Search Console"; the command is left out when it is the job itself.
        script, _, command = job[len(PREFIX):].partition(".")
        label = words.get(f"script_{script}") or script.replace("_", " ").capitalize()
        part = words.get(f"script_cmd_{command}")
        return f"{label} · {part}" if part else label
    return words.get(job) or job.replace("_", " ").capitalize()


def message_of(job: str, state: str, error: str | None = None) -> str:
    """What happened to a job, in the language of the person."""
    words = _words()
    template = words.get("failed" if state == "error" else "late")
    if not template:
        return name_of(job)
    text = template.format(name=name_of(job), error=error or "")
    return text.strip()


def _slot_missed(spec: str, last_run_at: int, now: int) -> bool:
    """Whether the job missed a slot it should have run in.

    The schedule knows: it is the same question the scheduler asks when it
    decides to catch up, so the panel and the recovery always agree.
    """
    from . import scheduler

    return scheduler.slot_missed(spec, last_run_at, now)


def _state_of(last: dict | None, spec: str, now: int, *, external: bool = False) -> str:
    if not last:
        return "never"
    if last.get("status") != "ok":
        return "error"
    ran_at = int(last.get("ran_at") or 0)
    if external:
        from .external_jobs import late

        missed = late(spec, ran_at, now)
    else:
        missed = _slot_missed(spec, ran_at, now)
    return "overdue" if missed else "ok"


def summary_text(raw: str | None) -> str:
    """What the run said it did, in the language of the person.

    "12 rows saved", "3 sites failed": the numbers are the job's, the words
    are the reader's. A job that reports several things keeps them
    together: "Analytics · sites: 3, rows saved: 12; Search Console · ...".
    """
    if not raw:
        return ""
    try:
        data = json.loads(raw)
    except Exception:
        return ""
    words = _words()
    groups: dict[str, list[str]] = {}
    _collect(data, words, groups, "")
    parts = []
    for prefix, items in groups.items():
        text = ", ".join(items)
        parts.append(f"{prefix} · {text}" if prefix else text)
    return "; ".join(parts)


def _collect(data, words: dict, groups: dict, prefix: str = "") -> None:
    """The readable pieces of a job's result.

    The labels are per key, and the same key can mean different things in
    different jobs: "errors" is a count of files the index could not read
    and a list of the sites that failed. So the label follows the type of
    the value, and a job that nests its result keeps the name of the job
    in front of what it did ("Analytics · sites: 3").
    """
    if isinstance(data, dict):
        for key, value in data.items():
            label = words.get(f"sum_{key}")
            if label is None:
                continue
            if isinstance(value, bool):
                label = words.get(f"sum_{key}_bool") or label
                _say(groups, prefix, f"{label}: "
                     f"{words.get('yes') if value else words.get('no')}")
            elif isinstance(value, dict):
                _collect(value, words, groups, label)
            elif isinstance(value, (int, float)):
                _say(groups, prefix, f"{label}: {value}")
            elif isinstance(value, (list, tuple)):
                label = words.get(f"sum_{key}_list") or label
                _say(groups, prefix, f"{label}: {len(value)}")
            elif isinstance(value, str) and value.strip():
                _say(groups, prefix, f"{label}: {_short(value)}")
    elif isinstance(data, (list, tuple)):
        for item in data:
            _collect(item, words, groups, prefix)


def _say(groups: dict, prefix: str, text: str) -> None:
    groups.setdefault(prefix, []).append(text)


def _short(value: str) -> str:
    """The name of a file, not the way to it.

    A job that writes a note says where; the panel says which one.
    """
    if "/" in value:
        return value.rsplit("/", 1)[-1] or value
    return value


def overview(*, now: int | None = None) -> dict:
    """Every built-in job, with its cron and how it is doing.

    The jobs are read from the scheduler, so a job that is added there
    shows up here without anybody having to remember to add it twice.

    The answer also says **who ticked** (``tickers``): two processes can
    tick the same database (the thread of the app and the daemon that
    launchd keeps alive), and a person has to be able to tell where the
    work came from.
    """
    from . import scheduler
    from .db_jobs import last_system_job_runs, system_job_failure_count
    from .external_jobs import scheduled as scheduled_scripts

    now = int(now if now is not None else time.time())
    lasts = last_system_job_runs()
    # Every job is a map of many kinds of values (the cron is text, the count
    # of failures is a number, the state is a word): without the annotation
    # the list was a list of one kind of value and the reads of it did not
    # typecheck.
    jobs: list[dict[str, Any]] = []
    # The app's own jobs, then the scheduled scripts that run outside it
    # (launchd/cron): they write their runs to the same table.
    specs = [(n, s, False) for n, s in scheduler.system_job_specs()]
    specs += [(n, s, True) for n, s in scheduled_scripts()]
    for name, spec, external in specs:
        last = lasts.get(name)
        state = _state_of(last, spec, now, external=external)
        job = {
            "name": name,
            "label": name_of(name),
            "cron": spec,
            "state": state,
            "last": _last_view(last),
            "failures_7d": system_job_failure_count(name),
        }
        if external:
            # Run by launchd, not by the app: the panel has no button for it.
            job["external"] = True
        if state in ("error", "overdue"):
            job["message"] = message_of(name, state, (last or {}).get("error"))
        did = summary_text((last or {}).get("summary"))
        if did:
            job["did"] = did
        jobs.append(job)
    # The jobs of the agent (task #171): the work of an agent on a schedule,
    # without the person in front of the screen. They sit next to the
    # chores of the app, in the same list and with the same shape.
    try:
        from . import agent_jobs

        jobs.extend(agent_jobs.overview(now=now))
    except Exception:
        log.warning("the jobs of the agent could not be read", exc_info=True)
    counts = {"ok": 0, "error": 0, "never": 0, "overdue": 0}
    for entry in jobs:
        # The state of the job is a word; the loop reads it under its own
        # name, so it does not land on the state of the loop above.
        job_state = entry["state"]
        if job_state == "off":
            continue    # a job the person turned off is not a job that is failing
        counts[job_state] = counts.get(job_state, 0) + 1
    return {
        "ok": True,
        "generated_at": now,
        "jobs": jobs,
        # The cap of the day: what the person allowed, what the loop spent
        # and what is left (task #179).
        "budget": _budget_of_day(now),
        # Who is ticking: the app and the daemon (task #175).
        "tickers": tickers(now=now, lasts=lasts),
        "counts": counts,
        # The jobs that want a look: the ones that failed and the ones that
        # stopped running. A job that never ran is not an alarm on a fresh
        # install; an overdue one always is.
        "needs_attention": [j["name"] for j in jobs
                             if j["state"] in ("error", "overdue")],
    }


def _budget_of_day(now: int | None = None) -> dict:
    """The cap of the day, what the loop spent and what is left.

    The money of the loop is one account (task #179): the sessions of the
    day and the jobs of the agent of the day. A panel that cannot read it
    shows a cap of zero: the person must not see a number that is not the
    truth.
    """
    try:
        from . import loop_budget

        return loop_budget.state(now)
    except Exception:
        log.warning("the budget of the day could not be read", exc_info=True)
        return {"cap_cents": 0, "spent_cents": 0.0, "left_cents": 0.0,
                "spent": False, "reason": ""}


# The job of the runs of each ticker. The tick of the scheduler writes one
# row per minute under the name of the process that did it (task #175).
TICKER_JOBS = {"app": "scheduler.app", "daemon": "scheduler.daemon"}

# How long a ticker may be quiet before the panel says so. The tick happens
# every thirty seconds: three misses are a process that is not there.
TICKER_GRACE = 90


def tickers(*, now: int | None = None, lasts: dict | None = None) -> list[dict]:
    """Who is ticking, and when they did it last.

    Two processes can tick the same database (task #175): the thread of the
    app, and the daemon that launchd keeps alive, which ticks whether the
    window is open or not. The panel says which one did the work, and a
    daemon that stopped is a daemon that is late.

    The state of the app is not judged like the state of a job: an app that
    is closed is an app that is working as it should (the daemon is the one
    that has to be always there). So a quiet app is "off", not "late".
    """
    from .db_jobs import last_system_job_runs

    now = int(now if now is not None else time.time())
    if lasts is None:
        lasts = last_system_job_runs()
    words = _words()
    out: list[dict] = []
    for who, job in TICKER_JOBS.items():
        last = lasts.get(job)
        ran_at = int((last or {}).get("ran_at") or 0)
        state = "never"
        if ran_at:
            state = "ok" if now - ran_at <= TICKER_GRACE else (
                "overdue" if who == "daemon" else "off")
        entry = {
            "name": who,
            "label": words.get(f"ticker_{who}") or who,
            "job": job,
            "state": state,
            "last": _last_view(last),
        }
        if state in ("overdue", "off"):
            entry["message"] = words.get(f"ticker_{'late' if who == 'daemon' else 'closed'}", "")
        did = summary_text((last or {}).get("summary"))
        if did:
            entry["did"] = did
        out.append(entry)
    return out


def _last_view(last: dict | None) -> dict | None:
    if not last:
        return None
    return {
        "status": last.get("status"),
        "error": last.get("error"),
        "duration_ms": last.get("duration_ms"),
        "ran_at": last.get("ran_at"),
        # Why it ran: its schedule, the slot it missed while the app was
        # closed, or the person asking for it.
        "kind": last.get("kind") or "scheduled",
        # Who ran it: the thread of the app, the daemon that launchd keeps
        # alive, or a scheduled script of the machine (task #175).
        "ticker": last.get("ticker") or "app",
    }


def one(name: str, *, now: int | None = None) -> dict | None:
    """The state of one job, by name.

    ``now`` is the moment to judge it by. It is there for the tests: a
    job that runs at 08:00 is late at 09:00 and not late at 07:00, and a
    test that reads the wall clock says one thing at breakfast and another
    at midnight.
    """
    for job in overview(now=now)["jobs"]:
        if job["name"] == name:
            return job
    return None

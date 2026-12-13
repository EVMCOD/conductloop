"""The execution of a built-in job: what it said, and what is written down.

The scheduler runs the app's own jobs (the backup, the morning briefing,
the daily note, the library index, the vault export, the analytics poll,
the learning maintenance). Two questions come up every time one of them
runs:

* did it work? Not every job raises when it fails: several of them
  report the failure in their result and carry on (a result with ``ok``
  set to false, a text that starts with "failed", a result that says it
  was skipped). Reading only the exception would say those jobs worked.
* what is written down about it? A run that leaves no trace is a run
  nobody can see: the panel shows the last run of every job, and a
  failure that is not recorded is a failure that never happened.

Both live here, in functions that do not need the rest of the app:
reading a result is a pure function over a value, and writing the run
down reaches the database through one lazy import. That keeps the answer
to "did it work?" testable without a database, without a provider and
without a scheduler tick.

``ops_dashboard/scheduler.py`` re-exports every name of this module, so
every caller that reached for ``scheduler._problem_in`` (or for
``scheduler._summary_of``, ``scheduler._record_run``,
``scheduler._run_and_record``) keeps working unchanged. The scheduled
scripts of ``external_jobs.py`` read the result of a job the same way.
"""
from __future__ import annotations

import json
import logging
import time

log = logging.getLogger("scheduler")

__all__ = [
    "problem_in",
    "record_run",
    "run_and_record",
    "summary_of",
]


def problem_in(result, _depth: int = 0) -> str | None:
    """A failure the job reported in its result instead of raising.

    Several built-in jobs do not raise when something goes wrong: they
    report it and carry on. The analytics poll of the traffic sources
    catches the polling error and returns a result with ``ok`` set to
    false; the briefing writes "failed: ..." per channel; the library
    index says it was skipped because the vault stopped answering.
    Reading only the exception would say those jobs worked.

    Returns what went wrong, or None when the result says nothing wrong.
    """
    if _depth > 4:
        return None
    if isinstance(result, dict):
        if result.get("ok") is False:
            error = result.get("error")
            return str(error) if error else "the job reported a failure"
        errors = result.get("errors")
        if isinstance(errors, (list, tuple)) and errors:
            # A list names what failed ("acme.example", "shop.example"). A plain
            # count is a counter, not a report: the index of the vault counts
            # the files it could not parse and still did its work.
            return ", ".join(str(e) for e in errors) or "the job reported errors"
        if isinstance(errors, str) and errors.strip():
            return errors
        error = result.get("error")
        if isinstance(error, str) and error.strip():
            return error
        skipped = result.get("skipped")
        # A true "skipped" means "nothing to do"; a string means "skipped
        # because of this".
        if isinstance(skipped, str) and skipped.strip():
            return skipped
        for value in result.values():
            found = problem_in(value, _depth + 1)
            if found:
                return found
        return None
    if isinstance(result, (list, tuple)):
        for item in result:
            found = problem_in(item, _depth + 1)
            if found:
                return found
        return None
    if isinstance(result, str) and result.strip().lower().startswith("failed"):
        return result
    return None


def summary_of(result) -> str | None:
    """What the job says it did, as text small enough to keep."""
    try:
        text = json.dumps(result, ensure_ascii=False, default=str)
    except Exception:
        return None
    if not text or text in ("null", "{}", "[]"):
        return None
    return text[:2000]


def record_run(name: str, status: str, *, error: str | None = None,
               duration_ms: int | None = None,
               summary: str | None = None,
               kind: str = "scheduled",
               ticker: str | None = None) -> None:
    """Write the run down. A failure to write must not break the job.

    ``ticker`` says who ran the job: the thread of the app or the daemon
    that launchd keeps alive (task #175). It defaults to the process that
    writes the row.
    """
    try:
        from .db_jobs import record_system_job_run

        # The name of the ticker is only passed when there is one: the
        # writer that does not know about it (an old database, a test that
        # stands in for it) must not break the run it is writing down.
        extra = {"ticker": ticker} if ticker else {}
        record_system_job_run(name, status, error=error, duration_ms=duration_ms,
                              summary=summary, kind=kind, **extra)
    except Exception:
        log.warning("could not record the run of the system job %s", name, exc_info=True)


def run_and_record(name: str, fn, kind: str = "scheduled",
                   ticker: str | None = None) -> dict:
    """Run one built-in job and write down what happened.

    A job that fails is not lost: the failure is recorded, so the panel can
    show it, and the run is not retried behind the person's back (the next
    scheduled run is the retry).

    A job that reports the failure in its result instead of raising counts
    as a failure too: the analytics poll that caught the error of every
    source and carried on has not worked.

    ``kind`` says why it ran: on its schedule, because it missed one while
    the app was closed, or because the person asked for it. Without that,
    a backup at 14:00 is a mystery.
    """
    started = time.monotonic()
    try:
        result = fn()
    except Exception as e:
        log.exception("system job %s failed", name)
        duration = int((time.monotonic() - started) * 1000)
        error = str(e) or e.__class__.__name__
        record_run(name, "error", error=error, duration_ms=duration, kind=kind,
                   ticker=ticker)
        return {"system_job": name, "ok": False, "error": error}
    duration = int((time.monotonic() - started) * 1000)
    summary = summary_of(result)
    problem = problem_in(result)
    if problem:
        record_run(name, "error", error=problem, duration_ms=duration,
                   summary=summary, kind=kind, ticker=ticker)
        return {"system_job": name, "ok": False, "error": problem,
                "duration_ms": duration}
    record_run(name, "ok", duration_ms=duration, summary=summary, kind=kind,
               ticker=ticker)
    return {"system_job": name, "ok": True, "duration_ms": duration}

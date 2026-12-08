"""The jobs of the app: what they are, how they are doing, and running them now.

One group, four routes (task #34 — the group of the jobs and of the
scheduler, on the shared route registry):

* ``GET /jobs`` — the page that shows what the app is doing on its own;
* ``GET /jobs.css`` — the styles of that page;
* ``GET /api/system-jobs`` — the built-in jobs, their cron and their state;
* ``POST /api/system-jobs/<name>/run`` — run one job right now, in front of
  the person.

The jobs are the ones the app runs on its own: the backup, the morning
briefing, the vault export, the analytics poll, the library index, the
daily note and the learning maintenance. They used to be invisible: a job
that failed only reached the log file. Now the panel can say what happened,
and the person can ask for a job to run again without opening a terminal.

Where the answers come from:

* ``ops_dashboard/scheduler.py`` — the cron of every job and the run of one
  of them (``system_job_specs()``, ``run_system_job()``);
* ``ops_dashboard/system_jobs.py`` — the state of every job (``ok``,
  ``error``, ``never``, ``overdue``) and its last run;
* ``ops_dashboard/db_jobs.py`` — the runs themselves, one row each.

The security is the one these routes have always had:

* the page and the API are local only: running a job writes to this
  computer, and the log of the machine is not something a device on the
  network gets to read — from anywhere else the answer is a 403
  ``local_only``;
* from the machine itself the page needs nothing, and the answers go
  through the same gate as every other API of the app (anywhere else a
  session is needed, and a page of another site may not read them — the
  origin guard).

The corners are kept on purpose, because a client may still ask for them:
a job that is not one of the app's is a 404 ``unknown_job``, and a body
that is not JSON is a 400 ``bad_json``.

And the rule the group keeps on top of that, whatever the request carries:
no answer of the group carries the traceback of the server. The state of
the jobs lives in the database, and a database that cannot be read is the
empty panel (nothing is known to be broken), not a 500 — the panel of the
jobs asks for these answers on every visit, and a 500 there is a broken
page.
"""
from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable

from . import scheduler, system_jobs
from .routes_learning import PAGE_CSP, _body, _err, _send_json
from .routing import router

log = logging.getLogger(__name__)

_WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


def _local_only(fn: Callable) -> Callable:
    """The gate of the group: the jobs of the app belong to this machine.

    Running a job writes to this computer (a backup, an export, a note),
    and reading the log of the machine is not something a device on the
    network gets to do. The refusal keeps the wire format of the other
    local-only routes: a 403 with the code ``local_only``.
    """
    def wrapper(handler, *args, **kwargs) -> None:
        if not handler._is_local():
            _err(handler, 403, "local_only",
                 "the jobs of the app only run on this Mac")
            return
        fn(handler, *args, **kwargs)
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


def _serve(name: str, ctype: str, headers: dict | None = None) -> Callable:
    """A file of the web folder, served by a route of the group.

    The page is built once (at import) and not on every request, and a
    file that is not there is a clean 404 instead of a broken answer.
    """
    @_local_only
    def serve(handler) -> None:
        path = os.path.join(_WEB, name)
        if not os.path.exists(path):
            handler._send(404, b"not found", "text/plain")
            return
        try:
            with open(path, "rb") as fh:
                body = fh.read()
        except OSError:
            # The file is there but cannot be read (it is a directory, the
            # disk says no): the same clean 404, never a 500.
            log.warning("the file %s of the jobs page could not be read", name,
                        exc_info=True)
            handler._send(404, b"not found", "text/plain")
            return
        handler._send(200, body, ctype, headers or None)
    serve.__name__ = f"serve_{name.replace('.', '_').replace('-', '_')}"
    return serve


def _overview() -> dict:
    """Every job of the app and how it is doing — or the empty panel.

    The state of the jobs is read from the database: a database that cannot
    be read is an empty list of jobs (nothing is known to be broken), not a
    500. The text of the failure stays in the log: it can carry a path or a
    query of the machine.
    """
    try:
        return system_jobs.overview()
    except Exception as e:
        log.warning("the state of the jobs could not be read: %s", e)
        return {"ok": True, "generated_at": int(time.time()), "jobs": [],
                "counts": {"ok": 0, "error": 0, "never": 0, "overdue": 0},
                "needs_attention": []}


def _run(name: str) -> dict:
    """Run one job of the app and say how it went.

    A job that breaks is not a 500 of the server: the run says it did not
    work, and the panel shows it.
    """
    try:
        result = scheduler.run_system_job(name)
    except Exception as e:
        log.warning("the job %s could not be run: %s", name, e)
        return {"system_job": name, "ok": False, "error": "the job could not be run"}
    if not isinstance(result, dict):
        log.warning("the job %s answered with something that is not a result", name)
        return {"system_job": name, "ok": False, "error": "the job could not be run"}
    return result


def _state(name: str) -> dict | None:
    """The state of one job after its run — or nothing, when it cannot be read.

    The state is a nicety of the answer: the run itself is the answer, and
    a database that cannot be read must not turn it into a 500.
    """
    try:
        return system_jobs.one(name)
    except Exception as e:
        log.warning("the state of the job %s could not be read: %s", name, e)
        return None


# The page of the jobs and its stylesheet. A strict page: no inline code, no
# inline styles, the policy of the learning/chat/sessions pages.
_jobs_page = _serve("jobs.html", "text/html; charset=utf-8",
                    {"Content-Security-Policy": PAGE_CSP})
_jobs_css = _serve("jobs.css", "text/css; charset=utf-8")


@router.get("/jobs")
def jobs_page(handler) -> None:
    """GET /jobs — the page that shows what the app is doing on its own."""
    _jobs_page(handler)


@router.get("/jobs.css")
def jobs_css(handler) -> None:
    """GET /jobs.css — the styles of the jobs page."""
    _jobs_css(handler)


@router.get("/api/system-jobs")
@_local_only
def system_jobs_get(handler) -> None:
    """GET /api/system-jobs — every built-in job and how it is doing."""
    _send_json(handler, 200, _overview())


@router.post("/api/system-jobs/<name>/run")
@_local_only
def system_job_run(handler, name: str) -> None:
    """POST /api/system-jobs/<name>/run — run one job now, and say how it went.

    The name is checked against the jobs the scheduler knows: a name that
    is not one of them is a 404 ``unknown_job``, and never a call to the
    scheduler with a name nobody wrote down.
    """
    if _body(handler) is None:
        return
    known = {job for job, _spec in scheduler.system_job_specs()}
    if name not in known:
        _err(handler, 404, "unknown_job", f"{name} is not a job of this app")
        return
    result = _run(name)
    payload = {"ok": bool(result.get("ok")), "result": result}
    job = _state(name)
    if job:
        payload["job"] = job
    _send_json(handler, 200, payload)


# ── the paths of the group that are not a route of it ─────────────────────
# The catch-alls come last on purpose: every route of the group above is
# registered before them, so they only answer what none of them answered.
# The answer is the clean 404 of the group, in JSON like every answer of it:
# a client of an API deserves JSON on every path.

def _drain(handler) -> None:
    """Read the body of a request the group does not answer.

    A body that is not read stays in the socket: the next request of the
    same connection would read it as a request of its own.
    """
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except (AttributeError, TypeError, ValueError):
        length = 0
    if length > 0:
        try:
            handler.rfile.read(length)
        except OSError:
            pass


def _not_found(handler, rest: str = "") -> None:
    """A path of the group that is not a route of it (a write, a tail, a
    ".." that tries to walk out of it): the same clean 404."""
    _drain(handler)
    handler._send(404, b'{"error":"not found"}', "application/json")


_GROUP_PATHS = ("/jobs", "/api/system-jobs")

for _method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
    for _path in _GROUP_PATHS:
        router.add(_method, _path, _not_found)
        router.add(_method, f"{_path}/<rest...>", _not_found)

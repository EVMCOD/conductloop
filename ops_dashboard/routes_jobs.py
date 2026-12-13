"""The jobs of the app: what they are, how they are doing, and running them now.

One group, five routes (task #34 — the group of the jobs and of the
scheduler, on the shared route registry):

* ``GET /jobs`` — the page that shows what the app is doing on its own;
* ``GET /jobs.css`` — the styles of that page;
* ``GET /api/system-jobs`` — the built-in jobs, their cron and their state;
* ``POST /api/system-jobs/<name>/run`` — run one job right now, in front of
  the person;
* ``GET /api/morning-summary`` — the night the person slept through, as the
  document they can paste into their notes (task #184).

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

import json
import logging
import math
import os
import time
from collections.abc import Callable

from . import scheduler, system_jobs
from .routes_learning import MAX_BODY, PAGE_CSP, _err, _send_json
from .routing import router

log = logging.getLogger(__name__)

# The most money a cap of the day can hold: ten thousand million cents
# (ten billion euros). A cap is what the person allows for one day; a
# number beyond this is a number nobody meant, and it is a 400 of the
# route and never a 500 of the server (the database keeps whole numbers
# that fit in 64 bits).
MAX_CAP_CENTS = 10 ** 12

# The biggest whole number the database keeps (64 bits). A number beyond it
# is not a number the database can even be asked about.
MAX_INT64 = 2 ** 63 - 1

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


class _NotANumber(ValueError):
    """The body carries ``NaN`` or ``Infinity``: a number that is not a number."""


def _reject_constant(name: str):
    """A body that carries ``NaN`` or ``Infinity`` is not JSON.

    Python's parser takes them by default; a client that sends them means a
    number that is not a number (and one the database cannot hold). The
    answer is a 400 of the route, never a 500 of the server.
    """
    raise _NotANumber(f"{name} is not a JSON number")


def _body(handler) -> dict | None:
    """The body of a request of the group, as an object — or a clean 400.

    A body can be anything: not JSON at all, JSON that is not an object, a
    number that is not a number (``NaN``, ``Infinity``), a body too deep to
    be read, a length that is not a length. None of them is a 500 of the
    server: the answer is a 400 of the route (``bad_json``), a 413 for a
    body too big, and the route stops there.
    """
    try:
        length = int(handler.headers.get("Content-Length", "0") or 0)
    except (AttributeError, TypeError, ValueError):
        _err(handler, 400, "bad_json", "the length of the body is not a number")
        return None
    if length < 0:
        _err(handler, 400, "bad_json", "the length of the body is not a number")
        return None
    if length > MAX_BODY:
        _err(handler, 413, "body_too_large", f"body must be <= {MAX_BODY} bytes")
        return None
    try:
        raw = handler.rfile.read(length) if length else b"{}"
    except OSError:
        _err(handler, 400, "bad_json", "the body of the request did not arrive")
        return None
    try:
        data = json.loads(raw.decode("utf-8") or "{}", parse_constant=_reject_constant)
    except _NotANumber:
        _err(handler, 400, "validation_error",
             "the body carries a number that is not a number")
        return None
    except (UnicodeDecodeError, ValueError, RecursionError):
        _err(handler, 400, "bad_json", "body must be a JSON object")
        return None
    if not isinstance(data, dict):
        _err(handler, 400, "bad_json", "body must be a JSON object")
        return None
    return data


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


# ── the jobs of the agent (task #171) ─────────────────────────────────────
# The other half of the panel: the jobs that run the work of an agent on a
# schedule, without the person. They are local only, like the chores of the
# app: a job that launches an agent spends money on this machine.


def _agent_jobs() -> dict:
    """The jobs of the agent, with what they moved and what they cost."""
    from . import agent_jobs, loop_budget

    items = agent_jobs.overview()
    budget = loop_budget.state()
    return {
        "ok": True,
        "items": items,
        # The budget of the app for this work, what it has spent and what is
        # left of it (task #179).
        "app_budget_cents": budget["cap_cents"],
        "spent_cents": budget["spent_cents"],
        "left_cents": budget["left_cents"],
        "providers": _known_providers(),
        "repos": _marked_repos(),
    }


def _known_providers() -> list[str]:
    from .sessions import providers

    try:
        defaults = providers.session_defaults()
    except Exception:
        defaults = {}
    out = []
    if defaults.get("provider"):
        out.append(defaults["provider"])
    for name in ("anthropic", "openai", "minimax", "gateway", "ollama"):
        if name not in out:
            out.append(name)
    return out


def _marked_repos() -> list[dict]:
    """The repositories marked for code sessions (a job works in one)."""
    from .sessions.store import SessionStore

    try:
        return [dict(r) for r in SessionStore().list_repos() if r.get("enabled", 1)]
    except Exception:
        return []


def _int_or_none(value, field: str, *, maximum: int | None = None) -> int | None:
    """The number of a request, as a whole number — or a clean 400.

    A body that carries something that is not a number (a word, a boolean,
    a NaN, a number with cents left in it) is a body nobody meant: the
    answer is a 400 of the route, never a 500 of the server. A number
    beyond the maximum is refused for the same reason: the database keeps
    whole numbers, and a number it cannot keep is not a number.
    """
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _BadRequest("validation_error", f"{field}: must be a number", field)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise _BadRequest("validation_error", f"{field}: must be a finite number", field)
        if value != int(value):
            raise _BadRequest("validation_error", f"{field}: must be a whole number", field)
    number = int(value)
    if maximum is None:
        maximum = MAX_INT64     # a number the database cannot hold is not one
    if number > maximum:
        raise _BadRequest("validation_error", f"{field}: is too big", field)
    return number


def _text(data: dict, field: str, *, required: bool = False, max_len: int = 500) -> str:
    """The text of a field of a body — or a clean 400.

    A body that carries a number, a list or an object where a text belongs
    is a body nobody meant: the answer is a 400 of the route, never a 500
    of the server (and the text that reaches the database is text).
    """
    v = data.get(field)
    if v is None:
        if required:
            raise _BadRequest("validation_error", f"{field}: required", field)
        return ""
    if not isinstance(v, str) or len(v) > max_len:
        raise _BadRequest("validation_error",
                          f"{field}: must be a string (max {max_len})", field)
    return v.strip()


class _BadRequest(Exception):
    def __init__(self, code: str, message: str, field: str = ""):
        super().__init__(message)
        self.code, self.message, self.field = code, message, field


@router.get("/api/agent-jobs")
@_local_only
def agent_jobs_get(handler) -> None:
    """GET /api/agent-jobs — the jobs of the agent and how they are doing."""
    try:
        _send_json(handler, 200, _agent_jobs())
    except Exception as e:
        log.warning("the jobs of the agent could not be read: %s", e)
        _send_json(handler, 200, {"ok": True, "items": [], "app_budget_cents": 0,
                                  "spent_cents": 0, "providers": [], "repos": []})


@router.post("/api/agent-jobs")
@_local_only
def agent_jobs_create(handler) -> None:
    """POST /api/agent-jobs — create a job of the agent, or change one.

    A job says what it runs (a task of the queue, or a task of its own) and
    when (a cron). It is created off: the person turns it on with the
    switch, and the panel shows it.
    """
    from . import agent_jobs
    from .sessions import providers

    data = _body(handler)
    if data is None:
        return
    # Every field of the body is read as what it has to be: a name is text,
    # a budget is a number. A body that carries something else is a body
    # nobody meant — a 400 of the route, never a 500 of the server.
    try:
        name = _text(data, "name", required=True, max_len=60)
        cron = _text(data, "cron", required=True, max_len=200)
        kind = _text(data, "task_kind", max_len=40).lower() or "named"
        task_title = _text(data, "task_title", max_len=200)
        task_prompt = _text(data, "task_prompt", max_len=20_000)
        metric = _text(data, "metric", max_len=500)
        repo_path = _text(data, "repo_path", max_len=4096)
        base_ref = _text(data, "base_ref", max_len=200)
        provider = _text(data, "provider", max_len=40)
        model = _text(data, "model", max_len=200)
        budget = _int_or_none(data.get("budget_cost_cents"), "budget_cost_cents",
                              maximum=MAX_CAP_CENTS)
        iterations = _int_or_none(data.get("max_iterations"), "max_iterations")
    except _BadRequest as e:
        _err(handler, 400, e.code, e.message)
        return
    enabled = data.get("enabled")
    if enabled is not None and not isinstance(enabled, bool):
        _err(handler, 400, "validation_error", "enabled: must be true or false")
        return
    if not name:
        _err(handler, 400, "validation_error", "name: the job needs a name")
        return
    if len(cron.split()) != 5:
        _err(handler, 400, "validation_error", "cron: a cron expression has five fields")
        return
    if kind not in agent_jobs.TASK_KINDS:
        _err(handler, 400, "validation_error",
             "task_kind: a job runs a task of the queue or a task of its own")
        return
    defaults = providers.session_defaults()
    provider = (provider or str(defaults.get("provider") or "")).strip().lower()
    model = model or str(defaults.get("model") or "").strip()
    if not repo_path:
        repos = _marked_repos()
        if len(repos) == 1:
            repo_path = str(repos[0].get("repo_path") or "")
    if not repo_path:
        _err(handler, 400, "validation_error",
             "repo_path: the job needs a repository marked for code sessions")
        return
    # A repository that is not marked cannot open a session: the job would
    # fail every time it runs, and the panel would say so every time.
    marked = [str(r.get("repo_path") or "") for r in _marked_repos()]
    if marked and repo_path not in marked:
        _err(handler, 400, "validation_error",
             "repo_path: that repository is not marked for code sessions")
        return
    try:
        job = agent_jobs.save_job(
            name=name, cron=cron, task_kind=kind,
            task_title=task_title,
            task_prompt=task_prompt,
            metric=metric or None,
            repo_path=repo_path,
            base_ref=base_ref or "main",
            provider=provider, model=model,
            budget_cost_cents=budget if budget is not None else 0,
            max_iterations=iterations if iterations is not None else 60,
            enabled=bool(enabled))
    except ValueError as e:
        _err(handler, 400, "validation_error", str(e))
        return
    except Exception as e:
        log.warning("the job %s could not be saved: %s", name, e)
        _err(handler, 400, "validation_error", "the job could not be saved")
        return
    _send_json(handler, 200, {"ok": True, "job": job})


@router.post("/api/agent-jobs/budget")
@_local_only
def agent_jobs_budget(handler) -> None:
    """POST /api/agent-jobs/budget — the budget of the app for this work.

    A job that launches an agent costs money. This is the cap the person
    gave the app for the work that happens without them: a job does not
    start when it is spent.

    The corners are the ones of the group: a cap that is not a number of
    cents (a word, a boolean, a NaN, a number with cents left in it), a
    cap that is negative and a cap that is too big to be kept are all a
    400 of the route, never a 500 of the server. A cap of 0 is not a
    corner: it is the cap of the day with no limit, and the loop spends
    what the work needs.
    """
    from . import agent_jobs

    data = _body(handler)
    if data is None:
        return
    try:
        cents = _int_or_none(data.get("cents"), "cents", maximum=MAX_CAP_CENTS)
    except _BadRequest as e:
        _err(handler, 400, e.code, e.message)
        return
    if cents is None or cents < 0:
        _err(handler, 400, "validation_error", "cents: must be a number of cents")
        return
    _send_json(handler, 200, {"ok": True, "app_budget_cents":
                              agent_jobs.set_app_budget_cents(cents)})


# ── the summary of the morning (task #184) ──────────────────────────────────
# The person wakes up and wants the night in one piece: what the loop did,
# in a document they can paste into their notes or into Slack. The page of
# the jobs has the card; this is the answer behind it.


def _morning_summary() -> dict:
    """The night before, as the person reads it.

    It is the report of the night (task #177) with the same numbers and in
    Markdown, in the language of the person: what lands in the clipboard
    is what the person pastes into a document.
    """
    from . import night

    report = night.build_report()
    sessions = report.get("sessions") or {}
    tasks = report.get("tasks") or {}
    jobs = report.get("jobs") or {}
    return {
        "ok": True,
        "date": report.get("date"),
        "markdown": night.render_markdown(report),
        "summary": {
            "sessions": int(sessions.get("ran") or 0),
            "tasks": int(tasks.get("closed") or 0),
            "rescued": int(tasks.get("rescued") or 0),
            "jobs": int(jobs.get("ran") or 0),
            "cost_cents": float(report.get("cost_cents") or 0),
            "empty": bool(report.get("empty")),
        },
        "errors": list(report.get("errors") or []),
    }


@router.get("/api/morning-summary")
@_local_only
def morning_summary(handler) -> None:
    """GET /api/morning-summary — the night the person slept through.

    A summary that cannot be read is an empty summary, not a 500: the
    panel of the jobs asks for this answer on every visit, and a 500
    there is a broken page.
    """
    try:
        payload = _morning_summary()
    except Exception as e:
        log.warning("the summary of the morning could not be read: %s", e)
        payload = {"ok": False, "date": None, "markdown": "",
                   "summary": {"sessions": 0, "tasks": 0, "rescued": 0,
                               "jobs": 0, "cost_cents": 0, "empty": True},
                   "errors": ["the summary of the morning could not be read"]}
    _send_json(handler, 200, payload)


@router.post("/api/agent-jobs/<name>/toggle")
@_local_only
def agent_jobs_toggle(handler, name: str) -> None:
    """POST /api/agent-jobs/<name>/toggle — the switch of the person.

    A job that is off never starts. The answer says the state of the job
    after the switch, so the panel can paint it without asking again.
    """
    from . import agent_jobs

    data = _body(handler)
    if data is None:
        return
    enabled = data.get("enabled")
    if enabled is not None and not isinstance(enabled, bool):
        _err(handler, 400, "validation_error", "enabled: must be true or false")
        return
    if enabled is None:
        job = agent_jobs.get_job(name)
        enabled = not bool(int((job or {}).get("enabled") or 0))
    job = agent_jobs.set_enabled(name, bool(enabled))
    if job is None:
        _err(handler, 404, "unknown_job", f"{name} is not a job of the agent")
        return
    _send_json(handler, 200, {"ok": True, "job": job})


@router.post("/api/agent-jobs/<name>/run")
@_local_only
def agent_jobs_run(handler, name: str) -> None:
    """POST /api/agent-jobs/<name>/run — run one job of the agent now.

    The run says what happened: a job with no price, no budget or no task
    does not start, and the answer says why.
    """
    from . import agent_jobs

    if _body(handler) is None:
        return
    job = agent_jobs.get_job(name)
    if job is None:
        _err(handler, 404, "unknown_job", f"{name} is not a job of the agent")
        return
    # A job that breaks is not a 500 of the server: the run says it did not
    # work, and the panel shows it.
    try:
        result = agent_jobs.run_job(job, kind="manual")
    except Exception as e:
        log.warning("the job %s could not be run: %s", name, e)
        result = {"agent_job": name, "ok": False, "error": "the job could not be run"}
    if not isinstance(result, dict):
        result = {"agent_job": name, "ok": False, "error": "the job could not be run"}
    _send_json(handler, 200, {"ok": bool(result.get("ok")), "result": result})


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


_GROUP_PATHS = ("/jobs", "/api/system-jobs", "/api/agent-jobs", "/api/morning-summary")

for _method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
    for _path in _GROUP_PATHS:
        router.add(_method, _path, _not_found)
        router.add(_method, f"{_path}/<rest...>", _not_found)

"""The TaskFlows over the wire (task #273): the library, the run, the runs.

Three endpoints, and they are the three sides of the same thing:

* ``GET  /api/taskflows/templates`` — the library of the 1-click playbooks,
  with the five families and an optional ``?category=`` that narrows it;
* ``POST /api/taskflows/run`` — the click: it writes the run of a playbook
  (the template, the project, the note of the person and the steps that
  were queued) and gives it back;
* ``GET  /api/taskflows/runs`` — the runs of the last while, the most
  recent first.

Every answer of these routes is JSON and every refusal is a status of its
own: a body that is not JSON, a body that is not an object, a template
that is missing, a template that does not exist, a field that is not text
and a project key that is not a key are all **400** (or **404** for a
template that is not there). Never a 500: a body that a person (or a
script) wrote wrong is a mistake of the caller, and the app says so in a
clean JSON answer.

The API is local only, like the rest of /api/workflows: a TaskFlow carries
the words of the owner, and those do not have to be reachable from another
machine. A remote request gets 403 ``{"ok": false, "error": "local_only"}``.
"""
from __future__ import annotations

import functools
import sqlite3
from collections.abc import Callable

from . import taskflows
from .i18n import current_locale
from .routes_learning import _answer_every_method, _body, _err, _int_arg, _qs, _send_json
from .routing import router


def _local_only(fn: Callable) -> Callable:
    """The gate of the local pages: only this machine starts a TaskFlow."""

    @functools.wraps(fn)
    def wrapper(handler, **kwargs) -> None:
        if not handler._is_local():
            _err(handler, 403, "local_only", "the taskflows are only available on this Mac")
            return
        fn(handler, **kwargs)

    return wrapper


@router.get("/api/taskflows/templates")
@_local_only
def taskflows_templates(handler) -> None:
    """GET /api/taskflows/templates — the library of the playbooks.

    ``?category=`` narrows the list to one family. A family that is not one
    of the five is a 400 (``bad_category``): the pills of the page are the
    five, and a sixth one would be a family with no playbook in it.

    The answer carries both languages of every template (the page repaints
    itself when the person changes the language) and the five families,
    which are the pills.
    """
    qs = _qs(handler)
    category = str((qs.get("category") or [""])[0] or "").strip().lower()
    if category and category not in taskflows.CATEGORIES:
        _err(handler, 400, "bad_category",
             "category must be one of " + ", ".join(taskflows.CATEGORIES))
        return
    locale = current_locale()
    rows = taskflows.list_taskflows(category or None)
    _send_json(handler, 200, dict(
        ok=True,
        templates=[template.to_dict(locale) for template in rows],
        categories=taskflows.categories(),
    ))


@router.post("/api/taskflows/run")
@_local_only
def taskflows_run(handler) -> None:
    """POST /api/taskflows/run — the 1-click run of a playbook.

    The body is ``{"template_id": "...", "project_key": "..." (optional),
    "custom_note": "..." (optional)}``.

    * 400 when the body is not JSON, not an object, when the template is
      missing, when a field is not text, or when the project key is not a
      key — the run is never started with a body nobody could write;
    * 404 when the template does not exist — there is no playbook with that
      id, and the answer says so;
    * 200 with the run otherwise: its id, the template it came from, its
      state (``queued``) and the steps that were queued.
    """
    data = _body(handler)
    if data is None:
        return
    try:
        template_id = taskflows.valid_template_id(data.get("template_id"))
        project_key = taskflows.valid_project_key(data.get("project_key"))
        custom_note = taskflows.valid_note(data.get("custom_note"))
    except taskflows.TaskFlowError as exc:
        _err(handler, exc.status, exc.code, exc.message)
        return
    template = taskflows.get_taskflow(template_id)
    if template is None:
        _err(handler, 404, "not_found", "there is no taskflow with that id")
        return
    try:
        run = taskflows.create_run(template, project_key=project_key,
                                   custom_note=custom_note)
    except sqlite3.Error as exc:
        # The database said no. It is a fault of the machine, not of the
        # body, but the answer is still a clean JSON one.
        _err(handler, 500, "storage_error", str(exc))
        return
    _send_json(handler, 200, dict(
        ok=True,
        run_id=run["run_id"],
        template_id=run["template_id"],
        status=run["status"],
        steps=run["steps"],
        project_key=run["project_key"],
        custom_note=run["custom_note"],
        prompt=run["prompt"],
        created_at=run["created_at"],
    ))


@router.get("/api/taskflows/runs")
@_local_only
def taskflows_runs(handler) -> None:
    """GET /api/taskflows/runs — the runs of the TaskFlows, newest first.

    ``?limit=`` says how many of them are wanted (20 by default, 100 at
    most): the list of the page is never the whole table.
    """
    runs = taskflows.list_runs(_int_arg(_qs(handler), "limit", 20))
    _send_json(handler, 200, dict(ok=True, runs=runs))


def _parse_schedule_id(raw: str) -> int | None:
    text = str(raw or "").strip()
    if not text.isdigit():
        return None
    val = int(text)
    return val if 0 < val <= 2**62 else None


@router.get("/api/taskflows/schedules")
@_local_only
def taskflows_schedules_list(handler) -> None:
    """GET /api/taskflows/schedules — list recurring TaskFlow schedules."""
    _send_json(handler, 200, dict(
        ok=True,
        schedules=taskflows.list_schedules(),
        cadences=list(taskflows.CADENCES),
    ))


@router.post("/api/taskflows/schedules")
@_local_only
def taskflows_schedules_create(handler) -> None:
    """POST /api/taskflows/schedules — create a recurring TaskFlow schedule."""
    data = _body(handler)
    if data is None:
        return
    hour_raw = data.get("hour_utc", 8)
    try:
        sched = taskflows.create_schedule(
            data.get("template_id"),
            data.get("cadence", "daily"),
            hour_utc=hour_raw,
            project_key=data.get("project_key"),
            custom_note=data.get("custom_note") or "",
        )
    except taskflows.TaskFlowError as exc:
        _err(handler, exc.status, exc.code, exc.message)
        return
    except sqlite3.Error as exc:
        _err(handler, 503, "unavailable", str(exc))
        return
    _send_json(handler, 201, dict(ok=True, schedule=sched))


@router.patch("/api/taskflows/schedules/<schedule_id>")
@_local_only
def taskflows_schedules_update(handler, schedule_id: str) -> None:
    """PATCH /api/taskflows/schedules/<schedule_id> — toggle or edit a schedule."""
    sid = _parse_schedule_id(schedule_id)
    if sid is None:
        _err(handler, 404, "not_found", "there is no schedule with that id")
        return
    data = _body(handler)
    if data is None:
        return
    allowed = {"enabled", "cadence", "hour_utc"}
    unknown = set(data.keys()) - allowed
    if unknown:
        _err(handler, 400, "bad_request", "unknown fields: " + ", ".join(sorted(unknown)))
        return
    try:
        sched = taskflows.update_schedule(
            sid,
            enabled=data["enabled"] if "enabled" in data else None,
            cadence=data["cadence"] if "cadence" in data else None,
            hour_utc=data["hour_utc"] if "hour_utc" in data else None,
        )
    except taskflows.TaskFlowError as exc:
        _err(handler, exc.status, exc.code, exc.message)
        return
    except sqlite3.Error as exc:
        _err(handler, 503, "unavailable", str(exc))
        return
    if sched is None:
        _err(handler, 404, "not_found", "there is no schedule with that id")
        return
    _send_json(handler, 200, dict(ok=True, schedule=sched))


@router.delete("/api/taskflows/schedules/<schedule_id>")
@_local_only
def taskflows_schedules_delete(handler, schedule_id: str) -> None:
    """DELETE /api/taskflows/schedules/<schedule_id> — delete a schedule."""
    sid = _parse_schedule_id(schedule_id)
    if sid is None:
        _err(handler, 404, "not_found", "there is no schedule with that id")
        return
    try:
        deleted = taskflows.delete_schedule(sid)
    except sqlite3.Error as exc:
        _err(handler, 503, "unavailable", str(exc))
        return
    if not deleted:
        _err(handler, 404, "not_found", "there is no schedule with that id")
        return
    _send_json(handler, 200, dict(ok=True, deleted=True, id=sid))


# The paths of the group answer JSON on every method (see
# ``_answer_every_method``): the method a path does not have is a 404 of
# the route, not the plain text of the legacy chain.
for _path in (
    "/api/taskflows/templates",
    "/api/taskflows/run",
    "/api/taskflows/runs",
    "/api/taskflows/schedules",
    "/api/taskflows/schedules/<schedule_id>",
):
    _answer_every_method(_path, _local_only)

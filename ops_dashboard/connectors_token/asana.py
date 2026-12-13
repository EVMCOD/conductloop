"""Asana (personal access token) — read-only: the projects you can reach and
their open tasks land in the vault as clean, searchable documents.

The credential is an **Asana personal access token**: a token that belongs to
one person and to the scopes that person granted (reading projects and tasks
is enough). It lives only in the OS keychain (``connector_tokens``): it is
never written to the database, never logged, never put in a URL and never
pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: every project the token can reach (25) and the open tasks of each of
them (25 per project, 100 in total).
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from .. import connector_registry as registry
from . import base

API = "https://app.asana.com/api/1.0"
MAX_PROJECTS = 25               # how many projects are read
LIMIT = 25                      # how many tasks per project are read
MAX_TASKS = 100                 # how many tasks are read in total
MAX_DESC = 600                  # how much of a note is kept

TASK_FIELDS = "name,completed,due_on,notes,assignee.name"

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("asana: the personal access token was rejected (401). Paste a valid "
          "Asana personal access token (Asana → Settings → Apps → Developer "
          "apps → Personal access token)."),
    403: ("asana: the token was accepted but may not read this (403). Give "
          "the token permission to read the projects and the tasks, and check "
          "that it has not expired."),
}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET an Asana resource and map its failures to the kit's errors.

    Asana answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", f"{API}{path}", params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "asana: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"asana: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"asana: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "asana: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _flat(value: Any, limit: int = MAX_DESC) -> str:
    """A note, in one line and bounded: a task note can be a whole page, and
    a vault document is not a page."""
    return " ".join(str(value or "").split())[:limit]


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Asana sends ISO timestamps (``2024-05-02T09:15:00.000Z``)."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value).strip()
    if not s:
        return 0
    try:
        return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def _moment(value: Any) -> str:
    ts = _ts(value)
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")


def _day(value: Any) -> str:
    """A due date (``2024-05-20``): a plain day, kept as it came."""
    day = _text(value)
    return day if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else ""


def _data(answer: Any) -> list[dict]:
    """The objects of an answer, whatever shape it comes in.

    Asana wraps every collection in a ``data`` key; a single object comes
    back the same way. Both are read here, so a change of shape upstream does
    not break the sync.
    """
    if isinstance(answer, dict):
        answer = answer.get("data")
    if not isinstance(answer, list):
        raise base.TokenError("bad_response", "asana: the answer is not a list", 502)
    return [x for x in answer if isinstance(x, dict)]


def _object(answer: Any) -> dict:
    """The object of a single-object answer."""
    if isinstance(answer, dict):
        answer = answer.get("data")
    if not isinstance(answer, dict):
        raise base.TokenError("bad_response", "asana: the answer is not an object", 502)
    return answer


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the account answers."""
    me = _object(_get(c, "/users/me"))
    name = _text(me.get("name"))
    email = _text(me.get("email"))
    if name and email:
        return f"{name} ({email})"
    return name or email or "Asana"


def _projects(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The projects the token can reach, and whether there were more than we
    read."""
    projects = _data(_get(c, "/projects", {"limit": LIMIT}))
    projects = [p for p in projects if _text(p.get("gid"))]
    return projects[:MAX_PROJECTS], len(projects) > MAX_PROJECTS


def _tasks(c: base.TokenClient, project_gid: str) -> tuple[list[dict], bool]:
    """The open tasks of one project, and whether there were more than we read."""
    answer = _get(c, f"/projects/{quote(project_gid, safe='')}/tasks",
                  {"opt_fields": TASK_FIELDS, "limit": LIMIT})
    tasks = _data(answer)
    # A full page means there may be more behind it: say so, so nothing is
    # pruned as if the set were complete.
    more = len(tasks) >= LIMIT
    # Only the open tasks are kept: a task that is already done is history,
    # not something to work on.
    return [t for t in tasks if not t.get("completed")][:LIMIT], more


def _project_item(project: dict) -> base.Item:
    """One project, as a vault document."""
    gid = _text(project.get("gid"))
    name = _text(project.get("name")) or gid
    workspace = project.get("workspace")
    workspace = workspace if isinstance(workspace, dict) else {}
    space = _text(workspace.get("name"))
    lines = [f"Asana project: {name}"]
    if space:
        lines.append(f"workspace: {space}")
    due = _day(project.get("due_on"))
    if due:
        lines.append(f"due: {due}")
    notes = _flat(project.get("notes"))
    if notes:
        lines.append(f"notes: {notes}")
    created = _moment(project.get("created_at"))
    if created:
        lines.append(f"created: {created}")
    tags = ["asana", "project"] + ([_slug(space)] if space else [])
    return base.Item(kind="project", key=gid, title=name,
                     content="\n".join(lines),
                     url=f"https://app.asana.com/0/{gid}",
                     updated=_ts(project.get("modified_at") or project.get("created_at")),
                     tags=tuple(t for t in tags if t))


def _task_item(task: dict, project: dict) -> base.Item:
    """One open task, as a vault document."""
    gid = _text(task.get("gid"))
    name = _text(task.get("name")) or gid
    project_name = _text(project.get("name"))
    assignee = task.get("assignee")
    assignee = assignee if isinstance(assignee, dict) else {}
    who = _text(assignee.get("name"))
    lines = [f"Asana task: {name}"]
    if project_name:
        lines.append(f"project: {project_name}")
    due = _day(task.get("due_on"))
    if due:
        lines.append(f"due: {due}")
    if who:
        lines.append(f"assignee: {who}")
    notes = _flat(task.get("notes"))
    if notes:
        lines.append(f"notes: {notes}")
    tags = ["asana", "task"] + ([_slug(project_name)] if project_name else [])
    return base.Item(kind="task", key=gid, title=name,
                     content="\n".join(lines),
                     url=f"https://app.asana.com/0/{gid}",
                     updated=0,
                     tags=tuple(t for t in tags if t))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the projects and their open tasks, as vault documents."""
    projects, truncated = _projects(c)
    total = 0
    for project in projects:
        yield _project_item(project)
        gid = _text(project.get("gid"))
        tasks, more = _tasks(c, gid)
        truncated = truncated or more
        for task in tasks[:LIMIT]:
            if total >= MAX_TASKS:
                truncated = True
                break
            yield _task_item(task, project)
            total += 1
        if total >= MAX_TASKS:
            break
    if truncated:
        # More was there than we read: say so, so nothing is pruned as if the
        # set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="asana", name="Asana", auth="token", allowed_hosts=("app.asana.com",),
        description="Projects and their open tasks",
        description_es="Proyectos y sus tareas abiertas",
        category="work", brand="#F06A6A",
        docs_url="https://developers.asana.com/docs/personal-access-token",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import projects and tasks into the vault",
                                        base.sync_action("asana"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de acceso personal de Asana (Asana → Ajustes → Apps → Tokens de acceso personal) con permiso de lectura. Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Asana.",
    token_help_en="Paste your Asana personal access token (Asana → Settings → Apps → Personal access tokens) with read permission. It is stored only in the system keychain. Read-only: nothing is ever written to Asana.",
))

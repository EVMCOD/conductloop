"""ClickUp (personal API token) — read-only: the workspaces you can reach and
their recent open tasks land in the vault as clean, searchable documents.

The credential is a **ClickUp Personal API Token**: a token that belongs to
one person and to the scopes that person granted (reading the workspaces and
the tasks is enough). It lives only in the OS keychain (``connector_tokens``):
it is never written to the database, never logged, never put in a URL and
never pasted into a document.

ClickUp does not want the word ``Bearer``: the token travels in one header,
``Authorization: <token>``, and nowhere else: not in the query string, not
in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: every workspace the token can reach (25) and the open tasks of each of
them (25 per workspace, 100 in total).
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from .. import connector_registry as registry
from . import base

API = "https://api.clickup.com/api/v2"
MAX_WORKSPACES = 25            # how many workspaces are read
LIMIT = 25                      # how many tasks per workspace are read
MAX_TASKS = 100                 # how many tasks are read in total

# A task in one of these states is history, not something to work on.
CLOSED_STATUSAGES = frozenset("closed close complete completed done".split())

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("clickup: the personal API token was rejected (401). Paste a valid "
          "ClickUp personal API token (ClickUp → Settings → Apps → Personal "
          "API token)."),
    403: ("clickup: the token was accepted but may not read this (403). Give "
          "the token permission to read the workspaces and the tasks, and "
          "check that it has not expired."),
}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a ClickUp resource and map its failures to the kit's errors.

    ClickUp answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", f"{API}{path}", params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "clickup: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"clickup: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"clickup: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "clickup: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """ClickUp sends epoch milliseconds (``1700000000000``)."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        seconds = float(value)
    else:
        s = str(value).strip()
        if not s:
            return 0
        try:
            seconds = float(s)
        except ValueError:
            return 0
    if abs(seconds) > 1e11:       # milliseconds, not seconds
        seconds = seconds / 1000.0
    try:
        return int(seconds)
    except (ValueError, OverflowError):
        return 0


def _moment(value: Any) -> str:
    ts = _ts(value)
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")


def _url(value: Any, fallback: str = "") -> str:
    """Only an https URL is kept; anything else is dropped."""
    url = _text(value)
    return url if url.startswith("https://") else fallback


def _teams(answer: Any) -> list[dict]:
    """The workspaces of an answer, whatever shape it comes in.

    ClickUp wraps the collection in a ``teams`` key; a plain list is read
    too, so a change of shape upstream does not break the sync.
    """
    if isinstance(answer, dict):
        answer = answer.get("teams")
    if not isinstance(answer, list):
        raise base.TokenError("bad_response", "clickup: the answer is not a list", 502)
    return [x for x in answer if isinstance(x, dict)]


def _tasks(answer: Any) -> list[dict]:
    """The tasks of an answer, whatever shape it comes in."""
    if isinstance(answer, dict):
        answer = answer.get("tasks")
    if not isinstance(answer, list):
        raise base.TokenError("bad_response", "clickup: the answer is not a list", 502)
    return [x for x in answer if isinstance(x, dict)]


def _user(answer: Any) -> dict:
    """The user of a single-object answer."""
    if isinstance(answer, dict):
        answer = answer.get("user")
    if not isinstance(answer, dict):
        raise base.TokenError("bad_response", "clickup: the answer is not an object", 502)
    return answer


def _status(task: dict) -> dict:
    status = task.get("status")
    return status if isinstance(status, dict) else {}


def _priority(task: dict) -> dict:
    priority = task.get("priority")
    return priority if isinstance(priority, dict) else {}


def _is_open(task: dict) -> bool:
    """Only the open tasks are kept: a task that is already done is history,
    not something to work on."""
    status = _status(task)
    kind = _text(status.get("type")).lower()
    if kind in ("closed", "archived"):
        return False
    return _text(status.get("status")).lower() not in CLOSED_STATUSAGES


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the account answers."""
    me = _user(_get(c, "/user"))
    name = _text(me.get("username"))
    email = _text(me.get("email"))
    if name and email:
        return f"{name} ({email})"
    return name or email or "ClickUp"


def _workspaces(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The workspaces the token can reach, and whether there were more than we
    read."""
    workspaces = _teams(_get(c, "/team"))
    workspaces = [w for w in workspaces if _text(w.get("id"))]
    return workspaces[:MAX_WORKSPACES], len(workspaces) > MAX_WORKSPACES


def _open_tasks(c: base.TokenClient, team_id: str) -> tuple[list[dict], bool]:
    """The open tasks of one workspace, and whether there were more than we
    read."""
    answer = _get(c, f"/team/{quote(team_id, safe='')}/task", {"page": 0})
    tasks = _tasks(answer)
    # A full page means there may be more behind it: say so, so nothing is
    # pruned as if the set were complete.
    more = len(tasks) >= LIMIT
    return [t for t in tasks if _is_open(t)][:LIMIT], more


def _workspace_item(workspace: dict) -> base.Item:
    """One workspace, as a vault document."""
    tid = _text(workspace.get("id"))
    name = _text(workspace.get("name")) or tid
    lines = [f"ClickUp workspace: {name}"]
    tags = ["clickup", "workspace"]
    return base.Item(kind="workspace", key=tid, title=name,
                     content="\n".join(lines),
                     url=f"https://app.clickup.com/{tid}",
                     updated=0,
                     tags=tuple(t for t in tags if t))


def _task_item(task: dict, workspace: dict) -> base.Item:
    """One open task, as a vault document."""
    tid = _text(task.get("id"))
    name = _text(task.get("name")) or tid
    workspace_name = _text(workspace.get("name"))
    status = _text(_status(task).get("status"))
    priority = _text(_priority(task).get("priority"))
    due = _moment(task.get("due_date"))
    link = _url(task.get("url"))
    lines = [f"ClickUp task: {name}"]
    if workspace_name:
        lines.append(f"workspace: {workspace_name}")
    if status:
        lines.append(f"status: {status}")
    if priority:
        lines.append(f"priority: {priority}")
    if due:
        lines.append(f"due: {due}")
    if link:
        lines.append(f"link: {link}")
    tags = ["clickup", "task"] + ([_slug(workspace_name)] if workspace_name else [])
    return base.Item(kind="task", key=tid, title=name,
                     content="\n".join(lines),
                     url=link,
                     updated=0,
                     tags=tuple(t for t in tags if t))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the workspaces and their open tasks, as vault documents."""
    workspaces, truncated = _workspaces(c)
    total = 0
    for workspace in workspaces:
        yield _workspace_item(workspace)
        tid = _text(workspace.get("id"))
        tasks, more = _open_tasks(c, tid)
        truncated = truncated or more
        for task in tasks[:LIMIT]:
            if total >= MAX_TASKS:
                truncated = True
                break
            yield _task_item(task, workspace)
            total += 1
        if total >= MAX_TASKS:
            break
    if truncated:
        # More was there than we read: say so, so nothing is pruned as if the
        # set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="clickup", name="ClickUp", auth="token", allowed_hosts=("api.clickup.com",),
        description="Workspaces and their open tasks",
        description_es="Espacios de trabajo y sus tareas abiertas",
        category="work", brand="#7B68EE",
        docs_url="https://developer.clickup.com/reference/authentication",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import workspaces and tasks into the vault",
                                        base.sync_action("clickup"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The token travels in one header (``Authorization: <token>``, without
    # the word Bearer, which is how ClickUp wants it) and nowhere else:
    # never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de API personal de ClickUp (ClickUp → Ajustes → Apps → Token de API personal) con permiso de lectura. Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en ClickUp.",
    token_help_en="Paste your ClickUp personal API token (ClickUp → Settings → Apps → Personal API token) with read permission. It is stored only in the system keychain. Read-only: nothing is ever written to ClickUp.",
))

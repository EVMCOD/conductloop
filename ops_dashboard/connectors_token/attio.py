"""Attio (API token) - read-only: your workspace, the objects it holds and
the lists you keep land in the vault as clean, searchable documents.

The credential is an **Attio API token** (Attio -> Settings -> Integrations
-> API access). It lives only in the OS keychain (``connector_tokens``): it
is never written to the database, never logged, never put in a URL and never
pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the workspace (``GET /self``), the objects (``GET /objects``) and the
lists (``GET /lists``).
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.attio.com/v2"
SELF_PATH = "/self"
OBJECTS_LIMIT = 25              # how many objects are read
LISTS_LIMIT = 25                 # how many lists are read
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("attio: the API token was rejected (401). Paste a valid Attio "
            "API token (Attio -> Settings -> Integrations -> API access) "
            "and make sure it has not been revoked.")
AUTH_403 = ("attio: the token was accepted but may not read this (403). "
            "Check that the token belongs to this workspace and that it has "
            "not been revoked.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET an Attio resource and map its failures to the kit's errors.

    Attio answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "attio: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "attio: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"attio: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"attio: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "attio: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _label(value: Any) -> str:
    """A name, whatever shape the provider sends it in.

    Some fields arrive as a plain string and some as an object with a
    ``name``; both have to read as a name in a document.
    """
    if isinstance(value, dict):
        for key in ("name", "title", "id"):
            inner = _text(value.get(key))
            if inner:
                return inner
        return ""
    return _text(value)


def _ts(value: Any) -> int:
    """Attio sends ISO timestamps (``2024-01-20T10:00:00Z``)."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    s = _text(value)
    if not s:
        return 0
    try:
        return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def _moment(value: Any) -> str:
    """A timestamp, as a readable moment in UTC."""
    ts = _ts(value)
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")


def _rows(answer: Any, what: str) -> list[dict]:
    """The rows of an Attio list, whatever shape the answer comes in.

    Attio answers with the rows under ``data``; the name of the resource
    (``objects``, ``lists``) and a plain list are read too, so a change of
    shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get("data")
        if rows is None:
            rows = answer.get(what)
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"attio: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _workspace(answer: Any) -> dict:
    """The workspace, whether Attio nests it or not."""
    if isinstance(answer, dict):
        inner = answer.get("workspace")
        if isinstance(inner, dict):
            return inner
        return answer
    return {}


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the workspace answers."""
    workspace = _workspace(_get(c, SELF_PATH))
    name = _text(workspace.get("name"))
    return f"Attio ({name})" if name else "Attio"


def _workspace_item(answer: Any) -> base.Item | None:
    """The workspace, as a vault document."""
    workspace = _workspace(answer)
    wid = _text(workspace.get("id"))
    name = _text(workspace.get("name"))
    if not wid and not name:
        return None
    lines = [f"Attio workspace {name or wid}"]
    for label, value in (("id", wid),
                         ("name", name),
                         ("created at", _moment(workspace.get("created_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="workspace", key=wid or name, title=name or f"Workspace {wid}",
                     content="\n".join(lines),
                     updated=_ts(workspace.get("created_at")),
                     tags=("attio", "workspace"))


def _object_item(row: dict) -> base.Item | None:
    """One object of the workspace, as a vault document."""
    oid = _text(row.get("id")) or _text(row.get("api_slug"))
    name = _text(row.get("name")) or _text(row.get("singular")) or _text(row.get("plural"))
    if not oid and not name:
        return None
    lines = [f"Attio object {name or oid}"]
    for label, value in (("id", oid),
                         ("name", name),
                         ("plural", _text(row.get("plural"))),
                         ("api slug", _text(row.get("api_slug"))),
                         ("description", _text(row.get("description"))),
                         ("created at", _moment(row.get("created_at"))),
                         ("updated at", _moment(row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="object", key=oid or name, title=name or f"Object {oid}",
                     content="\n".join(lines),
                     updated=_ts(row.get("updated_at")) or _ts(row.get("created_at")),
                     tags=("attio", "object"))


def _list_item(row: dict) -> base.Item | None:
    """One list, as a vault document."""
    lid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not lid and not name:
        return None
    lines = [f"Attio list {name or lid}"]
    for label, value in (("id", lid),
                         ("name", name),
                         ("parent object", _text(row.get("parent_object"))),
                         ("workspace", _text(row.get("workspace_id"))),
                         ("created at", _moment(row.get("created_at"))),
                         ("updated at", _moment(row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="list", key=lid or name, title=name or f"List {lid}",
                     content="\n".join(lines),
                     updated=_ts(row.get("updated_at")) or _ts(row.get("created_at")),
                     tags=("attio", "list"))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the workspace, its objects and its lists, as vault
    documents."""
    answer = _get(c, SELF_PATH)
    item = _workspace_item(answer)
    if item is not None:
        yield item

    rows = _rows(_get(c, "/objects"), "objects")
    for row in rows[:OBJECTS_LIMIT]:
        item = _object_item(row)
        if item is not None:
            yield item
    if len(rows) >= OBJECTS_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    rows = _rows(_get(c, "/lists"), "lists")
    for row in rows[:LISTS_LIMIT]:
        item = _list_item(row)
        if item is not None:
            yield item
    if len(rows) >= LISTS_LIMIT:
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the workspace, its objects and its lists into the vault",
                             base.sync_action("attio"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="attio", name="Attio", auth="token",
        allowed_hosts=("api.attio.com",),
        description="Your Attio workspace, the objects it holds and the lists you keep",
        description_es="Tu espacio de trabajo de Attio, los objetos que contiene y las listas que mantienes",
        category="work", brand="#1E1B4B",
        docs_url="https://docs.attio.com/rest-api/overview",
        actions=ACTIONS),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de API de Attio (Attio -> Ajustes -> Integraciones -> Acceso a la API). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Attio.",
    token_help_en="Paste your Attio API token (Attio -> Settings -> Integrations -> API access). It is stored only in the system keychain. Read-only: nothing is ever written to Attio.",
))

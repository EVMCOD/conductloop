"""Tinybird (API token) - read-only: the datasources of the workspace and its
pipes land in the vault as clean, searchable documents.

The credential is a **Tinybird API token** (Tinybird -> Account settings ->
API tokens). It lives only in the OS keychain (``connector_tokens``): it is
never written to the database, never logged, never put in a URL and never
pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the datasources of the workspace (``GET /datasources``) and its pipes
(``GET /pipes``).
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.tinybird.co/v0"
DATASOURCES_PATH = "/datasources"
PIPES_PATH = "/pipes"
DATASOURCES_LIMIT = 25            # how many datasources are read
PIPES_LIMIT = 25                  # how many pipes are read
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("tinybird: the API token was rejected (401). Paste a valid "
            "Tinybird API token (Tinybird -> Account settings -> API tokens) "
            "and make sure it has not been revoked.")
AUTH_403 = ("tinybird: the token was accepted but may not read this (403). "
            "Make sure the token belongs to a workspace that can read these "
            "resources and that it has not expired.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Tinybird resource and map its failures to the kit's errors.

    Tinybird answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "tinybird: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "tinybird: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"tinybird: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"tinybird: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "tinybird: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """Tinybird sends ISO timestamps (``2024-01-20T10:00:00Z``)."""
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


def _flag(value: Any) -> bool:
    """A boolean flag, whatever shape it comes in.

    Tinybird answers with a real boolean; a string is read too, so a change
    of shape upstream does not turn an active pipe into an inactive one.
    """
    if isinstance(value, bool):
        return value
    return _text(value).lower() == "true"


def _rows(answer: Any, what: str) -> list[dict]:
    """The rows of a Tinybird list, whatever shape the answer comes in.

    Tinybird answers with a plain list; a list wrapped in an object is read
    too, so a change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        for key in ("data", what, "datasources", "pipes"):
            inner = answer.get(key)
            if isinstance(inner, list):
                rows = inner
                break
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"tinybird: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _columns(row: dict) -> str:
    """The columns of a datasource, as a readable list of names."""
    columns = row.get("columns")
    if not isinstance(columns, list):
        return ""
    names = []
    for column in columns:
        if isinstance(column, dict):
            name = _text(column.get("name"))
            kind = _text(column.get("type"))
            names.append(f"{name} ({kind})" if name and kind else (name or kind))
        else:
            names.append(_text(column))
    return ", ".join(n for n in names if n)


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the datasources
    answer."""
    rows = _rows(_get(c, DATASOURCES_PATH), "datasources")
    if rows:
        return f"Tinybird ({len(rows)} datasource{'s' if len(rows) != 1 else ''})"
    return "Tinybird (no datasources)"


def _datasource_item(row: dict) -> base.Item | None:
    """One datasource, as a vault document.

    The token of the datasource is never copied into the document: it is a
    secret of the provider, and the vault is not where it belongs.
    """
    name = _text(row.get("name"))
    if not name:
        return None
    lines = [f"Tinybird datasource {name}"]
    for label, value in (("name", name),
                         ("columns", _columns(row)),
                         ("rows", _text(row.get("rows"))),
                         ("type", _text(row.get("type"))),
                         ("active", "yes" if _flag(row.get("active")) else "no"),
                         ("created at", _moment(row.get("created"))),
                         ("last update", _moment(row.get("last_update")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="datasource", key=name, title=name,
                     content="\n".join(lines),
                     updated=_ts(row.get("last_update")) or _ts(row.get("created")),
                     tags=("tinybird", "datasource"))


def _pipe_item(row: dict) -> base.Item | None:
    """One pipe, as a vault document."""
    name = _text(row.get("name"))
    if not name:
        return None
    lines = [f"Tinybird pipe {name}"]
    for label, value in (("name", name),
                         ("description", _text(row.get("description"))),
                         ("datasource", _text(row.get("datasource"))),
                         ("type", _text(row.get("type"))),
                         ("active", "yes" if _flag(row.get("active")) else "no")):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="pipe", key=name, title=name,
                     content="\n".join(lines),
                     tags=("tinybird", "pipe"))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the datasources of the workspace and its pipes, as vault
    documents."""
    datasources = _rows(_get(c, DATASOURCES_PATH), "datasources")
    for row in datasources[:DATASOURCES_LIMIT]:
        item = _datasource_item(row)
        if item is not None:
            yield item
    if len(datasources) > DATASOURCES_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    pipes = _rows(_get(c, PIPES_PATH), "pipes")
    for row in pipes[:PIPES_LIMIT]:
        item = _pipe_item(row)
        if item is not None:
            yield item
    if len(pipes) > PIPES_LIMIT:
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the datasources and the pipes into the vault",
                             base.sync_action("tinybird"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="tinybird", name="Tinybird", auth="token",
        allowed_hosts=("api.tinybird.co",),
        description="Your Tinybird datasources and the pipes that read them",
        description_es="Tus datasources de Tinybird y las pipes que los leen",
        category="work", brand="#F5C518",
        docs_url="https://www.tinybird.co/docs/api/introduction",
        actions=ACTIONS),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de API de Tinybird (Tinybird -> Ajustes de la cuenta -> Tokens de API). Se guarda solo en el llavero del sistema y viaja solo en la cabecera Authorization: Bearer. Solo lectura: nunca se escribe nada en Tinybird.",
    token_help_en="Paste your Tinybird API token (Tinybird -> Account settings -> API tokens). It is stored only in the system keychain and travels only in the Authorization: Bearer header. Read-only: nothing is ever written to Tinybird.",
))

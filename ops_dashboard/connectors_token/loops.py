"""Loops (API key) - read-only: the mailing lists of the account and the
transactional email templates land in the vault as clean, searchable
documents.

The credential is a **Loops API key** (Loops -> Settings -> API keys). It
lives only in the OS keychain (``connector_tokens``): it is never written to
the database, never logged, never put in a URL and never pasted into a
document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the key itself is checked (``GET /api-key``), the mailing lists
(``GET /lists``) and the transactional templates (``GET /transactional``).
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://app.loops.so/api/v1"
KEY_PATH = "/api-key"
LISTS_PATH = "/lists"
TRANSACTIONAL_PATH = "/transactional"
LISTS_LIMIT = 25                  # how many mailing lists are read
TEMPLATES_LIMIT = 25              # how many transactional templates are read
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("loops: the API key was rejected (401). Paste a valid Loops API "
            "key (Loops -> Settings -> API keys) and make sure it has not "
            "been revoked.")
AUTH_403 = ("loops: the key was accepted but may not read this (403). Check "
            "that the key belongs to this account and that it has not been "
            "revoked.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Loops resource and map its failures to the kit's errors.

    Loops answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "loops: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "loops: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"loops: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"loops: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "loops: the answer is not JSON", 502) from None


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
    """Loops sends ISO timestamps (``2024-01-20T10:00:00Z``)."""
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
    """The rows of a Loops list, whatever shape the answer comes in.

    Loops answers with the rows under ``data``; the name of the resource
    (``lists``, ``transactional``) and a plain list are read too, so a change
    of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        for key in ("data", what):
            inner = answer.get(key)
            if isinstance(inner, list):
                rows = inner
                break
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"loops: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the API answers."""
    answer = _get(c, KEY_PATH)
    if isinstance(answer, dict) and answer.get("success") is False:
        raise base.TokenError("unauthorized", AUTH_401, 401)
    return "Loops"


def _list_item(row: dict) -> base.Item | None:
    """One mailing list, as a vault document."""
    lid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not lid and not name:
        return None
    lines = [f"Loops mailing list {name or lid}"]
    for label, value in (("id", lid),
                         ("name", name),
                         ("created at", _moment(row.get("created_at"))),
                         ("updated at", _moment(row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="list", key=lid or name, title=name or f"List {lid}",
                     content="\n".join(lines),
                     updated=_ts(row.get("updated_at")) or _ts(row.get("created_at")),
                     tags=("loops", "list"))


def _template_item(row: dict) -> base.Item | None:
    """One transactional template, as a vault document."""
    tid = _text(row.get("id"))
    name = _text(row.get("name")) or _text(row.get("subject"))
    if not tid and not name:
        return None
    lines = [f"Loops transactional template {name or tid}"]
    for label, value in (("id", tid),
                         ("name", _text(row.get("name"))),
                         ("subject", _text(row.get("subject"))),
                         ("from email", _text(row.get("from_email"))),
                         ("created at", _moment(row.get("created_at"))),
                         ("updated at", _moment(row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="template", key=tid or name, title=name or f"Template {tid}",
                     content="\n".join(lines),
                     updated=_ts(row.get("updated_at")) or _ts(row.get("created_at")),
                     tags=("loops", "template"))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the mailing lists and the transactional templates, as vault
    documents."""
    rows = _rows(_get(c, LISTS_PATH), "lists")
    for row in rows[:LISTS_LIMIT]:
        item = _list_item(row)
        if item is not None:
            yield item
    if len(rows) >= LISTS_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    rows = _rows(_get(c, TRANSACTIONAL_PATH), "transactional")
    for row in rows[:TEMPLATES_LIMIT]:
        item = _template_item(row)
        if item is not None:
            yield item
    if len(rows) >= TEMPLATES_LIMIT:
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the mailing lists and the transactional templates into the vault",
                             base.sync_action("loops"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="loops", name="Loops", auth="token",
        allowed_hosts=("app.loops.so",),
        description="Your Loops mailing lists and your transactional email templates",
        description_es="Tus listas de correo de Loops y tus plantillas de correo transaccional",
        category="marketing", brand="#F26B5B",
        docs_url="https://loops.so/docs/api-reference/introduction",
        actions=ACTIONS),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu clave de API de Loops (Loops -> Ajustes -> Claves de API). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Loops.",
    token_help_en="Paste your Loops API key (Loops -> Settings -> API keys). It is stored only in the system keychain. Read-only: nothing is ever written to Loops.",
))

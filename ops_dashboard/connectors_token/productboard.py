"""Productboard (API token) - read-only: the features of your roadmap and the
notes your customers leave land in the vault as clean, searchable documents.

The credential is a **Productboard API token** (Productboard -> Settings ->
Integrations -> API tokens). It lives only in the OS keychain
(``connector_tokens``): it is never written to the database, never logged,
never put in a URL and never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body. The
``X-Version`` header that the Productboard API wants is not a secret: it says
which version of the API is being asked for, and it travels with every
request.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the features (``GET /features``) and the customer notes
(``GET /notes``).
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.productboard.com"
# The version of the Productboard API the connector asks for. It is not a
# secret: it says which shape of the answer is expected.
VERSION_HEADER = {"Accept": "application/json", "X-Version": "1"}
FEATURES_LIMIT = 25              # how many features are read
NOTES_LIMIT = 25                 # how many customer notes are read
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("productboard: the API token was rejected (401). Paste a valid "
            "Productboard API token (Productboard -> Settings -> "
            "Integrations -> API tokens) and make sure it has not been "
            "revoked.")
AUTH_403 = ("productboard: the token was accepted but may not read this "
            "(403). Check that the token belongs to this workspace and that "
            "it has not been revoked.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Productboard resource and map its failures to the kit's errors.

    Productboard answers with a JSON body and a status code; the kit speaks
    in error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params, headers=VERSION_HEADER)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "productboard: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "productboard: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"productboard: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"productboard: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "productboard: the answer is not JSON", 502) from None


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
    """Productboard sends ISO timestamps (``2024-01-20T10:00:00Z``)."""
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
    """The rows of a Productboard list, whatever shape the answer comes in.

    Productboard answers with the rows under ``data``; the name of the
    resource (``features``, ``notes``) and a plain list are read too, so a
    change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get("data")
        if rows is None:
            rows = answer.get(what)
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"productboard: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _state(value: Any) -> str:
    """The state of a feature, as a word."""
    return _text(value).lower().replace("_", " ")
def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the features answer."""
    features = _rows(_get(c, "/features"), "features")
    if not features:
        return "Productboard"
    return f"Productboard ({len(features)} features)"


def _feature_item(row: dict) -> base.Item | None:
    """One feature of the roadmap, as a vault document."""
    fid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not fid and not name:
        return None
    state = _state(row.get("state"))
    lines = [f"Productboard feature {name or fid}"]
    for label, value in (("id", fid),
                         ("name", name),
                         ("description", _text(row.get("description"))),
                         ("state", state),
                         ("roadmap", _label(row.get("roadmap"))),
                         ("created at", _moment(row.get("createdAt")
                                                or row.get("created_at"))),
                         ("updated at", _moment(row.get("updatedAt")
                                                or row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    title = f"{name or fid} · {state}" if state else (name or f"Feature {fid}")
    return base.Item(kind="feature", key=fid or name, title=title,
                     content="\n".join(lines),
                     url=_text(row.get("url")),
                     updated=_ts(row.get("updatedAt") or row.get("updated_at"))
                     or _ts(row.get("createdAt") or row.get("created_at")),
                     tags=("productboard", "feature", state) if state
                     else ("productboard", "feature"))


def _note_item(row: dict) -> base.Item | None:
    """One customer note, as a vault document."""
    nid = _text(row.get("id"))
    title = _text(row.get("title")) or _text(row.get("name"))
    if not nid and not title:
        return None
    lines = [f"Productboard note {title or nid}"]
    for label, value in (("id", nid),
                         ("title", title),
                         ("content", _text(row.get("content") or row.get("text"))),
                         ("customer", _label(row.get("user") or row.get("customer"))),
                         ("author", _label(row.get("author"))),
                         ("created at", _moment(row.get("createdAt")
                                                or row.get("created_at"))),
                         ("updated at", _moment(row.get("updatedAt")
                                                or row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="note", key=nid or title, title=title or f"Note {nid}",
                     content="\n".join(lines),
                     updated=_ts(row.get("updatedAt") or row.get("updated_at"))
                     or _ts(row.get("createdAt") or row.get("created_at")),
                     tags=("productboard", "note"))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the features and the customer notes, as vault documents."""
    rows = _rows(_get(c, "/features"), "features")
    for row in rows[:FEATURES_LIMIT]:
        item = _feature_item(row)
        if item is not None:
            yield item
    if len(rows) >= FEATURES_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    rows = _rows(_get(c, "/notes"), "notes")
    for row in rows[:NOTES_LIMIT]:
        item = _note_item(row)
        if item is not None:
            yield item
    if len(rows) >= NOTES_LIMIT:
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the roadmap features and the customer notes into the vault",
                             base.sync_action("productboard"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="productboard", name="Productboard", auth="token",
        allowed_hosts=("api.productboard.com",),
        description="Your Productboard roadmap features and the notes your customers leave",
        description_es="Tus funcionalidades de la hoja de ruta de Productboard y las notas de tus clientes",
        category="work", brand="#0B6EDB",
        docs_url="https://developers.productboard.com/",
        actions=ACTIONS),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de API de Productboard (Productboard -> Ajustes -> Integraciones -> Tokens de API). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Productboard.",
    token_help_en="Paste your Productboard API token (Productboard -> Settings -> Integrations -> API tokens). It is stored only in the system keychain. Read-only: nothing is ever written to Productboard.",
))

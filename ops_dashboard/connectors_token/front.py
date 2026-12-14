"""Front (API token) - read-only: the shared inboxes of your team and the
conversations that go through them land in the vault as clean, searchable
documents.

The credential is a **Front API token** (Front -> Settings -> Developers ->
API tokens). It lives only in the OS keychain (``connector_tokens``): it is
never written to the database, never logged, never put in a URL and never
pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the inboxes (``GET /inboxes``) and the recent conversations
(``GET /conversations``).
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api2.frontapp.com"
INBOXES_LIMIT = 25               # how many inboxes are read
CONVERSATIONS_LIMIT = 25         # how many recent conversations are read
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("front: the API token was rejected (401). Paste a valid Front "
            "API token (Front -> Settings -> Developers -> API tokens) and "
            "make sure it has not been revoked.")
AUTH_403 = ("front: the token was accepted but may not read this (403). "
            "Check that the token belongs to this workspace and that it has "
            "not been revoked.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Front resource and map its failures to the kit's errors.

    Front answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "front: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "front: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"front: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"front: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "front: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _label(value: Any) -> str:
    """A name, whatever shape the provider sends it in.

    Some fields arrive as a plain string and some as an object with a
    ``name``; both have to read as a name in a document.
    """
    if isinstance(value, dict):
        for key in ("name", "email", "id"):
            inner = _text(value.get(key))
            if inner:
                return inner
        return ""
    return _text(value)


def _ts(value: Any) -> int:
    """Front sends ISO timestamps (``2024-01-20T10:00:00Z``)."""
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
    """The rows of a Front list, whatever shape the answer comes in.

    Front answers with a plain list; a dict with the rows under the name
    of the resource (``inboxes``, ``conversations``) or under ``data`` is
    read too, so a change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get(what)
        if rows is None:
            rows = answer.get("data")
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"front: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _state(value: Any) -> str:
    """The state of a conversation, as a word."""
    return _text(value).lower().replace("_", " ")


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the inboxes answer."""
    inboxes = _rows(_get(c, "/inboxes"), "inboxes")
    if not inboxes:
        return "Front"
    return f"Front ({len(inboxes)} inboxes)"


def _inbox_item(row: dict) -> base.Item | None:
    """One shared inbox, as a vault document."""
    iid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not iid and not name:
        return None
    lines = [f"Front inbox {name or iid}"]
    for label, value in (("id", iid),
                         ("name", name),
                         ("address", _text(row.get("address"))),
                         ("team", _text(row.get("team_id"))),
                         ("created at", _moment(row.get("created_at"))),
                         ("updated at", _moment(row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="inbox", key=iid or name, title=name or f"Inbox {iid}",
                     content="\n".join(lines),
                     updated=_ts(row.get("updated_at")) or _ts(row.get("created_at")),
                     tags=("front", "inbox"))


def _conversation_item(row: dict, inboxes: dict[str, str]) -> base.Item | None:
    """One conversation, as a vault document."""
    cid = _text(row.get("id"))
    subject = _text(row.get("subject"))
    if not cid and not subject:
        return None
    state = _state(row.get("state"))
    inbox_id = _text(row.get("inbox_id"))
    lines = [f"Front conversation {subject or cid}"]
    for label, value in (("id", cid),
                         ("subject", subject),
                         ("state", state),
                         ("inbox", inboxes.get(inbox_id, "") or inbox_id),
                         ("assignee", _label(row.get("assignee"))),
                         ("customer", _label(row.get("customer"))),
                         ("tags", ", ".join(_text(t) for t in row.get("tags") or []
                                            if _text(t))),
                         ("created at", _moment(row.get("created_at"))),
                         ("updated at", _moment(row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    title = f"{subject or cid} · {state}" if state else (subject or f"Conversation {cid}")
    return base.Item(kind="conversation", key=cid or subject, title=title,
                     content="\n".join(lines),
                     updated=_ts(row.get("updated_at")) or _ts(row.get("created_at")),
                     tags=("front", "conversation", state) if state
                     else ("front", "conversation"))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the inboxes and the recent conversations, as vault
    documents."""
    rows = _rows(_get(c, "/inboxes"), "inboxes")
    inboxes: dict[str, str] = {}
    for row in rows[:INBOXES_LIMIT]:
        item = _inbox_item(row)
        if item is not None:
            yield item
        iid = _text(row.get("id"))
        if iid:
            inboxes[iid] = _text(row.get("name")) or iid
    if len(rows) >= INBOXES_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    rows = _rows(_get(c, "/conversations"), "conversations")
    for row in rows[:CONVERSATIONS_LIMIT]:
        item = _conversation_item(row, inboxes)
        if item is not None:
            yield item
    if len(rows) >= CONVERSATIONS_LIMIT:
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the shared inboxes and the recent conversations into the vault",
                             base.sync_action("front"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="front", name="Front", auth="token",
        allowed_hosts=("api2.frontapp.com",),
        description="Your Front shared inboxes and the conversations that go through them",
        description_es="Tus bandejas compartidas de Front y las conversaciones que pasan por ellas",
        category="work", brand="#1F3B73",
        docs_url="https://developers.front.com/",
        actions=ACTIONS),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de API de Front (Front -> Ajustes -> Desarrolladores -> Tokens de API). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Front.",
    token_help_en="Paste your Front API token (Front -> Settings -> Developers -> API tokens). It is stored only in the system keychain. Read-only: nothing is ever written to Front.",
))

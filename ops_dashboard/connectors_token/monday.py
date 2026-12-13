"""Monday.com (API v2 token) — read-only: the boards of the account and
their recent items land in the vault as clean, searchable documents.

The credential is a **Monday.com API v2 personal token**: a token that
belongs to one account and to the scopes that account granted. It lives only
in the OS keychain (``connector_tokens``): it is never written to the
database, never logged, never put in a URL and never pasted into a document.

The token travels in one header, ``Authorization: <token>`` (Monday asks for
the raw token, with no scheme), and nowhere else: not in the query string,
not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``. The GraphQL it sends is always a query: there is not a single
mutation in this file.

Sync: the 10 first boards of the account and the 25 first items of each of
them (id, name, state, updated at).
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.monday.com/v2"
BOARDS_LIMIT = 10                 # how many boards are read
ITEMS_LIMIT = 25                  # how many items of each board are read

# The connection test and the sync. Both are queries: Monday only accepts a
# mutation with a token that may write, and this connector never sends one.
Q_ME = "query Me { me { id name email } }"
Q_BOARDS = (f"query Boards {{ boards(limit: {BOARDS_LIMIT}) {{ id name state "
            f"items_page(limit: {ITEMS_LIMIT}) {{ items {{ id name state updated_at }} }} }} }}")

# The failures a user can fix by themselves. The token is never part of the
# message: a message can end up in a log, in the audit trail or on screen.
AUTH_HELP = {
    401: ("monday: the API token was rejected (401). Paste a valid Monday.com "
          "API v2 token (monday.com → Avatar → Developers → My access tokens) "
          "and make sure it is not revoked."),
    403: ("monday: the token was accepted but may not read this (403). Give "
          "the token the permission to read the boards it must read, and make "
          "sure it has not expired."),
}
AUTH_GRAPHQL = ("monday: the API token was rejected. Paste a valid Monday.com "
                "API v2 token (monday.com → Avatar → Developers → My access "
                "tokens) and make sure it is not revoked.")


def _is_auth_error(message: str) -> bool:
    """Whether a GraphQL error is about the credential and not about the query."""
    m = message.lower()
    return any(word in m for word in ("auth", "token", "permission", "forbidden", "unauthorized"))


def _gql(c: base.TokenClient, op: str, query: str) -> dict:
    """Send a GraphQL **query** to Monday and map its failures to the kit's
    errors.

    Monday answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("POST", API, json={"operationName": op, "query": query, "variables": {}})
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "monday: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"monday: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"monday: HTTP {r.status_code}", 502)
    try:
        res = r.json()
    except ValueError:
        raise base.TokenError("bad_response", "monday: the answer is not JSON", 502) from None
    if not isinstance(res, dict):
        raise base.TokenError("bad_response", "monday: the answer is not JSON", 502)
    errs = res.get("errors")
    if isinstance(errs, list) and errs:
        first = errs[0] if isinstance(errs[0], dict) else {}
        message = str(first.get("message") or "")
        if _is_auth_error(message):
            raise base.TokenError("unauthorized", AUTH_GRAPHQL, 401)
        raise base.TokenError("graphql_error", base.clean_text(message, 200), 502)
    message = str(res.get("error_message") or "")
    if message:
        if _is_auth_error(message):
            raise base.TokenError("unauthorized", AUTH_GRAPHQL, 401)
        raise base.TokenError("graphql_error", base.clean_text(message, 200), 502)
    data = res.get("data")
    return data if isinstance(data, dict) else {}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Monday sends ISO timestamps (``2024-05-01T10:00:00.000Z``)."""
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


def _boards(answer: Any) -> list[dict]:
    """The boards of an answer, whatever shape it comes in.

    Monday answers with a ``boards`` list; a plain list is read too, so a
    change of shape upstream does not break the sync.
    """
    if isinstance(answer, dict):
        answer = answer.get("boards")
    if not isinstance(answer, list):
        raise base.TokenError("bad_response", "monday: the boards answer is not a list", 502)
    return [b for b in answer if isinstance(b, dict)]


def _items(board: dict) -> list[dict]:
    """The items of a board, whatever shape they come in."""
    page = board.get("items_page")
    page = page if isinstance(page, dict) else {}
    items = page.get("items")
    if not isinstance(items, list):
        return []
    return [i for i in items if isinstance(i, dict)]


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and Monday answers."""
    me = _gql(c, "Me", Q_ME).get("me") or {}
    me = me if isinstance(me, dict) else {}
    name = _text(me.get("name"))
    email = _text(me.get("email"))
    return name or email or "Monday.com"


def _board_item(board: dict) -> base.Item:
    """One board, as a vault document."""
    bid = _text(board.get("id"))
    name = _text(board.get("name"))
    state = _text(board.get("state"))
    items = _items(board)
    lines = [f"Monday board {bid}"]
    for label, value in (("board id", bid), ("name", name), ("state", state),
                         ("items", str(len(items)))):
        if value:
            lines.append(f"{label}: {value}")
    tags = ["monday", "board"]
    if state:
        tags.append(_slug(state))
    return base.Item(kind="board", key=bid, title=name or f"Board {bid}",
                     content="\n".join(lines), tags=tuple(tags))


def _item_item(item: dict, board: dict) -> base.Item:
    """One board item, as a vault document."""
    iid = _text(item.get("id"))
    name = _text(item.get("name"))
    state = _text(item.get("state"))
    board_id = _text(board.get("id"))
    board_name = _text(board.get("name"))
    updated = _ts(item.get("updated_at"))
    lines = [f"Monday item {iid}"]
    for label, value in (("item id", iid), ("name", name), ("state", state),
                         ("board", f"{board_name} ({board_id})" if board_id else board_name),
                         ("updated", _moment(item.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    tags = ["monday", "item"]
    if state:
        tags.append(_slug(state))
    if board_name:
        tags.append(_slug(board_name))
    return base.Item(kind="item", key=iid, title=name or f"Item {iid}",
                     content="\n".join(lines), updated=updated, tags=tuple(tags[:10]))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the boards and their recent items, as vault documents."""
    boards = _boards(_gql(c, "Boards", Q_BOARDS))
    for board in boards[:BOARDS_LIMIT]:
        bid = _text(board.get("id"))
        if not bid:
            continue
        yield _board_item(board)
        for item in _items(board)[:ITEMS_LIMIT]:
            if _text(item.get("id")):
                yield _item_item(item, board)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="monday", name="Monday", auth="token", allowed_hosts=("api.monday.com",),
        description="Boards and items of your Monday.com workspace",
        description_es="Tableros y elementos de tu espacio de trabajo de Monday.com",
        category="work", brand="#FF3D57",
        docs_url="https://developer.monday.com/api-reference/docs/authentication",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import boards and items into the vault",
                                        base.sync_action("monday"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The token travels in one header (``Authorization: <token>``, no scheme:
    # that is what Monday asks for) and nowhere else: never in a URL, never
    # in the body, never in a document.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de la API v2 de Monday.com (monday.com → Avatar → Desarrolladores → Mis tokens de acceso). El token viaja solo en la cabecera Authorization y se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Monday.com.",
    token_help_en="Paste your Monday.com API v2 token (monday.com → Avatar → Developers → My access tokens). The token travels only in the Authorization header and is stored only in the system keychain. Read-only: nothing is ever written to Monday.com.",
))

"""Miro (access token) - read-only: the boards of your workspace and the
metadata of each board land in the vault as clean, searchable documents.

The credential is a **Miro access token** (Miro -> Settings -> Your apps ->
Your app -> Token). It lives only in the OS keychain (``connector_tokens``):
it is never written to the database, never logged, never put in a URL and
never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the boards of the workspace (``GET /v2/boards``) and the metadata of
each of them (``GET /v2/boards/{board_id}``): what the board is called, what
it is for, who owns it, when it was last touched.
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from .. import connector_registry as registry
from . import base

API = "https://api.miro.com/v2"
BOARDS_LIMIT = 25               # how many boards are read
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("miro: the access token was rejected (401). Paste a valid Miro "
            "access token (Miro -> Settings -> Your apps -> Your app -> "
            "Token) and make sure it has not been revoked.")
AUTH_403 = ("miro: the token was accepted but may not read this (403). "
            "Check that the token belongs to this team, that it has not "
            "been revoked and that it can read the boards.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Miro resource and map its failures to the kit's errors.

    Miro answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "miro: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "miro: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"miro: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"miro: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "miro: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """Miro sends ISO timestamps (``2024-01-10T09:00:00Z``)."""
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
    """The rows of a Miro list, whatever shape the answer comes in.

    Miro answers with the rows under ``data``; a plain list is read too, so
    a change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get("data")
        if rows is None:
            rows = answer.get(what)
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"miro: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _more_pages(answer: Any) -> bool:
    """Whether there are more boards than the page that was read.

    Miro answers with the next page under ``cursor``: a cursor means there
    is more behind, so nothing is pruned as if the set were complete.
    """
    if not isinstance(answer, dict):
        return False
    return bool(answer.get("cursor"))


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the boards answer."""
    boards = _rows(_get(c, "/boards"), "boards")
    if not boards:
        return "Miro"
    return f"Miro ({len(boards)} boards)"


def _board_item(row: dict, detail: dict | None) -> base.Item | None:
    """One board, as a vault document.

    The board of the list and the metadata of the board are merged: the
    metadata is what the list does not show (the owner, the team, the
    tags), the list is what the metadata does not repeat.
    """
    board = dict(row)
    if detail:
        for k, v in detail.items():
            if v not in (None, "", [], {}):
                board[k] = v
    bid = _text(board.get("id"))
    name = _text(board.get("name"))
    if not bid and not name:
        return None
    owner = board.get("createdBy")
    owner = _text(owner.get("name")) if isinstance(owner, dict) else _text(owner)
    team = board.get("team")
    team = _text(team.get("name")) if isinstance(team, dict) else _text(team)
    tags = board.get("tags")
    tags = [_text(t) for t in tags] if isinstance(tags, list) else []
    link = _text(board.get("viewLink"))
    lines = [f"Miro board {bid or name}"]
    for label, value in (("id", bid),
                         ("name", name),
                         ("description", _text(board.get("description"))),
                         ("owner", owner),
                         ("team", team),
                         ("tags", ", ".join(t for t in tags if t)),
                         ("view link", link),
                         ("created at", _moment(board.get("createdAt"))),
                         ("modified at", _moment(board.get("modifiedAt")))):
        if value:
            lines.append(f"{label}: {value}")
    title = name or f"Board {bid}"
    return base.Item(kind="board", key=bid or name, title=title,
                     content="\n".join(lines),
                     url=link if link.startswith("https://") else "",
                     updated=_ts(board.get("modifiedAt")) or _ts(board.get("createdAt")),
                     tags=tuple(t for t in ("miro", "board", team.lower()) if t)[:10])


def _board_detail(c: base.TokenClient, board_id: str) -> dict | None:
    """The metadata of one board, or nothing when it cannot be read.

    A board that was deleted between the list and this call must not stop
    the whole sync: the board of the list is still worth a document.
    """
    try:
        answer = _get(c, f"/boards/{quote(board_id)}")
    except base.TokenError as e:
        if e.code == "unauthorized":
            raise
        return None
    return answer if isinstance(answer, dict) else None


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the boards of the workspace and their metadata, as vault
    documents."""
    answer = _get(c, "/boards")
    rows = _rows(answer, "boards")
    for row in rows[:BOARDS_LIMIT]:
        bid = _text(row.get("id"))
        detail = _board_detail(c, bid) if bid else None
        item = _board_item(row, detail)
        if item is not None:
            yield item
    if _more_pages(answer) or len(rows) >= BOARDS_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the boards of the workspace into the vault",
                             base.sync_action("miro"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="miro", name="Miro", auth="token", allowed_hosts=("api.miro.com",),
        description="The boards of your Miro workspace and their metadata",
        description_es="Las pizarras de tu espacio de trabajo de Miro y sus metadatos",
        category="work", brand="#FFD02F",
        docs_url="https://developers.miro.com/reference",
        actions=ACTIONS),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de acceso de Miro (Miro -> Ajustes -> Tus apps -> Tu app -> Token). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Miro.",
    token_help_en="Paste your Miro access token (Miro -> Settings -> Your apps -> Your app -> Token). It is stored only in the system keychain. Read-only: nothing is ever written to Miro.",
))

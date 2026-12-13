"""Trello (API key + token) — read-only: your open boards and their open
cards land in the vault as clean, searchable documents.

The credential is a **Trello key and token pair**: the key identifies the
integration, the token is the secret that belongs to one person. The two
travel in a single paste — ``<key>:<token>`` — and the whole thing lives only
in the OS keychain (``connector_tokens``): it is never written to the
database, never logged, never put in a URL and never pasted into a document.

The pair travels as HTTP Basic credentials (the key as the user, the token as
the password), which is one of the two ways Trello accepts authentication.
The other way — ``?key=…&token=…`` in the query string — is not used here: a
URL ends up in logs, in error messages and in the proxy history, and a secret
that lives there is a secret that leaks.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: your open boards and, for each of them, its open cards.
"""
from __future__ import annotations

import base64
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.trello.com/1"
MAX_BOARDS = 25                  # how many open boards are read
MAX_CARDS_PER_BOARD = 50         # how many open cards per board are read
MAX_CARDS = 200                  # how many open cards are read in total
MAX_DESC = 600                   # how much of a description is kept

BOARD_FIELDS = "id,name,desc,closed,url,dateLastActivity"
CARD_FIELDS = "id,name,desc,due,url,dateLastActivity,labels"

CREDENTIAL_FORMAT = "key:token"

# The two failures a user can fix by themselves. The credential is never
# part of the message: a message can end up in a log, in the audit trail or
# on screen.
AUTH_HELP = {
    401: ("trello: the key or the token was rejected (401). Paste a valid "
          "Trello key and token (trello.com/app-key → API key)."),
    403: ("trello: the key and the token do not fit this account (403). Use "
          "the key and the token of the same Trello account."),
}


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: ``<key>:<token>``.

    What the kit gets is the Authorization header Trello accepts (Basic,
    with the key as the user and the token as the password) and nothing else.
    The credential itself stays in the keychain: only the header travels.
    Nothing from the paste is echoed back — the message says what is wrong,
    never what was pasted.
    """
    key, sep, token = (paste or "").strip().partition(":")
    key = key.strip()
    token = token.strip()
    if not sep or not key or not token:
        raise ValueError(f"trello: the credential must be «{CREDENTIAL_FORMAT}»")
    raw = f"{key}:{token}".encode()
    return dict(header="Basic " + base64.b64encode(raw).decode("ascii"), hosts=())


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Trello resource and map its failures to the kit's errors.

    Trello answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", f"{API}{path}", params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "trello: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"trello: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"trello: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "trello: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _flat(value: Any, limit: int = MAX_DESC) -> str:
    """A description, in one line and bounded: a card description can be a
    whole page, and a vault document is not a page."""
    return " ".join(str(value or "").split())[:limit]


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Trello sends ISO timestamps (``2024-05-02T09:15:00.000Z``)."""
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


def _day(value: Any) -> str:
    ts = _ts(value)
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d") if ts else ""


def _url(value: Any, fallback: str) -> str:
    """Only an https URL is kept; anything else is dropped."""
    url = _text(value)
    return url if url.startswith("https://") else fallback


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key and the token are accepted and the
    account answers."""
    me = _get(c, "/members/me")
    if not isinstance(me, dict):
        raise base.TokenError("bad_response", "trello: the answer is not a member", 502)
    name = _text(me.get("fullName"))
    user = _text(me.get("username"))
    if name and user:
        return f"{name} (@{user})"
    return name or (f"@{user}" if user else "Trello")


def _boards(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The open boards of the account, and whether there were more than we read."""
    answer = _get(c, "/members/me/boards",
                  {"filter": "open", "fields": BOARD_FIELDS, "limit": MAX_BOARDS})
    if not isinstance(answer, list):
        raise base.TokenError("bad_response", "trello: the boards answer is not a list", 502)
    boards = [b for b in answer if isinstance(b, dict) and b.get("id")]
    truncated = len(boards) >= MAX_BOARDS
    return boards[:MAX_BOARDS], truncated


def _cards(c: base.TokenClient, board_id: str) -> tuple[list[dict], bool]:
    """The open cards of one board, and whether there were more than we read."""
    answer = _get(c, f"/boards/{board_id}/cards",
                  {"filter": "open", "fields": CARD_FIELDS, "limit": MAX_CARDS_PER_BOARD})
    if not isinstance(answer, list):
        raise base.TokenError("bad_response", "trello: the cards answer is not a list", 502)
    cards = [k for k in answer if isinstance(k, dict) and k.get("id")]
    truncated = len(cards) >= MAX_CARDS_PER_BOARD
    return cards[:MAX_CARDS_PER_BOARD], truncated


def _board_item(b: dict, cards: int) -> base.Item:
    """One board, as a vault document."""
    bid = _text(b.get("id"))
    name = _text(b.get("name")) or bid
    lines = [f"Trello board {name} ({bid})"]
    desc = _flat(b.get("desc"))
    if desc:
        lines.append(f"description: {desc}")
    lines.append(f"open cards: {cards}")
    return base.Item(kind="board", key=bid, title=name,
                     content="\n".join(lines),
                     url=_url(b.get("url"), f"https://trello.com/b/{bid}"),
                     updated=_ts(b.get("dateLastActivity")),
                     tags=("trello", "board", _slug(name)))


def _card_item(k: dict, board: dict) -> base.Item:
    """One card, as a vault document."""
    kid = _text(k.get("id"))
    name = _text(k.get("name")) or kid
    bname = _text(board.get("name"))
    lines = [f"Trello card {name} ({kid}) in board {bname}"]
    due = _day(k.get("due"))
    if due:
        lines.append(f"due: {due}")
    labels = [_text(l.get("name")) for l in (k.get("labels") or []) if isinstance(l, dict)]
    labels = [l for l in labels if l]
    if labels:
        lines.append(f"labels: {', '.join(labels[:10])}")
    desc = _flat(k.get("desc"))
    if desc:
        lines.append(f"description: {desc}")
    tags = ["trello", "card", _slug(bname)] + [_slug(l) for l in labels[:5]]
    return base.Item(kind="card", key=kid, title=name,
                     content="\n".join(lines),
                     url=_url(k.get("url"), f"https://trello.com/c/{kid}"),
                     updated=_ts(k.get("dateLastActivity")),
                     tags=tuple(t for t in tags if t))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the open boards and their open cards, as vault documents."""
    boards, truncated = _boards(c)
    total_cards = 0
    for b in boards:
        cards, more = _cards(c, _text(b.get("id")))
        truncated = truncated or more
        yield _board_item(b, len(cards))
        for k in cards:
            if total_cards >= MAX_CARDS:
                truncated = True
                break
            yield _card_item(k, b)
            total_cards += 1
        if total_cards >= MAX_CARDS:
            break
    if truncated:
        # More was there than we read: say so, so nothing is pruned as if the
        # set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="trello", name="Trello", auth="token", allowed_hosts=("api.trello.com",),
        description="Open boards and their open cards",
        description_es="Tableros abiertos y sus tarjetas abiertas",
        category="work", brand="#0079BF",
        docs_url="https://trello.com/app-key",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import boards and cards into the vault",
                                        base.sync_action("trello"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The credential is more than one secret (the key + the token): the
    # connector reads the paste and the kit sends only the Basic header
    # Trello accepts, so the token never appears in a URL.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu credencial de Trello con este formato: «clave:token» (por ejemplo «0123456789abcdef0123456789abcdef:aa11bb22…»). La clave y el token se crean en trello.com/app-key. Se guardan solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Trello.",
    token_help_en="Paste your Trello credential like this: «key:token» (for example «0123456789abcdef0123456789abcdef:aa11bb22…»). Create the key and the token in trello.com/app-key. They are stored only in the system keychain. Read-only: nothing is ever written to Trello.",
))

"""Raindrop.io - read-only: the bookmarks of the account land in the vault as
clean, searchable documents.

The credential is a **Raindrop.io API token** (Raindrop.io -> Settings ->
Applications -> API tokens). It lives only in the OS keychain
(``connector_tokens``): it is never written to the database, never logged,
never put in a URL and never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the most recent bookmarks of the account (their title, their link,
their excerpt, their tags, the domain they come from and when they were
created). The body of a page is not copied into the document: a vault
document is text to read and search, not a page to render.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.raindrop.io/rest/v1"
BOOKMARKS_LIMIT = 25              # how many bookmarks are read
NO_ARGUMENTS = {"type": "object", "properties": {}, "required": []}

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("raindrop: the API token was rejected (401). Paste a valid "
          "Raindrop.io API token (Settings -> Applications -> API tokens) "
          "and make sure it is not revoked."),
    403: ("raindrop: the token was accepted but may not read this (403). "
          "Check that the token belongs to this account, that it has not "
          "been revoked and that the account can read the bookmarks."),
}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Raindrop.io resource and map its failures to the raindrop errors.

    Raindrop.io answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "raindrop: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"raindrop: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"raindrop: HTTP {r.status_code}", 502)
    try:
        answer = r.json()
    except ValueError:
        raise base.TokenError("bad_response", "raindrop: the answer is not JSON", 502) from None
    if isinstance(answer, dict) and answer.get("result") is False:
        # Raindrop.io answers 200 with ``result: false`` when it refuses the
        # call: the status code is not the whole story.
        raise base.TokenError("bad_response", "raindrop: the answer says it failed", 502)
    return answer


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Raindrop.io sends ISO timestamps (``2024-05-02T10:30:00.000Z``)."""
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


def _tags(value: Any) -> list[str]:
    """The tags of a bookmark, as a list of clean words."""
    if not isinstance(value, list):
        return []
    out = []
    for tag in value:
        t = _text(tag)
        if t:
            out.append(t[:40])
    return out


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the account answers."""
    answer = _get(c, "/user")
    user = answer.get("user") if isinstance(answer, dict) else None
    if not isinstance(user, dict):
        raise base.TokenError("bad_response", "raindrop: the answer is not a user", 502)
    name = (_text(user.get("fullname")) or _text(user.get("username"))
            or _text(user.get("email")))
    return f"Raindrop.io ({name})" if name else "Raindrop.io"


def _bookmark_item(bookmark: dict) -> base.Item | None:
    """One bookmark, as a vault document."""
    bid = _text(bookmark.get("_id"))
    title = _text(bookmark.get("title"))
    link = _text(bookmark.get("link"))
    if not bid and not title and not link:
        return None
    excerpt = _text(bookmark.get("excerpt"))
    domain = _text(bookmark.get("domain"))
    created = _moment(bookmark.get("created"))
    tags = _tags(bookmark.get("tags"))

    lines = [f"Raindrop bookmark: {title or link or bid}"]
    for label, value in (("id", bid),
                         ("title", title),
                         ("link", link),
                         ("excerpt", excerpt),
                         ("domain", domain),
                         ("tags", ", ".join(tags)),
                         ("created", created)):
        if value:
            lines.append(f"{label}: {value}")
    doc_tags = tuple(t for t in ("raindrop", "bookmark", *tags) if t)[:10]
    return base.Item(kind="bookmark", key=bid or _slug(link or title),
                     title=title or link or bid,
                     content="\n".join(lines),
                     url=link,
                     updated=_ts(bookmark.get("lastUpdate")) or _ts(bookmark.get("created")),
                     tags=doc_tags)


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the most recent bookmarks, as vault documents."""
    answer = _get(c, "/raindrops/0", {"perpage": BOOKMARKS_LIMIT})
    items = answer.get("items") if isinstance(answer, dict) else None
    if not isinstance(items, list):
        raise base.TokenError("bad_response", "raindrop: the answer has no items", 502)
    rows = [row for row in items if isinstance(row, dict)]
    for bookmark in rows[:BOOKMARKS_LIMIT]:
        item = _bookmark_item(bookmark)
        if item is not None:
            yield item
    count = answer.get("count") if isinstance(answer, dict) else None
    if isinstance(count, (int, float)) and not isinstance(count, bool) and int(count) > len(rows):
        # There are more bookmarks than the page we read: say so, so nothing
        # is pruned as if the set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="raindrop", name="Raindrop.io", auth="token",
        allowed_hosts=("api.raindrop.io",),
        description="Your Raindrop.io bookmarks",
        description_es="Tus marcadores de Raindrop.io",
        category="reading", brand="#0B6E4F",
        docs_url="https://help.raindrop.io/using-raindrop/api",
        actions={
            "sync": registry.ActionSpec("sync", "read",
                                        "Import bookmarks into the vault",
                                        base.sync_action("raindrop"),
                                        input_schema=NO_ARGUMENTS),
        }),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de API de Raindrop.io (Ajustes -> Aplicaciones -> Tokens de API). Se guarda solo en el llavero del sistema y viaja solo en la cabecera Authorization. Solo lectura: nunca se escribe nada en Raindrop.io.",
    token_help_en="Paste your Raindrop.io API token (Settings -> Applications -> API tokens). It is stored only in the system keychain and travels only in the Authorization header. Read-only: nothing is ever written to Raindrop.io.",
))

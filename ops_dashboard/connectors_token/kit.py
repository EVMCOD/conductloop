"""Kit (formerly ConvertKit) - read-only: the most recent broadcasts and the
tags of the account land in the vault as clean, searchable documents.

The credential is a **Kit v4 API key** (Kit -> Account settings -> API keys).
It lives only in the OS keychain (``connector_tokens``): it is never written
to the database, never logged, never put in a URL and never pasted into a
document.

Kit does not want the key in an ``Authorization`` header: it wants a header
of its own, ``X-Kit-Api-Key``. So the connector reads its own credential and
sends that header itself: the key travels in one header and nowhere else -
not in the query string, not in a path, not in a body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the most recent broadcasts (their subject, their status, when they
were sent, how many people received them, how they performed) and the tags
of the account (the labels given to the subscribers). The body of a
broadcast is HTML: it is not copied into the document, because a vault
document is text to read and search, not a page to render.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.kit.com/v4"
APP = "https://app.kit.com"
BROADCASTS_LIMIT = 25            # how many broadcasts are read
TAGS_LIMIT = 25                  # how many tags are read
NO_ARGUMENTS = {"type": "object", "properties": {}, "required": []}

# The two failures a user can fix by themselves. The key is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("kit: the API key was rejected (401). Paste a valid Kit API key "
          "(Kit -> Account settings -> API keys) and make sure it is not "
          "revoked."),
    403: ("kit: the key was accepted but may not read this (403). Check that "
          "the key belongs to this account, that it has not been revoked and "
          "that the account can read the broadcasts."),
}


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: the Kit API key, and nothing else.

    What the kit gets is the key the ``X-Kit-Api-Key`` header is built from.
    The credential itself stays in the keychain; only the header travels.
    Nothing from the paste is echoed back - the message says what is wrong,
    never what was pasted.
    """
    raw = (paste or "").strip()
    if not raw:
        raise ValueError("kit: paste the API key")
    if any(ch.isspace() for ch in raw):
        raise ValueError("kit: paste the API key without spaces")
    if len(raw) > 512:
        raise ValueError("kit: the API key is too long")
    return {"api_key": raw}


def _headers(c: base.TokenClient) -> dict[str, str]:
    """The headers the key travels in.

    The key is read from the parts of the credential (the connector put it
    there), never from a URL and never from a second header.
    """
    key = str(c.parts.get("api_key") or "").strip()
    if not key:
        raise base.TokenError("not_connected", "kit: the API key is missing", 409)
    return {"X-Kit-Api-Key": key, "Accept": "application/json"}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Kit resource and map its failures to the kit's errors.

    Kit answers with a JSON body and a status code; the kit speaks in error
    codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params, headers=_headers(c))
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "kit: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"kit: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"kit: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "kit: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Kit sends ISO timestamps (``2024-05-02T10:30:00.000Z``)."""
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


def _count(value: Any) -> str:
    """A number of people (recipients, subscribers), as text."""
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return str(int(value))
    s = _text(value)
    return s if s.replace(",", "").isdigit() else ""


def _percent(value: Any) -> str:
    """A rate, as a percentage (Kit sends ``0.42`` for 42%)."""
    if value is None or isinstance(value, bool):
        return ""
    try:
        return f"{float(value) * 100:.0f}%"
    except (TypeError, ValueError):
        return ""


def _rows(answer: Any, key: str) -> tuple[list[dict], bool]:
    """The rows of a Kit list, and whether there was more behind them.

    A Kit list answers with the rows under their own name (``broadcasts``,
    ``tags``) and a ``pagination`` block: the block says there is a next
    page, so nothing is pruned as if the set were complete.
    """
    items = answer.get(key) if isinstance(answer, dict) else None
    if not isinstance(items, list):
        raise base.TokenError("bad_response", f"kit: the answer has no {key}", 502)
    rows = [row for row in items if isinstance(row, dict)]
    more = False
    if isinstance(answer, dict):
        page = answer.get("pagination")
        if isinstance(page, dict):
            more = bool(page.get("has_more"))
    return rows, more


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the account answers."""
    answer = _get(c, "/account")
    account = answer.get("account") if isinstance(answer, dict) else None
    if not isinstance(account, dict):
        # Some answers come flat, without the wrapper: both are read, so a
        # change of shape upstream does not break the connection.
        account = answer if isinstance(answer, dict) else {}
    label = _text(account.get("name")) or _text(account.get("email"))
    return f"Kit ({label})" if label else "Kit"


def _broadcast_item(broadcast: dict) -> base.Item | None:
    """One broadcast, as a vault document."""
    bid = _text(broadcast.get("id"))
    subject = _text(broadcast.get("subject"))
    if not bid and not subject:
        return None
    title = subject or f"Broadcast {bid}"
    status = _text(broadcast.get("status"))
    lines = [f"Kit broadcast: {title}"]
    for label, value in (("id", bid),
                         ("subject", subject),
                         ("description", _text(broadcast.get("description"))),
                         ("status", status),
                         ("recipients", _count(broadcast.get("recipients"))),
                         ("open rate", _percent(broadcast.get("open_rate"))),
                         ("click rate", _percent(broadcast.get("click_rate"))),
                         ("unsubscribed", _count(broadcast.get("unsubscribed"))),
                         ("sent", _moment(broadcast.get("sent_at"))),
                         ("created", _moment(broadcast.get("created_at"))),
                         ("updated", _moment(broadcast.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    tags = tuple(t for t in ("kit", "broadcast", _slug(status)) if t)[:10]
    url = _text(broadcast.get("public_url")) or f"{APP}/broadcasts/{bid}"
    return base.Item(kind="broadcast", key=bid or _slug(title), title=title,
                     content="\n".join(lines), url=url,
                     updated=_ts(broadcast.get("updated_at")) or _ts(broadcast.get("sent_at")),
                     tags=tags)


def _tag_item(tag: dict) -> base.Item | None:
    """One tag, as a vault document."""
    tid = _text(tag.get("id"))
    name = _text(tag.get("name"))
    if not tid and not name:
        return None
    title = name or tid
    lines = [f"Kit tag: {title}"]
    for label, value in (("id", tid), ("name", name),
                         ("subscribers", _count(tag.get("tag_count")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="tag", key=tid or _slug(title), title=title,
                     content="\n".join(lines), url=f"{APP}/tags/{tid}",
                     # Kit does not date its tags, so there is no upstream
                     # timestamp to keep: the vault dates the document with
                     # the moment of the sync.
                     updated=0,
                     tags=("kit", "tag"))


def _broadcasts(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The most recent broadcasts, and whether there were more than we read."""
    rows, more = _rows(_get(c, "/broadcasts", {"per_page": BROADCASTS_LIMIT}), "broadcasts")
    rows = sorted(rows,
                  key=lambda row: _ts(row.get("sent_at")) or _ts(row.get("created_at")),
                  reverse=True)
    return rows[:BROADCASTS_LIMIT], more or len(rows) >= BROADCASTS_LIMIT


def _tags(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The tags of the account, and whether there were more than we read."""
    rows, more = _rows(_get(c, "/tags", {"per_page": TAGS_LIMIT}), "tags")
    return rows[:TAGS_LIMIT], more or len(rows) >= TAGS_LIMIT


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the recent broadcasts and the tags, as vault documents."""
    partial = False

    broadcasts, more_broadcasts = _broadcasts(c)
    for broadcast in broadcasts:
        item = _broadcast_item(broadcast)
        if item is not None:
            yield item
    partial = partial or more_broadcasts

    tags, more_tags = _tags(c)
    for tag in tags:
        item = _tag_item(tag)
        if item is not None:
            yield item
    partial = partial or more_tags

    if partial:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="kit", name="Kit", auth="token",
        allowed_hosts=("api.kit.com",),
        description="Your Kit newsletter: the recent broadcasts and the tags of your audience",
        description_es="Tu newsletter de Kit: los envíos recientes y las etiquetas de tu audiencia",
        category="work", brand="#4F46E5",
        docs_url="https://developers.kit.com/api-reference",
        actions={
            "sync": registry.ActionSpec("sync", "read",
                                        "Import broadcasts and tags into the vault",
                                        base.sync_action("kit"),
                                        input_schema=NO_ARGUMENTS),
        }),
    # The key travels in one header (``X-Kit-Api-Key``) and nowhere else:
    # never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync,
    credential=credential,
    token_help_es="Pega tu clave de API de Kit (Kit -> Ajustes de la cuenta -> Claves de API). Se guarda solo en el llavero del sistema y viaja solo en la cabecera X-Kit-Api-Key. Solo lectura: nunca se escribe nada en Kit.",
    token_help_en="Paste your Kit API key (Kit -> Account settings -> API keys). It is stored only in the system keychain and travels only in the X-Kit-Api-Key header. Read-only: nothing is ever written to Kit.",
))

"""Help Scout (access token) - read-only: the mailboxes of the account and
the most recent conversations land in the vault as clean, searchable
documents.

The credential is a **Help Scout access token** (Help Scout -> Apps -> OAuth
-> Private App, or the Mailbox API token). It lives only in the OS keychain
(``connector_tokens``): it is never written to the database, never logged,
never put in a URL and never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the mailboxes of the account (who answers them and where they write
from) and the most recent conversations (who wrote, what about, who has it
and how it stands).
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.helpscout.net/v2"
MAILBOXES_LIMIT = 25             # how many mailboxes are read
CONVERSATIONS_LIMIT = 25         # how many recent conversations are read
PREVIEW_LIMIT = 200              # how much of the preview is kept

# The action takes no arguments.
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("helpscout: the access token was rejected (401). Paste a valid "
            "Help Scout access token (Help Scout -> Apps -> OAuth) and make "
            "sure it has not been revoked.")
AUTH_403 = ("helpscout: the token was accepted but may not read this (403). "
            "Check that the token belongs to this account, that it has not "
            "been revoked and that it can read the mailboxes.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Help Scout resource and map its failures to the kit's errors.

    Help Scout answers with a JSON body and a status code; the kit speaks
    in error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "helpscout: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "helpscout: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"helpscout: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"helpscout: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "helpscout: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """Help Scout sends ISO timestamps (``2024-02-05T09:00:00Z``)."""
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
    """The rows of a Help Scout list, whatever shape the answer comes in.

    Help Scout answers with the rows under ``_embedded``; a plain list is
    read too, so a change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        embedded = answer.get("_embedded")
        if isinstance(embedded, dict):
            rows = embedded.get(what)
        if rows is None:
            rows = answer.get(what)
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"helpscout: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _total(answer: Any) -> int:
    """The number of rows Help Scout says there are in total."""
    if not isinstance(answer, dict):
        return 0
    for key in ("total", "count"):
        value = answer.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return 0


def _person(who: Any) -> str:
    """A person (customer or assignee), as one readable line."""
    who = who if isinstance(who, dict) else {}
    name = " ".join(p for p in (_text(who.get("first_name")), _text(who.get("last_name"))) if p)
    email = _text(who.get("email"))
    return " · ".join(p for p in (name, email) if p)


def _tags_of(row: dict) -> str:
    """The tags of a conversation, as a comma-separated list."""
    tags = row.get("tags")
    if not isinstance(tags, list):
        return ""
    names = []
    for tag in tags:
        if isinstance(tag, dict):
            name = _text(tag.get("name"))
        else:
            name = _text(tag)
        if name:
            names.append(name)
    return ", ".join(names)


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the mailboxes answer."""
    mailboxes = _rows(_get(c, "/mailboxes"), "mailboxes")
    names = [_text(m.get("name")) for m in mailboxes]
    names = [n for n in names if n]
    if not names:
        return "Help Scout"
    if len(names) == 1:
        return f"Help Scout ({names[0]})"
    return f"Help Scout ({len(names)} mailboxes)"


def _mailbox_item(row: dict) -> base.Item | None:
    """One mailbox, as a vault document."""
    mid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not mid and not name:
        return None
    status = _text(row.get("status"))
    lines = [f"Help Scout mailbox: {name or mid}"]
    for label, value in (("id", mid), ("name", name),
                         ("email", _text(row.get("email"))),
                         ("status", status),
                         ("created at", _moment(row.get("created_at")))):
        if value:
            lines.append(f"{label}: {value}")
    title = name or f"Mailbox {mid}"
    if status:
        title = f"{title} · {status}"
    return base.Item(kind="mailbox", key=mid or name, title=title.strip(" ·"),
                     content="\n".join(lines),
                     updated=_ts(row.get("created_at")),
                     tags=tuple(t for t in ("helpscout", "mailbox", status) if t)[:10])


def _conversation_item(row: dict) -> base.Item | None:
    """One conversation, as a vault document."""
    cid = _text(row.get("id"))
    subject = _text(row.get("subject"))
    if not cid and not subject:
        return None
    status = _text(row.get("status"))
    lines = [f"Help Scout conversation: {subject or cid}"]
    for label, value in (("id", cid), ("subject", subject), ("status", status),
                         ("customer", _person(row.get("customer"))),
                         ("assignee", _person(row.get("assignee"))),
                         ("tags", _tags_of(row)),
                         ("preview", _preview(row)),
                         ("created at", _moment(row.get("created_at"))),
                         ("updated at", _moment(row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    title = subject or f"Conversation {cid}"
    if status:
        title = f"{title} · {status}"
    return base.Item(kind="conversation", key=cid or subject, title=title.strip(" ·"),
                     content="\n".join(lines),
                     updated=_ts(row.get("updated_at")) or _ts(row.get("created_at")),
                     tags=tuple(t for t in ("helpscout", "conversation", status) if t)[:10])


def _preview(row: dict) -> str:
    """The first words of the conversation, as Help Scout shows them."""
    preview = row.get("preview")
    preview = preview if isinstance(preview, dict) else {}
    text = _text(preview.get("plain")) or _text(preview.get("html"))
    return text[:PREVIEW_LIMIT]


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the mailboxes and the recent conversations, as vault
    documents."""
    mailboxes = _get(c, "/mailboxes")
    rows = _rows(mailboxes, "mailboxes")
    for row in rows[:MAILBOXES_LIMIT]:
        item = _mailbox_item(row)
        if item is not None:
            yield item
    if _total(mailboxes) > MAILBOXES_LIMIT or len(rows) >= MAILBOXES_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    conversations = _get(c, "/conversations", dict(limit=CONVERSATIONS_LIMIT))
    rows = _rows(conversations, "conversations")
    for row in rows[:CONVERSATIONS_LIMIT]:
        item = _conversation_item(row)
        if item is not None:
            yield item
    if _total(conversations) > CONVERSATIONS_LIMIT or len(rows) >= CONVERSATIONS_LIMIT:
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the mailboxes and the recent conversations into the vault",
                             base.sync_action("helpscout"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="helpscout", name="Help Scout", auth="token", allowed_hosts=("api.helpscout.net",),
        description="Your Help Scout mailboxes and recent customer conversations",
        description_es="Tus buzones y las conversaciones recientes de clientes en Help Scout",
        category="work", brand="#1E3A5F",
        docs_url="https://apidocs.helpscout.net/",
        actions=ACTIONS),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de acceso de Help Scout (Help Scout -> Apps -> OAuth). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Help Scout.",
    token_help_en="Paste your Help Scout access token (Help Scout -> Apps -> OAuth). It is stored only in the system keychain. Read-only: nothing is ever written to Help Scout.",
))

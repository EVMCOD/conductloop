"""Intercom (Access Token) — read-only: the recent conversations and the
recent contacts of customer support land in the vault as clean, searchable
documents.

The credential is an **Intercom Access Token**: a token that belongs to one
app of one workspace. It lives only in the OS keychain (``connector_tokens``):
it is never written to the database, never logged, never put in a URL and
never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in a body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 most recent conversations and the 25 most recent contacts.
"""
from __future__ import annotations

import html
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.intercom.io"
LIMIT = 25                       # how many recent conversations/contacts are read
API_VERSION = "2.13"             # the version of the Intercom API we speak

# Intercom wants the version of the API we speak and JSON back.
HEADERS = {"Accept": "application/json", "Intercom-Version": API_VERSION}

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("intercom: the access token was rejected (401). Paste a valid "
          "Intercom access token (Intercom → Settings → Integrations → "
          "Developer Hub → your app → Authentication) and make sure it is "
          "not revoked."),
    403: ("intercom: the token was accepted but may not read this (403). "
          "Give the app permission to read conversations and contacts, and "
          "check that it has not expired."),
}

_TAG = re.compile(r"<[^>]+>")


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET an Intercom resource and map its failures to the kit's errors.

    Intercom answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", f"{API}{path}", params=params, headers=HEADERS)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "intercom: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"intercom: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"intercom: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "intercom: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Intercom sends unix seconds (``1441167508``)."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return 0


def _day(value: Any) -> str:
    ts = _ts(value)
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d") if ts else ""


def _plain(value: Any) -> str:
    """The text of a message: Intercom sends the body as HTML.

    The HTML is dropped and the entities are resolved, so the document holds
    readable text and not markup that the brain would search as noise.
    """
    s = _text(value)
    if not s:
        return ""
    s = re.sub(r"<\s*br\s*/?\s*>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<\s*/\s*p\s*>", "\n", s, flags=re.IGNORECASE)
    s = _TAG.sub("", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _excerpt(value: Any, limit: int = 500) -> str:
    """One line out of a message, short enough to be read in a list."""
    s = " ".join(_plain(value).split())
    return s[:limit]


def _person(obj: Any) -> tuple[str, str]:
    """The name and the email of a user, an admin or a teammate."""
    if not isinstance(obj, dict):
        return "", ""
    return _text(obj.get("name")), _text(obj.get("email"))


def _named(*objs: Any) -> str:
    """The name of the first object that has one."""
    for obj in objs:
        name, _email = _person(obj)
        if name:
            return name
    return ""


def _tag_names(value: Any) -> list[str]:
    """The names of the tags of a conversation or a contact."""
    tags = value.get("tags") if isinstance(value, dict) else value
    if not isinstance(tags, list):
        return []
    out: list[str] = []
    for tag in tags:
        name = _text(tag.get("name")) if isinstance(tag, dict) else _text(tag)
        if name:
            out.append(name)
    return out


def _list(answer: Any, key: str, what: str) -> list[dict]:
    """The records of an answer, whatever shape it comes in.

    Intercom wraps the collection in a ``conversations`` / ``contacts`` key;
    a plain list is read too, so a change of shape upstream does not break
    the sync.
    """
    if isinstance(answer, dict):
        if answer.get("type", "").endswith(".error"):
            raise base.TokenError("bad_response", f"intercom: the {what} answer failed", 502)
        answer = answer.get(key)
    if not isinstance(answer, list):
        raise base.TokenError("bad_response", f"intercom: the {what} answer is not a list", 502)
    return [x for x in answer if isinstance(x, dict)]


def _me(answer: Any) -> dict:
    """The admin of a single-object answer."""
    if not isinstance(answer, dict):
        raise base.TokenError("bad_response", "intercom: the answer is not an object", 502)
    return answer


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the account answers."""
    me = _me(_get(c, "/me"))
    name = _text(me.get("name"))
    email = _text(me.get("email"))
    if name and email:
        return f"{name} ({email})"
    return name or email or "Intercom"


def _conversation_item(conv: dict) -> base.Item:
    """One conversation, as a vault document."""
    cid = _text(conv.get("id"))
    title = _text(conv.get("title"))
    state = _text(conv.get("state"))
    if not state:
        if conv.get("open") is True:
            state = "open"
        elif conv.get("open") is False:
            state = "closed"
    message = conv.get("conversation_message")
    body = _plain(message.get("body")) if isinstance(message, dict) else ""
    excerpt = _excerpt(body)
    contact_name, contact_email = _person(conv.get("user"))
    assignee = _named(conv.get("assignee"), conv.get("teammate"))
    names = _tag_names(conv.get("tags"))
    heading = title or excerpt or f"Conversation {cid}"
    lines = [f"Intercom conversation {cid}"]
    for label, text in (
        ("title", title),
        ("contact", contact_name),
        ("email", contact_email),
        ("assignee", assignee),
        ("state", state),
        ("tags", ", ".join(names)),
        ("created", _day(conv.get("created_at"))),
        ("updated", _day(conv.get("updated_at"))),
        ("message", excerpt),
    ):
        if text:
            lines.append(f"{label}: {text}")
    doc_title = " · ".join(p for p in (heading, state) if p)
    tags = ["intercom", "conversation"] + ([_slug(state)] if state else []) + [_slug(t) for t in names[:5]]
    return base.Item(kind="conversation", key=cid, title=doc_title,
                     content="\n".join(lines),
                     url=f"{API}/conversations/{cid}",
                     updated=_ts(conv.get("updated_at")) or _ts(conv.get("created_at")),
                     tags=tuple(t for t in tags if t))


def _contact_item(contact: dict) -> base.Item:
    """One contact, as a vault document."""
    pid = _text(contact.get("id"))
    name = _text(contact.get("name"))
    email = _text(contact.get("email"))
    role = _text(contact.get("role"))
    names = _tag_names(contact.get("tags"))
    lines = [f"Intercom contact {pid}"]
    for label, text in (
        ("name", name),
        ("email", email),
        ("role", role),
        ("signed up", _day(contact.get("signed_up_at"))),
        ("created", _day(contact.get("created_at"))),
        ("last seen", _day(contact.get("last_seen"))),
        ("updated", _day(contact.get("updated_at"))),
        ("tags", ", ".join(names)),
    ):
        if text:
            lines.append(f"{label}: {text}")
    doc_title = " · ".join(p for p in (name, email) if p) or f"Contact {pid}"
    tags = ["intercom", "contact"] + ([_slug(role)] if role else []) + [_slug(t) for t in names[:5]]
    return base.Item(kind="contact", key=pid, title=doc_title,
                     content="\n".join(lines),
                     url=f"{API}/contacts/{pid}",
                     updated=_ts(contact.get("updated_at")) or _ts(contact.get("created_at")),
                     tags=tuple(t for t in tags if t))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the recent conversations and contacts, as vault documents."""
    conversations = _get(c, "/conversations", {"per_page": LIMIT})
    for conv in _list(conversations, "conversations", "conversations")[:LIMIT]:
        yield _conversation_item(conv)
    contacts = _get(c, "/contacts", {"per_page": LIMIT})
    for contact in _list(contacts, "contacts", "contacts")[:LIMIT]:
        yield _contact_item(contact)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="intercom", name="Intercom", auth="token", allowed_hosts=("api.intercom.io",),
        description="Recent support conversations and contacts",
        description_es="Conversaciones de soporte recientes y contactos",
        category="work", brand="#1F8DED",
        docs_url="https://developers.intercom.com/docs/references/2.13/rest-api/api.intercom.io",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import conversations and contacts into the vault",
                                        base.sync_action("intercom"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de acceso de Intercom (Intercom → Ajustes → Integraciones → Developer Hub → tu app → Autenticación) con permiso de lectura. Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Intercom.",
    token_help_en="Paste your Intercom access token (Intercom → Settings → Integrations → Developer Hub → your app → Authentication) with read permission. It is stored only in the system keychain. Read-only: nothing is ever written to Intercom.",
))

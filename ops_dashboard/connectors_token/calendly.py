"""Calendly (personal access token) — read-only: the events you have scheduled
land in the vault as clean, searchable documents.

The credential is a **Calendly personal access token**: a token that belongs
to one person and to the scopes that person granted. It lives only in the OS
keychain (``connector_tokens``): it is never written to the database, never
logged, never put in a URL and never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 scheduled events of the account (name, status, start, end and
where the meeting happens), most recent first.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.calendly.com"
EVENTS_LIMIT = 25              # how many scheduled events are read
EVENTS_SORT = "start_time:desc"    # the most recent first

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("calendly: the personal access token was rejected (401). Paste a "
          "valid Calendly personal access token (Calendly → Integrations → "
          "Calendly API → Personal access tokens)."),
    403: ("calendly: the token was accepted but may not read this (403). "
          "Check that the token has the read scopes and that it has not been "
          "revoked."),
}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Calendly resource and map its failures to the kit's errors.

    Calendly answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "calendly: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"calendly: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"calendly: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "calendly: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Calendly sends ISO timestamps (``2024-05-02T09:00:00.000000Z``)."""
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
    """A timestamp, as a readable moment in UTC."""
    ts = _ts(value)
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")


def _url(value: Any) -> str:
    """Only an https URL is kept; anything else is dropped."""
    url = _text(value)
    return url if url.startswith("https://") else ""


def _me(c: base.TokenClient) -> dict:
    """The account the token belongs to."""
    answer = _get(c, "/users/me")
    resource = answer.get("resource") if isinstance(answer, dict) else None
    if not isinstance(resource, dict):
        raise base.TokenError("bad_response", "calendly: the answer has no user", 502)
    return resource


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the account answers."""
    me = _me(c)
    name = _text(me.get("name"))
    email = _text(me.get("email"))
    if name and email:
        return f"{name} ({email})"
    return name or email or _text(me.get("scheduling_url")) or "Calendly"


def _events(c: base.TokenClient, user_uri: str) -> tuple[list[dict], bool]:
    """The scheduled events of the account, and whether there were more than
    we read."""
    answer = _get(c, "/scheduled_events",
                  {"user": user_uri, "count": str(EVENTS_LIMIT), "sort": EVENTS_SORT})
    collection = answer.get("collection") if isinstance(answer, dict) else None
    if not isinstance(collection, list):
        raise base.TokenError("bad_response", "calendly: the answer has no events", 502)
    events = [e for e in collection if isinstance(e, dict)]
    # A full page means there may be more behind it: say so, so nothing is
    # pruned as if the set were complete.
    return events[:EVENTS_LIMIT], len(events) >= EVENTS_LIMIT


def _event_key(event: dict) -> str:
    """A stable key for an event: the id of its own URI."""
    uri = _text(event.get("uri"))
    if uri:
        key = uri.rstrip("/").rsplit("/", 1)[-1]
        if key:
            return key
    return _slug(f"{_text(event.get('name'))}-{_text(event.get('start_time'))}") or "event"


def _event_item(event: dict) -> base.Item:
    """One scheduled event, as a vault document."""
    name = _text(event.get("name")) or "Event"
    status = _text(event.get("status")).lower()
    start = _text(event.get("start_time"))
    end = _text(event.get("end_time"))
    location = event.get("location")
    location = location if isinstance(location, dict) else {}
    kind = _text(location.get("type"))
    place = _text(location.get("location"))
    join_url = _url(location.get("join_url"))

    lines = [f"Calendly event: {name}"]
    if status:
        lines.append(f"status: {status}")
    if start:
        lines.append(f"start: {_moment(start)}")
    if end:
        lines.append(f"end: {_moment(end)}")
    if kind:
        lines.append(f"location: {kind}")
    if place:
        lines.append(f"place: {place}")
    if join_url:
        lines.append(f"join url: {join_url}")

    tags = ["calendly", "event"]
    if status:
        tags.append(status)
    return base.Item(kind="event", key=_event_key(event), title=name,
                     content="\n".join(lines),
                     url=_url(event.get("uri")), updated=_ts(event.get("updated_at")),
                     tags=tuple(tags))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the scheduled events, as vault documents."""
    user_uri = _text(_me(c).get("uri"))
    if not user_uri:
        raise base.TokenError("bad_response", "calendly: the answer has no user", 502)
    events, more = _events(c, user_uri)
    for event in events[:EVENTS_LIMIT]:
        yield _event_item(event)
    if more:
        # More was there than we read: say so, so nothing is pruned as if the
        # set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="calendly", name="Calendly", auth="token", allowed_hosts=("api.calendly.com",),
        description="Scheduling: the meetings you have booked",
        description_es="Agenda: las reuniones que tienes contratadas",
        category="work", brand="#006BFF",
        docs_url="https://developer.calendly.com/api-docs",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import scheduled events into the vault",
                                        base.sync_action("calendly"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        },
    ),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de acceso personal de Calendly (Calendly → Integraciones → API de Calendly → Tokens de acceso personal). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Calendly.",
    token_help_en="Paste your Calendly personal access token (Calendly → Integrations → Calendly API → Personal access tokens). It is stored only in the system keychain. Read-only: nothing is ever written to Calendly.",
))

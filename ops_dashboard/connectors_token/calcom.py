"""Cal.com - read-only: the bookings of the account land in the vault as
clean, searchable documents.

The credential is a **Cal.com v2 API key** (Cal.com -> Integrations -> API
keys). It lives only in the OS keychain (``connector_tokens``): it is never
written to the database, never logged, never put in a URL and never pasted
into a document.

Cal.com wants the key in ``Authorization: Bearer <key>``. So the connector
reads its own credential, keeps the key in the parts of the credential and
sends that header itself. The kit puts nothing in a URL, and the key travels
in exactly one header.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the recent and upcoming bookings of the account (who the meeting is
with, its title, its state, when it starts and when it ends), the most
useful part of a scheduling calendar as text to read and search.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.cal.com/v2"
BOOKINGS_LIMIT = 25                # how many bookings are read
BOOKINGS_TAKE = 25                 # the page size asked for, in bookings

# The action takes no arguments.
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The shape of a Cal.com v2 API key: a string of letters and digits (and the
# few punctuation characters a key may carry). Only that shape is accepted, so
# a paste that is not a key is refused before anything is stored. The value
# itself is never echoed back.
TOKEN_RE = re.compile(r"^[A-Za-z0-9._~+/=-]{16,512}$")

# The two failures a user can fix by themselves. The key is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("cal.com: the API key was rejected (401). Paste a valid Cal.com "
            "v2 API key (Cal.com -> Integrations -> API keys) and make sure it "
            "has not been revoked.")
AUTH_403 = ("cal.com: the key was accepted but may not read this (403). "
            "Check that the key belongs to this account, that it has not been "
            "revoked and that it can read the bookings.")


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: the Cal.com v2 API key, and nothing else.

    What the kit gets is the key itself; the credential stays in the
    keychain and only the header travels. Nothing from the paste is echoed
    back - the message says what is wrong, never what was pasted.
    """
    token = (paste or "").strip()
    if not token:
        raise ValueError("cal.com: paste your Cal.com v2 API key")
    if not TOKEN_RE.fullmatch(token):
        raise ValueError("cal.com: that does not look like a Cal.com v2 API key")
    return dict(token=token)


def _headers(c: base.TokenClient) -> dict[str, str]:
    """The one header the key travels in.

    The key is read from the parts of the credential (the connector put it
    there), never from a URL and never from a second header.
    """
    token = str(c.parts.get("token") or "").strip()
    if not token:
        raise base.TokenError("not_connected", "cal.com: the API key is missing", 409)
    return dict(Authorization="Bearer " + token, Accept="application/json")


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Cal.com resource and map its failures to the kit's errors.

    Cal.com answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params, headers=_headers(c))
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_401 if r.status_code == 401 else AUTH_403, 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "cal.com: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", "cal.com: HTTP " + str(r.status_code), 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", "cal.com: HTTP " + str(r.status_code), 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "cal.com: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Cal.com sends ISO timestamps (``2024-05-02T09:00:00.000Z``)."""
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


def _url(value: Any) -> str:
    """Only an https URL is kept; anything else is dropped."""
    url = _text(value)
    return url if url.startswith("https://") else ""


def _user(c: base.TokenClient) -> dict:
    """The account the key belongs to."""
    answer = _get(c, "/me")
    data = answer.get("data") if isinstance(answer, dict) else None
    data = data if isinstance(data, dict) else {}
    user = data.get("user")
    return user if isinstance(user, dict) else data


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the account answers."""
    me = _user(c)
    name = _text(me.get("name"))
    email = _text(me.get("email"))
    username = _text(me.get("username"))
    if name and email:
        return "Cal.com (" + name + " - " + email + ")"
    if name:
        return "Cal.com (" + name + ")"
    if email:
        return "Cal.com (" + email + ")"
    return "Cal.com (" + username + ")" if username else "Cal.com"


def _rows(answer: Any, what: str) -> list[dict]:
    """The rows of an answer, whatever shape it comes in.

    Cal.com answers with an object (``data``); a plain list is read too, so
    a change upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get("data")
        if rows is None:
            rows = answer.get(what)
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", "cal.com: the answer is not a list of " + what, 502)
    return [row for row in rows if isinstance(row, dict)]


def _attendees(booking: dict) -> list[str]:
    """The people of a booking, one per attendee: the name and the email."""
    people = booking.get("attendees")
    people = people if isinstance(people, list) else []
    out: list[str] = []
    for person in people:
        if not isinstance(person, dict):
            continue
        name = _text(person.get("name"))
        email = _text(person.get("email"))
        if name and email:
            out.append(name + " <" + email + ">")
        elif name:
            out.append(name)
        elif email:
            out.append(email)
    return out


def _booking_key(booking: dict) -> str:
    """A stable key for a booking: its own uid."""
    uid = _text(booking.get("uid"))
    if uid:
        return uid
    ident = booking.get("id")
    if isinstance(ident, (int, float)) and not isinstance(ident, bool):
        return str(int(ident))
    return _slug(_text(booking.get("title"))) or "booking"


def _booking_item(booking: dict) -> base.Item | None:
    """One booking, as a vault document."""
    uid = _text(booking.get("uid"))
    title = _text(booking.get("title"))
    start = _text(booking.get("startTime"))
    end = _text(booking.get("endTime"))
    if not uid and not title:
        return None
    status = _text(booking.get("status"))
    if not title:
        title = "Booking " + uid if uid else "Booking"

    lines = ["Cal.com booking: " + title]
    if uid:
        lines.append("uid: " + uid)
    if status:
        lines.append("status: " + status)
    if start:
        lines.append("start: " + _moment(start))
    if end:
        lines.append("end: " + _moment(end))
    people = _attendees(booking)
    if people:
        lines.append("attendees: " + ", ".join(people))
    place = _text(booking.get("meetingUrl"))
    if place:
        lines.append("place: " + place)
    description = _text(booking.get("description"))
    if description:
        lines.append("description: " + description)

    tags = ["calcom", "booking"]
    if status:
        tags.append(_slug(status))
    return base.Item(kind="booking", key=_booking_key(booking), title=title,
                     content="\n".join(lines),
                     url=_url(booking.get("meetingUrl")),
                     updated=(_ts(booking.get("updatedAt")) or _ts(booking.get("createdAt"))
                              or _ts(start)),
                     tags=tuple(t for t in tags if t)[:10])


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the recent and upcoming bookings, as vault documents."""
    answer = _get(c, "/bookings", dict(take=str(BOOKINGS_TAKE)))
    bookings = _rows(answer, "bookings")
    for booking in bookings[:BOOKINGS_LIMIT]:
        item = _booking_item(booking)
        if item is not None:
            yield item
    if len(bookings) >= BOOKINGS_LIMIT:
        # There are more bookings than the ones read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the bookings into the vault",
                             base.sync_action("calcom"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="calcom", name="Cal.com", auth="token",
        allowed_hosts=("api.cal.com",),
        description="Your Cal.com bookings and who they are with",
        description_es="Tus reservas de Cal.com y con quién son",
        category="work", brand="#292929",
        docs_url="https://cal.com/docs/api-reference/v2",
        actions=ACTIONS),
    # The key travels in one header (``Authorization: Bearer <key>``) and
    # nowhere else: the connector reads its own credential and the kit sends
    # no header of its own, so the secret is in one place and in no URL.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu clave de API de Cal.com v2 (Cal.com -> Integraciones -> Claves de API). Se guarda solo en el llavero del sistema y viaja solo en la cabecera Authorization. Solo lectura: nunca se escribe nada en Cal.com.",
    token_help_en="Paste your Cal.com v2 API key (Cal.com -> Integrations -> API keys). It is stored only in the system keychain and travels only in the Authorization header. Read-only: nothing is ever written to Cal.com.",
))

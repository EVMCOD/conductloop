"""Toggl Track - read-only: the recent time entries of the account land in the
vault as clean, searchable documents.

The credential is a **Toggl Track API token** (Toggl Track -> Profile ->
Copy API Token). It lives only in the OS keychain (``connector_tokens``): it
is never written to the database, never logged, never put in a URL and never
pasted into a document.

Toggl wants the token in ``Authorization: Basic`` with the token as the user
and ``api_token`` as the password (``<token>:api_token``), so the connector
reads its own credential, builds that header and sends it; the raw token
never travels on its own.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the most recent time entries of the account (what was done, how long
it took, when it started and stopped and the tags it carries). A time entry
is a small thing: one document per entry, with the numbers a person reads.
"""
from __future__ import annotations

import base64
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.track.toggl.com/api/v9"
ENTRIES_LIMIT = 50                 # how many recent time entries are read

# The action takes no arguments.
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The shape of a Toggl API token: a string of letters and digits. Only that
# shape is accepted, so a paste that is not a token is refused before
# anything is stored. The value itself is never echoed back.
TOKEN_RE = re.compile(r"^[A-Za-z0-9._~-]{8,256}$")

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("toggl: the API token was rejected (401). Paste a valid Toggl "
            "Track API token (Profile -> Copy API Token) and make sure it is "
            "not revoked.")
AUTH_403 = ("toggl: the token was accepted but may not read this (403). "
            "Check that the token belongs to this account and that it has "
            "not been revoked.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: the Toggl Track API token, and nothing else.

    What the kit gets is the Authorization header Toggl asks for (Basic,
    with the token as the user and ``api_token`` as the password) and
    nothing more. The token itself stays in the keychain: only the header
    travels. Nothing from the paste is echoed back - the message says what
    is wrong, never what was pasted.
    """
    token = (paste or "").strip()
    if not token:
        raise ValueError("toggl: paste your Toggl Track API token")
    if not TOKEN_RE.fullmatch(token):
        raise ValueError("toggl: that does not look like a Toggl Track API token")
    raw = f"{token}:api_token".encode()
    return dict(header="Basic " + base64.b64encode(raw).decode("ascii"))


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Toggl Track resource and map its failures to the kit's errors.

    Toggl answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "toggl: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"toggl: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"toggl: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "toggl: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Toggl sends ISO timestamps (``2024-05-02T09:00:00Z``)."""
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


def _duration(seconds: Any) -> str:
    """A duration in seconds, as a person reads it (``1:30:00``).

    Toggl sends the duration of a timer that is still running as a negative
    number: that one is not a duration yet, so it is said out loud.
    """
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        return ""
    total = int(seconds)
    if total < 0:
        return "running"
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}"


def _tags(value: Any) -> list[str]:
    """The tags of a time entry: a list, or a comma-separated string."""
    if isinstance(value, str):
        value = value.split(",")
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
    me = _get(c, "/me")
    if not isinstance(me, dict):
        raise base.TokenError("bad_response", "toggl: the answer is not a user", 502)
    name = _text(me.get("fullname")) or _text(me.get("email"))
    return f"Toggl Track ({name})" if name else "Toggl Track"


def _entry_item(entry: dict) -> base.Item | None:
    """One time entry, as a vault document."""
    eid = _text(entry.get("id"))
    description = _text(entry.get("description"))
    if not eid and not description:
        return None
    duration = _duration(entry.get("duration"))
    start = _moment(entry.get("start"))
    stop = _moment(entry.get("stop"))
    tags = _tags(entry.get("tags"))

    title = description or (f"Time entry {eid}" if eid else "Time entry")
    lines = [f"Toggl Track time entry: {title}"]
    for label, value in (("id", eid),
                         ("description", description),
                         ("duration", duration),
                         ("start", start),
                         ("stop", stop),
                         ("tags", ", ".join(tags))):
        if value:
            lines.append(f"{label}: {value}")
    doc_tags = ["toggl", "time-entry"]
    doc_tags += [_slug(t) for t in tags[:5]]
    return base.Item(kind="entry", key=eid or _slug(title), title=title,
                     content="\n".join(lines),
                     updated=_ts(entry.get("stop")) or _ts(entry.get("start")),
                     tags=tuple(t for t in doc_tags if t)[:10])


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the recent time entries, as vault documents."""
    answer = _get(c, "/me/time_entries")
    entries = answer
    if isinstance(answer, dict):
        # Some answers wrap the list in an object; both are read, so a change
        # of shape upstream does not break the sync.
        entries = answer.get("time_entries")
    if not isinstance(entries, list):
        raise base.TokenError("bad_response", "toggl: the answer is not a list of time entries", 502)
    rows = [row for row in entries if isinstance(row, dict)]
    for entry in rows[:ENTRIES_LIMIT]:
        item = _entry_item(entry)
        if item is not None:
            yield item
    if len(rows) > ENTRIES_LIMIT:
        # There are more entries than the ones read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import time entries into the vault",
                             base.sync_action("toggl"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="toggl", name="Toggl Track", auth="token",
        allowed_hosts=("api.track.toggl.com",),
        description="Your recent Toggl Track time entries",
        description_es="Tus últimas entradas de tiempo de Toggl Track",
        category="work", brand="#E64A6B",
        docs_url="https://developers.toggl.com/api/",
        actions=ACTIONS),
    # The token travels in the Basic header Toggl asks for
    # (``<token>:api_token``) and nowhere else: not in a URL, not in a body,
    # not in a document. The connector reads its own credential and the kit
    # sends only the header it derives.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu token de API de Toggl Track (Perfil -> Copiar token de API). Se guarda solo en el llavero del sistema y viaja solo en la cabecera Authorization (Basic). Solo lectura: nunca se escribe nada en Toggl Track.",
    token_help_en="Paste your Toggl Track API token (Profile -> Copy API Token). It is stored only in the system keychain and travels only in the Authorization header (Basic). Read-only: nothing is ever written to Toggl Track.",
))

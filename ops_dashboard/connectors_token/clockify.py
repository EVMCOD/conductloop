"""Clockify - read-only: the recent time entries of the account land in the
vault as clean, searchable documents.

The credential is a **Clockify API key** (Clockify -> Profile -> Advanced
-> API key). It lives only in the OS keychain (``connector_tokens``): it is
never written to the database, never logged, never put in a URL and never
pasted into a document.

Clockify does not want the key in ``Authorization``: it wants it in its own
header, ``X-Api-Key``. So the connector reads its own credential, keeps the
key in the parts of the credential and sends that header itself. The kit puts
nothing in a URL, and the key travels in exactly one header.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the recent time entries of the active workspace (what was done, how
long it took, when it started and stopped and whether it is billable). A time
entry is a small thing: one document per entry, with the numbers a person
reads.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.clockify.me/api/v1"
ENTRIES_LIMIT = 25                 # how many recent time entries are read
PAGE_SIZE = 25                     # the page size asked for, in entries

# The action takes no arguments.
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The shape of a Clockify API key: a string of letters and digits. Only that
# shape is accepted, so a paste that is not a key is refused before anything
# is stored. The value itself is never echoed back.
KEY_RE = re.compile(r"^[A-Za-z0-9\-_]{8,256}$")

# An ISO 8601 duration, the way Clockify sends it (``PT1H30M``).
DURATION_RE = re.compile(
    r"^P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?"
    r"(?:(?P<seconds>\d+)S)?)?$", re.IGNORECASE)

# The two failures a user can fix by themselves. The key is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("clockify: the API key was rejected (401). Paste a valid Clockify "
          "API key (Profile -> Advanced -> API key) and make sure it is not "
          "revoked."),
    403: ("clockify: the key was accepted but may not read this (403). "
          "Check that the key belongs to this account, that it has not been "
          "revoked and that the account can read the workspace."),
}


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: the Clockify API key, and nothing else.

    Clockify takes the key in its own header, so what the kit needs is the
    key itself and no ``Authorization`` header at all. The credential stays
    in the keychain; only the header travels. Nothing from the paste is
    echoed back - the message says what is wrong, never what was pasted.
    """
    key = (paste or "").strip()
    if not key:
        raise ValueError("clockify: paste your Clockify API key")
    if not KEY_RE.fullmatch(key):
        raise ValueError("clockify: that does not look like a Clockify API key")
    return dict(token=key)


def _headers(c: base.TokenClient) -> dict[str, str]:
    """The one header the key travels in.

    The key is read from the parts of the credential (the connector put it
    there), never from a URL and never from a second header.
    """
    key = str(c.parts.get("token") or "").strip()
    if not key:
        raise base.TokenError("not_connected", "clockify: the API key is missing", 409)
    return {"X-Api-Key": key}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Clockify resource and map its failures to the kit's errors.

    Clockify answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params, headers=_headers(c))
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "clockify: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"clockify: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"clockify: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "clockify: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Clockify sends ISO timestamps (``2024-05-02T09:00:00Z``)."""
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


def _duration(value: Any) -> str:
    """An ISO 8601 duration, as a person reads it (``1:30:00``).

    A timer that is still running has no duration yet: that one is said out
    loud instead of being written as a number that means nothing.
    """
    s = _text(value)
    if not s:
        return ""
    m = DURATION_RE.match(s)
    if not m:
        return ""
    total = 0
    for name, mult in (("days", 86400), ("hours", 3600), ("minutes", 60), ("seconds", 1)):
        part = m.group(name)
        if part:
            total += int(part) * mult
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}"


def _billable(value: Any) -> str:
    """Whether the entry is billable, said out loud."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    return ""


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the account answers."""
    me = _get(c, "/user")
    if not isinstance(me, dict):
        raise base.TokenError("bad_response", "clockify: the answer is not a user", 502)
    name = _text(me.get("name")) or _text(me.get("email"))
    return f"Clockify ({name})" if name else "Clockify"


def _workspace(c: base.TokenClient, me: dict) -> tuple[str, str]:
    """The workspace to read and the user to read it for.

    The user answer names the active workspace; when it does not (a fresh
    account, a workspace that was left), the workspaces of the user are
    asked for and the first one is taken.
    """
    user_id = _text(me.get("id"))
    if not user_id:
        raise base.TokenError("bad_response", "clockify: the answer has no user id", 502)
    workspace_id = _text(me.get("activeWorkspace"))
    if workspace_id:
        return workspace_id, user_id
    workspaces = _get(c, f"/user/{user_id}/workspaces")
    if not isinstance(workspaces, list):
        raise base.TokenError("bad_response", "clockify: the answer has no workspaces", 502)
    for workspace in workspaces:
        if isinstance(workspace, dict):
            wid = _text(workspace.get("id"))
            if wid:
                return wid, user_id
    raise base.TokenError("bad_response", "clockify: the account has no workspace to read", 502)


def _entry_item(entry: dict) -> base.Item | None:
    """One time entry, as a vault document."""
    eid = _text(entry.get("id"))
    description = _text(entry.get("description"))
    if not eid and not description:
        return None
    interval = entry.get("timeInterval")
    interval = interval if isinstance(interval, dict) else {}
    start = _moment(interval.get("start"))
    end = _moment(interval.get("end"))
    duration = _duration(interval.get("duration"))
    if not duration and not end:
        # A timer that is still running: it has no end and no duration yet.
        duration = "running"
    billable = _billable(entry.get("billable"))

    title = description or (f"Time entry {eid}" if eid else "Time entry")
    lines = [f"Clockify time entry: {title}"]
    for label, value in (("id", eid),
                         ("description", description),
                         ("duration", duration),
                         ("start", start),
                         ("end", end),
                         ("billable", billable)):
        if value:
            lines.append(f"{label}: {value}")
    doc_tags = ["clockify", "entry"]
    if billable:
        doc_tags.append("billable" if billable == "yes" else "non-billable")
    return base.Item(kind="entry", key=eid or _slug(title), title=title,
                     content="\n".join(lines),
                     updated=_ts(interval.get("end")) or _ts(interval.get("start")),
                     tags=tuple(t for t in doc_tags if t)[:10])


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the recent time entries of the active workspace."""
    me = _get(c, "/user")
    if not isinstance(me, dict):
        raise base.TokenError("bad_response", "clockify: the answer is not a user", 502)
    workspace_id, user_id = _workspace(c, me)
    answer = _get(c, f"/workspaces/{workspace_id}/user/{user_id}/time-entries",
                  {"page-size": PAGE_SIZE})
    if not isinstance(answer, list):
        raise base.TokenError("bad_response", "clockify: the answer is not a list of time entries", 502)
    rows = [row for row in answer if isinstance(row, dict)]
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
                             base.sync_action("clockify"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="clockify", name="Clockify", auth="token",
        allowed_hosts=("api.clockify.me",),
        description="Your recent Clockify time entries",
        description_es="Tus últimas entradas de tiempo de Clockify",
        category="work", brand="#03A9F4",
        docs_url="https://clockify.me/api/",
        actions=ACTIONS),
    # The key travels in Clockify's own header (``X-Api-Key``), not in
    # ``Authorization``: the connector reads its own credential and the kit
    # sends no header of its own, so the secret is in one place and in no URL.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu clave de API de Clockify (Perfil -> Avanzado -> Clave de API). Se guarda solo en el llavero del sistema y viaja solo en la cabecera X-Api-Key. Solo lectura: nunca se escribe nada en Clockify.",
    token_help_en="Paste your Clockify API key (Profile -> Advanced -> API key). It is stored only in the system keychain and travels only in the X-Api-Key header. Read-only: nothing is ever written to Clockify.",
))

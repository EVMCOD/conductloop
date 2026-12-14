"""Better Stack (API token) - read-only: the monitors of the team and the
recent incidents land in the vault as clean, searchable documents.

The credential is a **Better Stack API token** (Better Stack -> Settings ->
API tokens). It lives only in the OS keychain (``connector_tokens``): it is
never written to the database, never logged, never put in a URL and never
pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the monitors (what is watched, whether it is up and how fast it
answers) and the recent incidents (what broke, how badly and whether it is
over).
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://uptime.betterstack.com/api/v2"
DASHBOARD = "https://uptime.betterstack.com"
MONITORS_LIMIT = 25              # how many monitors are read
INCIDENTS_LIMIT = 25             # how many recent incidents are read
UPDATES_LIMIT = 5                # how many updates of an incident are listed

# The action takes no arguments.
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("betterstack: the API token was rejected (401). Paste a valid "
            "Better Stack API token (Better Stack -> Settings -> API "
            "tokens) and make sure it has not been revoked.")
AUTH_403 = ("betterstack: the token was accepted but may not read this (403). "
            "Check that the token belongs to this team, that it has not "
            "been revoked and that it can read the monitors.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Better Stack resource and map its failures to the kit's errors.

    Better Stack answers with a JSON body and a status code; the kit speaks
    in error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "betterstack: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "betterstack: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"betterstack: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"betterstack: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "betterstack: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """Better Stack sends ISO timestamps (``2024-02-05T09:00:00Z``)."""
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
    """The rows of a Better Stack list, whatever shape the answer comes in.

    Better Stack answers with the rows under ``data``; a plain list is read
    too, so a change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get("data")
        if rows is None:
            rows = answer.get(what)
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"betterstack: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _more_pages(answer: Any) -> bool:
    """Whether there are more pages than the one that was read.

    Better Stack answers with the pagination under ``meta``: a next page
    means there is more behind, so nothing is pruned as if the set were
    complete.
    """
    if not isinstance(answer, dict):
        return False
    meta = answer.get("meta")
    if not isinstance(meta, dict):
        return False
    return bool(meta.get("next_page"))


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the monitors answer."""
    monitors = _rows(_get(c, "/monitors"), "monitors")
    if not monitors:
        return "Better Stack"
    names = [_text(m.get("pronounceable_name")) for m in monitors]
    names = [n for n in names if n]
    if len(names) == 1:
        return f"Better Stack ({names[0]})"
    return f"Better Stack ({len(monitors)} monitors)"


def _monitor_item(row: dict) -> base.Item | None:
    """One monitor, as a vault document."""
    mid = _text(row.get("id"))
    name = _text(row.get("pronounceable_name"))
    url = _text(row.get("url"))
    if not mid and not url:
        return None
    status = _text(row.get("status"))
    lines = [f"Better Stack monitor: {name or url}"]
    for label, value in (("id", mid), ("name", name), ("url", url),
                         ("status", status),
                         ("paused", _yes(row.get("paused"))),
                         ("http status", _text(row.get("http_response_status"))),
                         ("response time", _ms(row.get("http_response_time_ms"))),
                         ("last check at", _moment(row.get("last_check_at"))),
                         ("created at", _moment(row.get("created_at")))):
        if value:
            lines.append(f"{label}: {value}")
    title = name or url
    if status:
        title = f"{title} · {status}"
    return base.Item(kind="monitor", key=mid or url, title=title.strip(" ·"),
                     content="\n".join(lines),
                     url=url if url.startswith("https://") else "",
                     updated=_ts(row.get("last_check_at")) or _ts(row.get("created_at")),
                     tags=tuple(t for t in ("betterstack", "monitor", status) if t)[:10])


def _yes(value: Any) -> str:
    """A flag, as a word a document can be searched for."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    return _text(value)


def _ms(value: Any) -> str:
    """A response time, in milliseconds."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{int(value)} ms"
    return _text(value)


def _incident_item(row: dict) -> base.Item | None:
    """One incident, as a vault document."""
    iid = _text(row.get("id"))
    if not iid:
        return None
    status = _text(row.get("status"))
    impact = _text(row.get("impact"))
    lines = [f"Better Stack incident {iid}"]
    for label, value in (("id", iid),
                         ("monitor id", _text(row.get("monitor_id"))),
                         ("status", status), ("impact", impact),
                         ("started at", _moment(row.get("started_at"))),
                         ("resolved at", _moment(row.get("resolved_at"))),
                         ("created at", _moment(row.get("created_at")))):
        if value:
            lines.append(f"{label}: {value}")
    lines.extend(_update_lines(row))
    title = f"Incident {iid}"
    if status:
        title = f"{title} · {status}"
    return base.Item(kind="incident", key=iid, title=title,
                     content="\n".join(lines),
                     url=_text(row.get("url")),
                     updated=_ts(row.get("resolved_at")) or _ts(row.get("started_at"))
                     or _ts(row.get("created_at")),
                     tags=tuple(t for t in ("betterstack", "incident", status, impact) if t)[:10])


def _update_lines(row: dict) -> list[str]:
    """The updates of an incident: what was said and when."""
    updates = row.get("incident_updates")
    if not isinstance(updates, list):
        return []
    lines = []
    for update in updates[:UPDATES_LIMIT]:
        if not isinstance(update, dict):
            continue
        status = _text(update.get("status"))
        message = _text(update.get("message"))
        when = _moment(update.get("created_at"))
        if not (status or message):
            continue
        lines.append(f"update: {status or message}" + (f" ({when})" if when else ""))
    return lines


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the monitors and the recent incidents, as vault
    documents."""
    monitors = _get(c, "/monitors")
    rows = _rows(monitors, "monitors")
    for row in rows[:MONITORS_LIMIT]:
        item = _monitor_item(row)
        if item is not None:
            yield item
    if _more_pages(monitors) or len(rows) >= MONITORS_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    incidents = _get(c, "/incidents")
    rows = _rows(incidents, "incidents")
    for row in rows[:INCIDENTS_LIMIT]:
        item = _incident_item(row)
        if item is not None:
            yield item
    if _more_pages(incidents) or len(rows) >= INCIDENTS_LIMIT:
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the monitors and the recent incidents into the vault",
                             base.sync_action("betterstack"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="betterstack", name="Better Stack", auth="token", allowed_hosts=("uptime.betterstack.com",),
        description="Your Better Stack uptime monitors and recent incidents",
        description_es="Tus monitores de disponibilidad y los incidentes recientes de Better Stack",
        category="work", brand="#1B1B1B",
        docs_url="https://betterstack.com/uptime-api",
        actions=ACTIONS),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de API de Better Stack (Better Stack -> Ajustes -> Tokens de API). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Better Stack.",
    token_help_en="Paste your Better Stack API token (Better Stack -> Settings -> API tokens). It is stored only in the system keychain. Read-only: nothing is ever written to Better Stack.",
))

"""Statuspage (API token) - read-only: the status pages, their components and
the recent incidents land in the vault as clean, searchable documents.

The credential is a **Statuspage API token** (Statuspage -> your page ->
Settings -> API keys -> Generate API key). It lives only in the OS keychain
(``connector_tokens``): it is never written to the database, never logged,
never put in a URL and never pasted into a document.

Statuspage wants the word ``OAuth`` in front of the token, so the header is
``Authorization: OAuth <token>``, and the token travels nowhere else: not in
the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the status pages (``GET /pages``), the components of every page
(``GET /pages/{id}/components``) and the recent incidents of every page
(``GET /pages/{id}/incidents``).
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from .. import connector_registry as registry
from . import base

API = "https://api.statuspage.io/v1"
PAGES_LIMIT = 25                # how many status pages are read
COMPONENTS_LIMIT = 25           # how many components of a page are read
INCIDENTS_LIMIT = 25            # how many recent incidents of a page are read
UPDATES_LIMIT = 5               # how many updates of an incident are listed
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("statuspage: the API token was rejected (401). Paste a valid "
            "Statuspage API token (Statuspage -> your page -> Settings -> API "
            "keys -> Generate API key) and make sure it has not been revoked.")
AUTH_403 = ("statuspage: the token was accepted but may not read this (403). "
            "Check that the token belongs to this page and that it has not "
            "been revoked.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}

# The states a component can be in, by the word Statuspage answers with.
COMPONENT_STATES = {"operational": "operational",
                    "degraded_performance": "degraded performance",
                    "partial_outage": "partial outage",
                    "major_outage": "major outage",
                    "under_maintenance": "under maintenance"}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Statuspage resource and map its failures to the kit's errors.

    Statuspage answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "statuspage: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "statuspage: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"statuspage: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"statuspage: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "statuspage: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """Statuspage sends ISO timestamps (``2024-02-05T09:00:00Z``)."""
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
    """The rows of a Statuspage list, whatever shape the answer comes in.

    Statuspage answers with a plain list; a dict with the rows under
    ``data`` is read too, so a change of shape upstream does not break the
    sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get("data")
        if rows is None:
            rows = answer.get(what)
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"statuspage: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _state(value: Any) -> str:
    """The state of a component, as a phrase a document can be searched
    for."""
    s = _text(value)
    return COMPONENT_STATES.get(s, s)


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the pages answer."""
    pages = _rows(_get(c, "/pages"), "pages")
    if not pages:
        return "Statuspage"
    return f"Statuspage ({len(pages)} pages)"


def _page_item(row: dict) -> base.Item | None:
    """One status page, as a vault document."""
    pid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not pid and not name:
        return None
    lines = [f"Statuspage page {name or pid}"]
    for label, value in (("id", pid),
                         ("name", name),
                         ("subdomain", _text(row.get("subdomain"))),
                         ("description", _text(row.get("page_description"))),
                         ("status indicator", _text(row.get("status_indicator"))),
                         ("created at", _moment(row.get("created_at"))),
                         ("updated at", _moment(row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    url = _text(row.get("url"))
    return base.Item(kind="page", key=pid or name, title=name or f"Page {pid}",
                     content="\n".join(lines),
                     url=url if url.startswith("https://") else "",
                     updated=_ts(row.get("updated_at")) or _ts(row.get("created_at")),
                     tags=tuple(t for t in ("statuspage", "page") if t)[:10])


def _component_item(row: dict, page: dict) -> base.Item | None:
    """One component of a page, as a vault document."""
    cid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not cid and not name:
        return None
    page_id = _text(row.get("page_id")) or _text(page.get("id"))
    page_name = _text(page.get("name"))
    state = _state(row.get("status"))
    lines = [f"Statuspage component {name or cid}"]
    for label, value in (("id", cid),
                         ("name", name),
                         ("page", page_name or page_id),
                         ("status", state),
                         ("description", _text(row.get("description"))),
                         ("group", _text(row.get("group"))),
                         ("created at", _moment(row.get("created_at"))),
                         ("updated at", _moment(row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    title = f"{name} · {state}" if state else (name or f"Component {cid}")
    key = f"{page_id}/{cid}" if page_id and cid else (cid or name)
    return base.Item(kind="component", key=key, title=title,
                     content="\n".join(lines),
                     updated=_ts(row.get("updated_at")) or _ts(row.get("created_at")),
                     tags=tuple(t for t in ("statuspage", "component", state) if t)[:10])


def _incident_item(row: dict, page: dict) -> base.Item | None:
    """One incident of a page, as a vault document."""
    iid = _text(row.get("id"))
    if not iid:
        return None
    page_id = _text(row.get("page_id")) or _text(page.get("id"))
    page_name = _text(page.get("name"))
    name = _text(row.get("name")) or f"Incident {iid}"
    status = _text(row.get("status"))
    impact = _text(row.get("impact"))
    lines = [f"Statuspage incident {name}"]
    for label, value in (("id", iid),
                         ("page", page_name or page_id),
                         ("status", status),
                         ("impact", impact),
                         ("created at", _moment(row.get("created_at"))),
                         ("updated at", _moment(row.get("updated_at"))),
                         ("resolved at", _moment(row.get("resolved_at")))):
        if value:
            lines.append(f"{label}: {value}")
    lines.extend(_update_lines(row))
    title = f"{name} · {status}" if status else name
    key = f"{page_id}/{iid}" if page_id and iid else iid
    return base.Item(kind="incident", key=key, title=title,
                     content="\n".join(lines),
                     url=_text(row.get("shortlink")),
                     updated=_ts(row.get("resolved_at")) or _ts(row.get("updated_at"))
                     or _ts(row.get("created_at")),
                     tags=tuple(t for t in ("statuspage", "incident", status, impact) if t)[:10])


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
        body = _text(update.get("body"))
        when = _moment(update.get("created_at"))
        if not (status or body):
            continue
        lines.append(f"update: {status or body}" + (f" ({when})" if when else ""))
    return lines


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the status pages, their components and their recent
    incidents, as vault documents."""
    rows = _rows(_get(c, "/pages"), "pages")
    for row in rows[:PAGES_LIMIT]:
        item = _page_item(row)
        if item is not None:
            yield item
    if len(rows) >= PAGES_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    for row in rows[:PAGES_LIMIT]:
        pid = _text(row.get("id"))
        if not pid:
            continue
        components = _rows(_get(c, f"/pages/{quote(pid)}/components"), "components")
        for component in components[:COMPONENTS_LIMIT]:
            item = _component_item(component, row)
            if item is not None:
                yield item
        if len(components) >= COMPONENTS_LIMIT:
            yield base.PARTIAL

        incidents = _rows(_get(c, f"/pages/{quote(pid)}/incidents"), "incidents")
        for incident in incidents[:INCIDENTS_LIMIT]:
            item = _incident_item(incident, row)
            if item is not None:
                yield item
        if len(incidents) >= INCIDENTS_LIMIT:
            yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the status pages, their components and the recent incidents into the vault",
                             base.sync_action("statuspage"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="statuspage", name="Statuspage", auth="token", allowed_hosts=("api.statuspage.io",),
        description="Your Statuspage status pages, their components and the recent incidents",
        description_es="Tus páginas de estado de Statuspage, sus componentes y los incidentes recientes",
        category="work", brand="#1B6AC9",
        docs_url="https://statuspage.io/api",
        actions=ACTIONS),
    # The token travels in one header (``Authorization: OAuth <token>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="OAuth", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de API de Statuspage (Statuspage -> tu página -> Ajustes -> Claves de API -> Generar clave de API). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Statuspage.",
    token_help_en="Paste your Statuspage API token (Statuspage -> your page -> Settings -> API keys -> Generate API key). It is stored only in the system keychain. Read-only: nothing is ever written to Statuspage.",
))

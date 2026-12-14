"""PagerDuty (API token) - read-only: the recent incidents and the services
of the account land in the vault as clean, searchable documents.

The credential is a **PagerDuty API token**: a token that belongs to one
person and to the read access that person granted. It lives only in the OS
keychain (``connector_tokens``): it is never written to the database, never
logged, never put in a URL and never pasted into a document.

PagerDuty does not want the token in a plain ``Bearer`` header: it wants
``Authorization: Token token=<token>``, together with the header that says
which version of the API is asked for (``Accept:
application/vnd.pagerduty+json;version=2``). So the connector reads its own
credential, keeps the token in the parts of the credential and sends those
two headers itself. The kit puts nothing in a URL, and the token travels in
exactly one header.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 most recent incidents and the 25 services of the account.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.pagerduty.com"
LIMIT = 25                      # how many incidents and services are read
MAX_INCIDENTS = 25              # how many incidents are read in total
MAX_SERVICES = 25               # how many services are read in total
MAX_DESC = 600                  # how much of a summary is kept

# The version of the API that is asked for. PagerDuty answers with its own
# media type, and a request without it may come back in the older shape.
ACCEPT = "application/vnd.pagerduty+json;version=2"

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("pagerduty: the API token was rejected (401). Paste a valid "
          "PagerDuty API token (PagerDuty -> Integrations -> API Access "
          "Keys -> Create API key)."),
    403: ("pagerduty: the token was accepted but may not read this (403). "
          "Give the token read access to the services and the incidents, and "
          "check that it has not expired."),
}


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: the PagerDuty API token, and nothing else.

    PagerDuty takes the token in its own header, so what the kit needs is
    the token itself and no ``Authorization`` header at all. The credential
    stays in the keychain; only the header travels. Nothing from the paste
    is echoed back - the message says what is wrong, never what was pasted.
    """
    token = (paste or "").strip()
    if not token:
        raise ValueError("pagerduty: paste an API token")
    if len(token) > 4096 or any(ch.isspace() for ch in token):
        raise ValueError("pagerduty: paste the token without spaces")
    return dict(token=token)


def _headers(c: base.TokenClient) -> dict[str, str]:
    """The two headers the token travels in.

    The token is read from the parts of the credential (the connector put it
    there), never from a URL and never from a second header.
    """
    token = str(c.parts.get("token") or "").strip()
    if not token:
        raise base.TokenError("not_connected", "pagerduty: the token is missing", 409)
    return {"Authorization": "Token token=" + token, "Accept": ACCEPT}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a PagerDuty resource and map its failures to the kit's errors.

    PagerDuty answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", f"{API}{path}", params=params, headers=_headers(c))
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "pagerduty: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"pagerduty: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"pagerduty: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "pagerduty: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _flat(value: Any, limit: int = MAX_DESC) -> str:
    """A summary, in one line and bounded: it can be a whole page, and a
    vault document is not a page."""
    return " ".join(str(value or "").split())[:limit]


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """PagerDuty sends ISO timestamps (``2024-05-02T09:15:00+00:00``)."""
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


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the account answers."""
    answer = _get(c, "/users/me")
    if not isinstance(answer, dict):
        raise base.TokenError("bad_response", "pagerduty: the answer is not a user", 502)
    user = answer.get("user")
    user = user if isinstance(user, dict) else {}
    name = _text(user.get("name"))
    email = _text(user.get("email"))
    if name and email:
        return f"{name} ({email})"
    return name or email or "PagerDuty"


def _incidents(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The most recent incidents, and whether there were more than we read."""
    answer = _get(c, "/incidents", {"limit": LIMIT, "sort_by": "created_at:desc"})
    if not isinstance(answer, dict):
        raise base.TokenError("bad_response", "pagerduty: the answer is not a page", 502)
    rows = answer.get("incidents")
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", "pagerduty: the answer has no incidents", 502)
    incidents = [i for i in rows if isinstance(i, dict) and _text(i.get("id"))]
    # PagerDuty says with ``more`` that another page is behind: say so, so
    # nothing is pruned as if the set were complete.
    return incidents[:MAX_INCIDENTS], bool(answer.get("more")) or len(incidents) >= MAX_INCIDENTS


def _services(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The services of the account, and whether there were more than we read."""
    answer = _get(c, "/services", {"limit": LIMIT})
    if not isinstance(answer, dict):
        raise base.TokenError("bad_response", "pagerduty: the answer is not a page", 502)
    rows = answer.get("services")
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", "pagerduty: the answer has no services", 502)
    services = [s for s in rows if isinstance(s, dict) and _text(s.get("id"))]
    return services[:MAX_SERVICES], bool(answer.get("more")) or len(services) >= MAX_SERVICES


def _incident_item(incident: dict) -> base.Item:
    """One incident, as a vault document."""
    iid = _text(incident.get("id"))
    title = _text(incident.get("title")) or iid
    service = incident.get("service")
    service = service if isinstance(service, dict) else {}
    sname = _text(service.get("name"))
    priority = incident.get("priority")
    priority = priority if isinstance(priority, dict) else {}
    pname = _text(priority.get("name"))
    status = _text(incident.get("status")).lower()
    urgency = _text(incident.get("urgency")).lower()
    summary = _flat(incident.get("summary"))
    link = _url(incident.get("html_url"))
    updated = _ts(incident.get("updated_at"))
    lines = [f"PagerDuty incident: {title}"]
    lines.append(f"id: {iid}")
    if sname:
        lines.append(f"service: {sname}")
    if status:
        lines.append(f"status: {status}")
    if urgency:
        lines.append(f"urgency: {urgency}")
    if pname:
        lines.append(f"priority: {pname}")
    created = _moment(incident.get("created_at"))
    if created:
        lines.append(f"created: {created}")
    moment = _moment(incident.get("updated_at"))
    if moment:
        lines.append(f"updated: {moment}")
    if summary:
        lines.append(f"summary: {summary}")
    if link:
        lines.append(f"link: {link}")
    tags = ["pagerduty", "incident", _slug(status), _slug(urgency), _slug(sname)]
    return base.Item(kind="incident", key=iid, title=title,
                     content="\n".join(lines),
                     url=link, updated=updated,
                     tags=tuple(t for t in tags if t))


def _service_item(service: dict) -> base.Item:
    """One service, as a vault document."""
    sid = _text(service.get("id"))
    name = _text(service.get("name")) or sid
    status = _text(service.get("status")).lower()
    description = _flat(service.get("description"))
    link = _url(service.get("html_url"))
    updated = _ts(service.get("updated_at"))
    lines = [f"PagerDuty service: {name}"]
    lines.append(f"id: {sid}")
    if status:
        lines.append(f"status: {status}")
    if description:
        lines.append(f"description: {description}")
    created = _moment(service.get("created_at"))
    if created:
        lines.append(f"created: {created}")
    moment = _moment(service.get("updated_at"))
    if moment:
        lines.append(f"updated: {moment}")
    if link:
        lines.append(f"link: {link}")
    tags = ["pagerduty", "service", _slug(status), _slug(name)]
    return base.Item(kind="service", key=sid, title=name,
                     content="\n".join(lines),
                     url=link, updated=updated,
                     tags=tuple(t for t in tags if t))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the recent incidents and the services, as vault documents."""
    truncated = False
    incidents, more = _incidents(c)
    truncated = truncated or more
    for incident in incidents:
        yield _incident_item(incident)
    services, more = _services(c)
    truncated = truncated or more
    for service in services:
        yield _service_item(service)
    if truncated:
        # More was there than we read: say so, so nothing is pruned as if the
        # set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="pagerduty", name="PagerDuty", auth="token", allowed_hosts=("api.pagerduty.com",),
        description="Recent incidents and the services they belong to",
        description_es="Incidencias recientes y los servicios a los que pertenecen",
        category="work", brand="#06AC38",
        docs_url="https://support.pagerduty.com/main/docs/api-access-keys",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import incidents and services into the vault",
                                        base.sync_action("pagerduty"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The token travels in one header (``Authorization: Token token=<token>``)
    # and nowhere else: never in a URL, never in the body, never in a
    # document.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu token de API de PagerDuty (PagerDuty -> Integraciones -> API Access Keys -> Crear clave de API) con permiso de lectura sobre servicios e incidencias. Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en PagerDuty.",
    token_help_en="Paste your PagerDuty API token (PagerDuty -> Integrations -> API Access Keys -> Create API key) with read access to services and incidents. It is stored only in the system keychain. Read-only: nothing is ever written to PagerDuty.",
))

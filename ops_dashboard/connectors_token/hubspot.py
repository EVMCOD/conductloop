"""HubSpot (Private App access token) — read-only: the recent contacts and
the recent deals of the CRM land in the vault as clean, searchable documents.

The credential is a **HubSpot Private App access token**: a long-lived
credential that belongs to one app of one portal. It lives only in the OS
keychain (``connector_tokens``): it is never written to the database, never
logged, never put in a URL and never pasted into a document.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 most recent contacts and the 25 most recent deals.
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.hubapi.com"
LIMIT = 25                       # how many recent contacts/deals are read
CONTACT_PROPERTIES = "firstname,lastname,email,company,lifecyclestage"
DEAL_PROPERTIES = "dealname,amount,dealstage,closedate"

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("hubspot: the access token was rejected (401). Paste a valid HubSpot "
          "Private App access token (Settings → Integrations → Private Apps)."),
    403: ("hubspot: the Private App may not read this resource (403). Give the "
          "app the crm.objects.contacts and crm.objects.deals read scopes."),
}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a HubSpot resource and map its failures to the kit's errors.

    HubSpot answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", f"{API}{path}", params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "hubspot: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"hubspot: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"hubspot: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "hubspot: the answer is not JSON", 502) from None


def _ts(value: Any) -> int:
    """HubSpot sends ISO timestamps (``2024-01-15T10:30:00.000Z``)."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    try:
        return int(datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def _day(value: Any) -> str:
    ts = _ts(value)
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d") if ts else ""


def _text(value: Any) -> str:
    return str(value or "").strip()


def _money(value: Any) -> str:
    """HubSpot sends the amount as a plain number in the portal currency."""
    s = _text(value)
    if not s:
        return ""
    try:
        return f"{Decimal(s):.2f}"
    except (InvalidOperation, ValueError, ArithmeticError):
        return ""


def _props(obj: dict) -> dict:
    """The properties of an object, whatever shape the API sent them in."""
    props = obj.get("properties")
    return props if isinstance(props, dict) else {}


def _name(props: dict) -> str:
    first = _text(props.get("firstname"))
    last = _text(props.get("lastname"))
    full = " ".join(p for p in (first, last) if p)
    return full or _text(props.get("email"))


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the contacts are readable."""
    _get(c, "/crm/v3/objects/contacts", {"limit": 1})
    return "HubSpot"


def _contact(obj: dict) -> base.Item:
    cid = str(obj.get("id") or "")
    props = _props(obj)
    name = _name(props)
    email = _text(props.get("email"))
    company = _text(props.get("company"))
    stage = _text(props.get("lifecyclestage"))
    lines = [f"HubSpot contact {cid}"]
    for label, value in (
        ("name", name),
        ("email", email),
        ("company", company),
        ("lifecycle stage", stage),
        ("created", _day(obj.get("createdAt"))),
        ("updated", _day(obj.get("updatedAt"))),
    ):
        if value:
            lines.append(f"{label}: {value}")
    title = " · ".join(p for p in (name, company) if p) or f"Contact {cid}"
    return base.Item(kind="contact", key=cid, title=title,
                     content="\n".join(lines),
                     url=f"{API}/crm/v3/objects/contacts/{cid}",
                     updated=_ts(obj.get("updatedAt")) or _ts(obj.get("createdAt")),
                     tags=tuple(t for t in ("hubspot", stage) if t)[:10])


def _deal(obj: dict) -> base.Item:
    did = str(obj.get("id") or "")
    props = _props(obj)
    name = _text(props.get("dealname"))
    amount = _money(props.get("amount"))
    stage = _text(props.get("dealstage"))
    close = _day(props.get("closedate"))
    lines = [f"HubSpot deal {did}"]
    for label, value in (
        ("name", name),
        ("amount", amount),
        ("stage", stage),
        ("close date", close),
        ("created", _day(obj.get("createdAt"))),
        ("updated", _day(obj.get("updatedAt"))),
    ):
        if value:
            lines.append(f"{label}: {value}")
    title = " · ".join(p for p in (name, amount, stage) if p) or f"Deal {did}"
    return base.Item(kind="deal", key=did, title=title,
                     content="\n".join(lines),
                     url=f"{API}/crm/v3/objects/deals/{did}",
                     updated=_ts(obj.get("updatedAt")) or _ts(obj.get("createdAt")),
                     tags=tuple(t for t in ("hubspot", stage) if t)[:10])


def _results(answer: Any, what: str) -> list[dict]:
    if not isinstance(answer, dict) or not isinstance(answer.get("results"), list):
        raise base.TokenError("bad_response", f"hubspot: the {what} answer is not a list", 502)
    return [x for x in answer["results"] if isinstance(x, dict) and x.get("id")]


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the recent contacts and deals, as vault documents."""
    contacts = _get(c, "/crm/v3/objects/contacts",
                    {"limit": LIMIT, "properties": CONTACT_PROPERTIES})
    for obj in _results(contacts, "contacts"):
        yield _contact(obj)
    deals = _get(c, "/crm/v3/objects/deals",
                 {"limit": LIMIT, "properties": DEAL_PROPERTIES})
    for obj in _results(deals, "deals"):
        yield _deal(obj)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="hubspot", name="HubSpot", auth="token", allowed_hosts=("api.hubapi.com",),
        description="Recent CRM contacts and deals",
        description_es="Contactos y tratos recientes del CRM",
        category="work", brand="#FF7A59",
        docs_url="https://developers.hubspot.com/docs/api/private-apps",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import contacts and deals into the vault",
                                        base.sync_action("hubspot"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega el token de acceso de tu app privada de HubSpot (Configuración → Integraciones → Apps privadas); concédele los permisos de lectura de contactos y tratos. Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en HubSpot.",
    token_help_en="Paste the access token of your HubSpot private app (Settings → Integrations → Private Apps); give it read access to contacts and deals. It is stored only in the system keychain. Read-only: nothing is ever written to HubSpot.",
))

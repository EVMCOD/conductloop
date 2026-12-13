"""Zendesk Support (subdomain + email + API token) — read-only: the recent
tickets of the support desk land in the vault as clean, searchable documents.

The credential is a **Zendesk API token**: a token paired with the email of
the agent, plus the subdomain the desk lives in (``acme.zendesk.com``). The
three travel in a single paste — ``<subdomain>|<email>:<token>`` — and the
whole thing lives only in the OS keychain (``connector_tokens``): it is never
written to the database, never logged, never put in a URL and never pasted
into a document.

Zendesk asks for the token in ``Authorization: Basic`` with the agent email
and the ``/token`` suffix as the user (``ana@example.test/token:``), so the
connector reads its own credential, builds that header and sends it; the raw
paste never travels.

The subdomain is the one host that is not known in advance, so it travels
with the credential: the kit only talks to it over https and only when it
resolves to a public address, the same rule the RSS connector applies to the
feeds the user configures.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 most recently updated tickets of the desk.
"""
from __future__ import annotations

import base64
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

LIMIT = 25                       # how many recent tickets are read
CREDENTIAL_FORMAT = "subdomain|email:api_token"

# A Zendesk desk is always <subdomain>.zendesk.com: the Support API answers
# there and nowhere else, so no other host is ever asked for a credential.
SUBDOMAIN_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")

# The two failures a user can fix by themselves. The credential is never
# part of the message: a message can end up in a log, in the audit trail or
# on screen.
AUTH_401 = ("zendesk: the credential was rejected (401). Check the subdomain, the email "
            "and the API token (Admin Center → Apps and integrations → Zendesk API "
            "→ API tokens).")
AUTH_403 = ("zendesk: the account cannot read this data (403). The API token needs "
            "the read scope on tickets and the agent must have access to them.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _subdomain(raw: str) -> str:
    """The subdomain, from ``acme``, ``acme.zendesk.com`` or the full URL.

    The value is never echoed back in an error: the message says what is
    wrong, not what was pasted.
    """
    host = (raw or "").strip().lower()
    if "://" in host:
        host = host.split("://", 1)[1]
    host = host.split("/", 1)[0].strip()
    if host.endswith(".zendesk.com"):
        host = host[: -len(".zendesk.com")]
    if not SUBDOMAIN_RE.fullmatch(host):
        raise ValueError("zendesk: the credential must be «" + CREDENTIAL_FORMAT + "» "
                         "(for example «acme.zendesk.com|ana@example.com:token»)")
    return host


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: ``<subdomain>|<email>:<api_token>``.

    What the kit gets is the Authorization header Zendesk asks for (Basic,
    with the email and the ``/token`` suffix) and the host it may talk to.
    The credential itself stays in the keychain: only the header travels.
    """
    subdomain, sep, rest = (paste or "").strip().partition("|")
    if not sep:
        raise ValueError("zendesk: the credential must be «" + CREDENTIAL_FORMAT + "»")
    email, sep2, api_token = rest.strip().partition(":")
    email = email.strip()
    api_token = api_token.strip()
    if not sep2 or "@" not in email or not api_token:
        raise ValueError("zendesk: the credential must be «" + CREDENTIAL_FORMAT + "»")
    host = _subdomain(subdomain)
    raw = f"{email}/token:{api_token}".encode()
    return dict(subdomain=host, email=email,
                header="Basic " + base64.b64encode(raw).decode("ascii"),
                hosts=(f"{host}.zendesk.com",))


def _url(c: base.TokenClient, path: str) -> str:
    subdomain = str(c.parts.get("subdomain") or "")
    if not subdomain:
        raise base.TokenError("bad_config", "zendesk: the credential has no subdomain", 400)
    return f"https://{subdomain}.zendesk.com{path}"


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Zendesk resource and map its failures to the kit's errors.

    Zendesk answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", _url(c, path), params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "zendesk: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"zendesk: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"zendesk: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "zendesk: the answer is not JSON", 502) from None


def _ts(value: Any) -> int:
    """Zendesk sends ISO timestamps (``2024-05-01T10:00:00Z``)."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value).strip()
    if not s:
        return 0
    s = s.replace("Z", "+00:00")
    m = re.search(r"([+-]\d{2})(\d{2})$", s)
    if m:
        s = s[:m.start()] + m.group(1) + ":" + m.group(2)
    try:
        return int(datetime.fromisoformat(s).timestamp())
    except ValueError:
        return 0


def _day(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d") if ts else ""


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _requester(ticket: dict) -> str:
    """Who opened the ticket, as one readable name."""
    who = ticket.get("requester")
    if not isinstance(who, dict):
        return _text(who)
    name = _text(who.get("name"))
    email = _text(who.get("email"))
    return f"{name} ({email})" if name and email else (name or email)


def _ticket_tags(ticket: dict) -> list[str]:
    """The labels of the ticket: a list, or a comma-separated string."""
    raw = ticket.get("tags")
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, list):
        return []
    return [_text(t) for t in raw if _text(t)]


def _description(value: Any, limit: int = 400) -> str:
    """The body of the ticket, as one clean paragraph.

    The text is squeezed into a single line and cut, so the document holds
    something searchable and not a wall of newlines.
    """
    s = _text(value)
    if not s:
        return ""
    s = re.sub(r"\s+", " ", s)
    return s.strip()[:limit]


def whoami(c: base.TokenClient) -> str:
    """The connection test: the credential is accepted and the desk answers."""
    answer = _get(c, "/api/v2/users/me.json")
    user = answer.get("user") if isinstance(answer, dict) else None
    if not isinstance(user, dict):
        raise base.TokenError("bad_response", "zendesk: the answer is not a user", 502)
    label = _text(user.get("name") or user.get("email"))
    subdomain = _text(c.parts.get("subdomain"))
    if label and subdomain:
        return f"{label} ({subdomain}.zendesk.com)"
    return label or subdomain or "Zendesk"


def _ticket(ticket: dict, subdomain: str) -> base.Item:
    """One ticket, as a vault document."""
    tid = _text(ticket.get("id"))
    subject = _text(ticket.get("subject"))
    status = _text(ticket.get("status"))
    priority = _text(ticket.get("priority"))
    requester = _requester(ticket)
    updated = _ts(ticket.get("updated_at"))
    labels = _ticket_tags(ticket)
    lines = [f"Zendesk ticket {tid}"]
    for label, value in (("subject", subject), ("status", status), ("priority", priority),
                         ("requester", requester), ("created", _day(_ts(ticket.get("created_at")))),
                         ("updated", _day(updated)), ("tags", ", ".join(labels[:10])),
                         ("description", _description(ticket.get("description")))):
        if value:
            lines.append(f"{label}: {value}")
    title = " · ".join(p for p in (tid, subject) if p)
    tags = (["zendesk", "ticket"] + ([_slug(status)] if status else [])
            + ([_slug(priority)] if priority else []) + [_slug(t) for t in labels[:5]])
    return base.Item(kind="ticket", key=tid, title=title,
                     content="\n".join(lines),
                     url=f"https://{subdomain}.zendesk.com/agent/tickets/{tid}",
                     updated=updated,
                     tags=tuple(t for t in tags if t)[:10])


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the recent tickets of the desk, as vault documents."""
    answer = _get(c, "/api/v2/tickets.json", {"per_page": LIMIT})
    tickets = answer.get("tickets") if isinstance(answer, dict) else None
    if not isinstance(tickets, list):
        raise base.TokenError("bad_response", "zendesk: the answer is not a list of tickets", 502)
    subdomain = _text(c.parts.get("subdomain"))
    for ticket in tickets:
        if isinstance(ticket, dict) and ticket.get("id") is not None:
            yield _ticket(ticket, subdomain)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="zendesk", name="Zendesk", auth="token", allowed_hosts=("*.zendesk.com",),
        description="Recent support tickets of your Zendesk desk",
        description_es="Tickets de soporte recientes de tu mesa de Zendesk",
        category="work", brand="#03363D",
        docs_url="https://developer.zendesk.com/api-reference/ticketing/introduction/",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import tickets into the vault",
                                        base.sync_action("zendesk"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The credential is more than one secret (subdomain + email + API
    # token): the connector reads the paste and the kit sends only the
    # header Zendesk asks for. The desk itself is not in ``allowed_hosts`` —
    # it travels with the credential, and the kit checks that it resolves to
    # a public address.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu credencial de Zendesk con este formato: «subdominio|correo:token» (por ejemplo «acme.zendesk.com|ana@acme.com:xxxx»). El token de API se crea en Admin Center → Apps e integraciones → Zendesk API → Tokens de API. Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Zendesk.",
    token_help_en="Paste your Zendesk credential like this: «subdomain|email:token» (for example «acme.zendesk.com|ana@acme.com:xxxx»). Create the API token in Admin Center → Apps and integrations → Zendesk API → API tokens. It is stored only in the system keychain. Read-only: nothing is ever written to Zendesk.",
))

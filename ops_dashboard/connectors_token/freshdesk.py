"""Freshdesk Support (subdomain + API key) - read-only: the recent tickets of
the support desk land in the vault as clean, searchable documents.

The credential is a **Freshdesk API key** plus the subdomain the desk lives
in (``acme.freshdesk.com``). The two travel in a single paste -
``<subdomain>|<api_key>`` - and the whole thing lives only in the OS keychain
(``connector_tokens``): it is never written to the database, never logged,
never put in a URL and never pasted into a document.

Freshdesk asks for the key in ``Authorization: Basic`` with the key as the
user and ``X`` as the password (``<api_key>:X``), so the connector reads its
own credential, builds that header and sends it; the raw paste never
travels.

The subdomain is the one host that is not known in advance, so it travels
with the credential: the kit only talks to it over https and only when it
resolves to a public address, the same rule the RSS connector applies to the
feeds the user configures.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 most recent tickets of the desk. Each ticket becomes one
document with its id, its subject, its status and its priority (Freshdesk
sends those two as numbers, and the connector translates them into the
names a person reads and the brain can search for), its type, when it was
created and last changed, its tags, its body and its link.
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
CREDENTIAL_FORMAT = "subdomain|api_key"

# A Freshdesk desk is always <subdomain>.freshdesk.com: the Support API
# answers there and nowhere else, so no other host is ever asked for a
# credential.
SUBDOMAIN_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")

# Freshdesk sends the status and the priority of a ticket as numbers. The
# names are what a person reads and what the brain can search for, so the
# numbers are translated here (and only here).
STATUS_NAMES = {2: "open", 3: "pending", 4: "resolved", 5: "closed"}
PRIORITY_NAMES = {1: "low", 2: "medium", 3: "high", 4: "urgent"}

# The two failures a user can fix by themselves. The credential is never
# part of the message: a message can end up in a log, in the audit trail or
# on screen.
AUTH_401 = ("freshdesk: the credential was rejected (401). Check the "
            "subdomain and the API key (Freshdesk -> Admin settings -> API "
            "keys) and make sure the key is not revoked.")
AUTH_403 = ("freshdesk: the account cannot read this data (403). The API key "
            "must be an admin or a supervisor key, and the agent must have "
            "access to the tickets of the desk.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}

_TAG = re.compile(r"<[^>]+>")


def _subdomain(raw: str) -> str:
    """The subdomain, from ``acme``, ``acme.freshdesk.com`` or the full URL.

    The value is never echoed back in an error: the message says what is
    wrong, not what was pasted.
    """
    host = (raw or "").strip().lower()
    if "://" in host:
        host = host.split("://", 1)[1]
    host = host.split("/", 1)[0].strip()
    if host.endswith(".freshdesk.com"):
        host = host[: -len(".freshdesk.com")]
    if not SUBDOMAIN_RE.fullmatch(host):
        raise ValueError("freshdesk: the credential must be «" + CREDENTIAL_FORMAT + "» "
                         "(for example «acme.freshdesk.com|api_key»)")
    return host


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: ``<subdomain>|<api_key>``.

    What the kit gets is the Authorization header Freshdesk asks for (Basic,
    with the API key as the user and ``X`` as the password) and the host it
    may talk to. The credential itself stays in the keychain: only the header
    travels.
    """
    subdomain, sep, api_key = (paste or "").strip().partition("|")
    if not sep:
        raise ValueError("freshdesk: the credential must be «" + CREDENTIAL_FORMAT + "»")
    host = _subdomain(subdomain)
    api_key = api_key.strip()
    if not api_key or "|" in api_key:
        raise ValueError("freshdesk: the credential must be «" + CREDENTIAL_FORMAT + "»")
    if any(ch.isspace() for ch in api_key):
        raise ValueError("freshdesk: paste the API key without spaces")
    if len(api_key) > 512:
        raise ValueError("freshdesk: the credential must be «" + CREDENTIAL_FORMAT + "»")
    raw = f"{api_key}:X".encode()
    return dict(subdomain=host,
                header="Basic " + base64.b64encode(raw).decode("ascii"),
                hosts=(f"{host}.freshdesk.com",))


def _url(c: base.TokenClient, path: str) -> str:
    subdomain = str(c.parts.get("subdomain") or "")
    if not subdomain:
        raise base.TokenError("bad_config", "freshdesk: the credential has no subdomain", 400)
    return f"https://{subdomain}.freshdesk.com{path}"


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Freshdesk resource and map its failures to the kit's errors.

    Freshdesk answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", _url(c, path), params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "freshdesk: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"freshdesk: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"freshdesk: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "freshdesk: the answer is not JSON", 502) from None


def _ts(value: Any) -> int:
    """Freshdesk sends ISO timestamps (``2024-05-02T10:30:00Z``)."""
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


def _name(value: Any, names: dict[int, str]) -> str:
    """The name of a status or a priority, whatever shape it comes in.

    Freshdesk sends a number; a name is what a person reads and what the
    brain can search for. A name that already comes as a name is kept.
    """
    if isinstance(value, bool):
        return ""
    if isinstance(value, int):
        return names.get(value, str(value))
    return _text(value)


def _tags(value: Any) -> list[str]:
    """The tags of a ticket: a list, or a comma-separated string."""
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list):
        return []
    return [t for t in (_text(v) for v in value) if t]


def _description(value: Any, limit: int = 400) -> str:
    """The body of the ticket, as one clean paragraph.

    The text is squeezed into a single line and cut, so the document holds
    something searchable and not a wall of newlines.
    """
    s = _text(value)
    if not s:
        return ""
    s = _TAG.sub(" ", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()[:limit]


def whoami(c: base.TokenClient) -> str:
    """The connection test: the credential is accepted and the desk answers."""
    answer = _get(c, "/api/v2/agents/me")
    agent = answer if isinstance(answer, dict) else None
    if not isinstance(agent, dict):
        raise base.TokenError("bad_response", "freshdesk: the answer is not an agent", 502)
    label = _text(agent.get("name")) or _text(agent.get("email"))
    subdomain = _text(c.parts.get("subdomain"))
    if label and subdomain:
        return f"{label} ({subdomain}.freshdesk.com)"
    return label or subdomain or "Freshdesk"


def _ticket(ticket: dict, subdomain: str) -> base.Item:
    """One ticket, as a vault document."""
    tid = _text(ticket.get("id"))
    subject = _text(ticket.get("subject"))
    status = _name(ticket.get("status"), STATUS_NAMES)
    priority = _name(ticket.get("priority"), PRIORITY_NAMES)
    kind = _text(ticket.get("type"))
    updated = _ts(ticket.get("updated_at"))
    labels = _tags(ticket.get("tags"))
    body = ticket.get("description_text")
    if not _text(body):
        body = ticket.get("description")
    lines = [f"Freshdesk ticket {tid}"]
    for label, value in (("subject", subject), ("status", status), ("priority", priority),
                         ("type", kind), ("created", _day(_ts(ticket.get("created_at")))),
                         ("updated", _day(updated)), ("tags", ", ".join(labels[:10])),
                         ("description", _description(body))):
        if value:
            lines.append(f"{label}: {value}")
    title = " · ".join(p for p in (tid, subject) if p)
    tags = (["freshdesk", "ticket"] + ([_slug(status)] if status else [])
            + ([_slug(priority)] if priority else []) + [_slug(t) for t in labels[:5]])
    return base.Item(kind="ticket", key=tid, title=title,
                     content="\n".join(lines),
                     url=f"https://{subdomain}.freshdesk.com/agent/tickets/{tid}",
                     updated=updated,
                     tags=tuple(t for t in tags if t)[:10])


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the recent tickets of the desk, as vault documents."""
    answer = _get(c, "/api/v2/tickets", {"per_page": LIMIT})
    tickets = answer
    if isinstance(answer, dict):
        # Some answers wrap the list in an object; both are read, so a change
        # of shape upstream does not break the sync.
        tickets = answer.get("tickets")
    if not isinstance(tickets, list):
        raise base.TokenError("bad_response", "freshdesk: the answer is not a list of tickets", 502)
    subdomain = _text(c.parts.get("subdomain"))
    for ticket in tickets:
        if isinstance(ticket, dict) and ticket.get("id") is not None:
            yield _ticket(ticket, subdomain)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="freshdesk", name="Freshdesk", auth="token", allowed_hosts=("*.freshdesk.com",),
        description="Recent support tickets of your Freshdesk desk",
        description_es="Tickets de soporte recientes de tu mesa de Freshdesk",
        category="work", brand="#00C39C",
        docs_url="https://developers.freshdesk.com/api/",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import tickets into the vault",
                                        base.sync_action("freshdesk"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The credential is more than one thing (the subdomain + the API key):
    # the connector reads the paste and the kit sends only the header
    # Freshdesk asks for. The desk itself is not in ``allowed_hosts`` - it
    # travels with the credential, and the kit checks that it resolves to a
    # public address.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu credencial de Freshdesk con este formato: «subdominio|clave_api» (por ejemplo «acme.freshdesk.com|clave_api»). La clave de API se crea en Freshdesk → Ajustes de administrador → Claves API. Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Freshdesk.",
    token_help_en="Paste your Freshdesk credential like this: «subdomain|api_key» (for example «acme.freshdesk.com|api_key»). Create the API key in Freshdesk → Admin settings → API keys. It is stored only in the system keychain. Read-only: nothing is ever written to Freshdesk.",
))

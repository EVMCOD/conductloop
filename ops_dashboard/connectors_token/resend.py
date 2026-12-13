"""Resend (API key) — read-only: the sending domains and the audiences of
the account land in the vault as clean, searchable documents.

The credential is a **Resend API key**: a key that belongs to one account
and to the scopes that account granted. It lives only in the OS keychain
(``connector_tokens``): it is never written to the database, never logged,
never put in a URL and never pasted into a document.

The key travels in one header, ``Authorization: Bearer <key>``, and nowhere
else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the domains the account sends from (their status — verified or still
pending — their region, when they were created and their DNS records) and
the most recent audiences (the lists the account sends to).
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.resend.com"
DOMAINS_LIMIT = 25               # how many domains are read
AUDIENCES_LIMIT = 25             # how many recent audiences are read
MAX_RECORDS = 8                  # how many DNS records of a domain are listed

# The two failures a user can fix by themselves. The key is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("resend: the API key was rejected (401). Paste a valid Resend API "
          "key (Resend → API Keys → Create API key) and make sure it is not "
          "revoked."),
    403: ("resend: the key was accepted but may not read this (403). "
          "Check that the key belongs to this account and that it has not "
          "been revoked."),
}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Resend resource and map its failures to the kit's errors.

    Resend answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "resend: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"resend: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"resend: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "resend: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Resend sends ISO timestamps (``2024-05-02T09:00:00Z``)."""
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


def _rows(answer: Any, what: str) -> tuple[list[dict], bool]:
    """The rows of a Resend list, and whether there was more behind them.

    A Resend list answers with the rows under ``data`` and a ``has_more``
    flag: the flag says there is a next page, so nothing is pruned as if
    the set were complete.
    """
    items = answer.get("data") if isinstance(answer, dict) else None
    if not isinstance(items, list):
        raise base.TokenError("bad_response", f"resend: the answer has no {what}", 502)
    rows = [row for row in items if isinstance(row, dict)]
    more = bool(answer.get("has_more")) if isinstance(answer, dict) else False
    return rows, more


def _domains(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The domains of the account, and whether there were more than we read."""
    rows, more = _rows(_get(c, "/domains"), "domains")
    return rows[:DOMAINS_LIMIT], more or len(rows) >= DOMAINS_LIMIT


def _audiences(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The audiences of the account, and whether there were more than we read."""
    rows, more = _rows(_get(c, "/audiences"), "audiences")
    rows = sorted(rows, key=lambda row: _ts(row.get("created_at")), reverse=True)
    return rows[:AUDIENCES_LIMIT], more or len(rows) >= AUDIENCES_LIMIT


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the domains answer."""
    domains, _more = _domains(c)
    names = [_text(d.get("name")) for d in domains]
    names = [n for n in names if n]
    if not names:
        return "Resend"
    if len(names) == 1:
        return f"Resend ({names[0]})"
    return f"Resend ({len(names)} domains)"


def _record_lines(domain: dict) -> list[str]:
    """The DNS records of a domain: their type and their status.

    The values are public DNS values, not secrets, but only the type and
    the status are kept: the document says what has to be in place, not
    the whole DNS zone.
    """
    records = domain.get("records")
    if not isinstance(records, list):
        return []
    lines = []
    for record in records[:MAX_RECORDS]:
        if not isinstance(record, dict):
            continue
        kind = _text(record.get("record")) or _text(record.get("type"))
        status = _text(record.get("status"))
        if not kind:
            continue
        lines.append(f"record: {kind}" + (f" ({status})" if status else ""))
    return lines


def _domain_item(domain: dict) -> base.Item | None:
    """One domain, as a vault document."""
    name = _text(domain.get("name"))
    if not name:
        return None
    domain_id = _text(domain.get("id"))
    status = _text(domain.get("status"))
    region = _text(domain.get("region"))
    created = _text(domain.get("created_at"))

    lines = [f"Resend domain: {name}", f"domain: {name}"]
    if domain_id:
        lines.append(f"domain id: {domain_id}")
    if status:
        lines.append(f"status: {status}")
    if region:
        lines.append(f"region: {region}")
    if created:
        lines.append(f"created: {_moment(created)}")
    lines.extend(_record_lines(domain))

    tags = ["resend", "domain"]
    if status:
        tags.append(status)
    return base.Item(kind="domain", key=domain_id or _slug(name), title=name,
                     content="\n".join(lines), updated=_ts(created),
                     tags=tuple(tags))


def _audience_item(audience: dict) -> base.Item | None:
    """One audience, as a vault document."""
    name = _text(audience.get("name"))
    audience_id = _text(audience.get("id"))
    if not name and not audience_id:
        return None
    title = name or audience_id
    created = _text(audience.get("created_at"))

    lines = [f"Resend audience: {title}"]
    if name:
        lines.append(f"audience: {name}")
    if audience_id:
        lines.append(f"audience id: {audience_id}")
    if created:
        lines.append(f"created: {_moment(created)}")

    return base.Item(kind="audience", key=audience_id or _slug(title), title=title,
                     content="\n".join(lines), updated=_ts(created),
                     tags=("resend", "audience"))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the domains and the recent audiences, as vault documents."""
    partial = False

    domains, more_domains = _domains(c)
    for domain in domains[:DOMAINS_LIMIT]:
        item = _domain_item(domain)
        if item is not None:
            yield item
    partial = partial or more_domains

    audiences, more_audiences = _audiences(c)
    for audience in audiences[:AUDIENCES_LIMIT]:
        item = _audience_item(audience)
        if item is not None:
            yield item
    partial = partial or more_audiences

    if partial:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="resend", name="Resend", auth="token", allowed_hosts=("api.resend.com",),
        description="Email sending: the domains you send from and your audiences",
        description_es="Envío de correo: los dominios desde los que envías y tus audiencias",
        category="work", brand="#000000",
        docs_url="https://resend.com/docs/api-reference",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import domains and audiences into the vault",
                                        base.sync_action("resend"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The key travels in one header (``Authorization: Bearer <key>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu clave de API de Resend (Resend → API Keys → Create API key). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Resend.",
    token_help_en="Paste your Resend API key (Resend → API Keys → Create API key). It is stored only in the system keychain. Read-only: nothing is ever written to Resend.",
))

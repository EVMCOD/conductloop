"""Cloudflare (API token) — read-only: the zones (domains) of the account
land in the vault as clean, searchable documents.

The credential is a **Cloudflare API Token**: a token that belongs to one
account and to the permissions that account granted (``Zone:Read`` is
enough to list the zones). It lives only in the OS keychain
(``connector_tokens``): it is never written to the database, never logged,
never put in a URL and never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 first zones of the account (name, status, plan, name servers
and the last change).
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.cloudflare.com/client/v4"
LIMIT = 25                       # how many zones are read

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("cloudflare: the API token was rejected (401). Paste a valid "
          "Cloudflare API token (Cloudflare → My Profile → API Tokens) and "
          "make sure it is not revoked."),
    403: ("cloudflare: the token was accepted but may not read this (403). "
          "Give the token the Zone:Read permission (and User API Tokens Read "
          "to verify it), and make sure it has not expired."),
}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Cloudflare resource and map its failures to the kit errors.

    Cloudflare answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "cloudflare: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"cloudflare: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"cloudflare: HTTP {r.status_code}", 502)
    try:
        answer = r.json()
    except ValueError:
        raise base.TokenError("bad_response", "cloudflare: the answer is not JSON", 502) from None
    if isinstance(answer, dict) and answer.get("success") is False:
        # Cloudflare sometimes answers 200 with ``success: false`` and the
        # reason in ``errors``. Say the reason, never the token.
        raise base.TokenError("bad_response", _errors(answer), 502)
    return answer


def _errors(answer: dict) -> str:
    """The first error Cloudflare reports, in one short line."""
    errors = answer.get("errors")
    if isinstance(errors, list):
        for e in errors:
            if isinstance(e, dict):
                message = str(e.get("message") or e.get("code") or "").strip()
            else:
                message = str(e or "").strip()
            if message:
                return f"cloudflare: {message[:200]}"
    return "cloudflare: the request was refused"


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Cloudflare sends ISO timestamps (``2024-05-02T09:15:00.000Z``)."""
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
    ts = _ts(value)
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")


def _zones(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The zones of the account, and whether there were more than we read."""
    answer = _get(c, "/zones", {"per_page": LIMIT})
    result = answer.get("result") if isinstance(answer, dict) else answer
    if not isinstance(result, list):
        raise base.TokenError("bad_response", "cloudflare: the zones answer is not a list", 502)
    zones = [z for z in result if isinstance(z, dict)]
    return zones[:LIMIT], _has_more(answer, len(zones))


def _has_more(answer: Any, count: int) -> bool:
    """Whether there was more than what was read.

    A full page means there may be more behind it: say so, so nothing is
    pruned as if the set were complete.
    """
    if count >= LIMIT:
        return True
    if isinstance(answer, dict):
        info = answer.get("result_info")
        if isinstance(info, dict):
            total = info.get("total_count")
            if isinstance(total, (int, float)) and total > count:
                return True
            pages = info.get("total_pages")
            if isinstance(pages, (int, float)) and pages > 1:
                return True
    return False


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and Cloudflare answers."""
    answer = _get(c, "/user/tokens/verify")
    result = answer.get("result") if isinstance(answer, dict) else None
    if not isinstance(result, dict):
        raise base.TokenError("bad_response", "cloudflare: the answer is not a token check", 502)
    status = _text(result.get("status")).lower()
    if status and status != "active":
        raise base.TokenError("unauthorized", f"cloudflare: the token is {status}", 401)
    expires = _ts(result.get("expires_on"))
    if expires and expires < int(datetime.now(tz=UTC).timestamp()):
        raise base.TokenError("unauthorized", "cloudflare: the token has expired", 401)
    token_id = _text(result.get("id"))
    if token_id:
        return f"Cloudflare token {token_id} (active)"
    return "Cloudflare API token (active)"


def _zone_item(zone: dict) -> base.Item:
    """One zone, as a vault document."""
    zid = _text(zone.get("id"))
    name = _text(zone.get("name"))
    status = _text(zone.get("status")).lower()
    plan = zone.get("plan")
    plan = plan if isinstance(plan, dict) else {}
    plan_name = _text(plan.get("name")) or _text(plan.get("id"))
    servers = zone.get("name_servers")
    servers = [_text(s) for s in servers if _text(s)] if isinstance(servers, list) else []
    modified = _ts(zone.get("modified_on"))
    lines = [f"Cloudflare zone {name or zid}"]
    for label, value in (("zone", name), ("status", status), ("plan", plan_name),
                         ("name servers", ", ".join(servers)),
                         ("modified", _moment(zone.get("modified_on")))):
        if value:
            lines.append(f"{label}: {value}")
    tags = ["cloudflare", "zone"]
    if status:
        tags.append(_slug(status))
    if plan_name:
        tags.append(_slug(plan_name))
    return base.Item(kind="zone", key=zid, title=name or f"Zone {zid}",
                     content="\n".join(lines),
                     updated=modified,
                     tags=tuple(t for t in tags if t))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the zones of the account, as vault documents."""
    zones, more = _zones(c)
    for zone in zones[:LIMIT]:
        if _text(zone.get("id")):
            yield _zone_item(zone)
    if more:
        # More was there than we read: say so, so nothing is pruned as if the
        # set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="cloudflare", name="Cloudflare", auth="token", allowed_hosts=("api.cloudflare.com",),
        description="Zones (domains) of your Cloudflare account",
        description_es="Zonas (dominios) de tu cuenta de Cloudflare",
        category="work", brand="#F6821F",
        docs_url="https://developers.cloudflare.com/fundamentals/api/get-started/create-token/",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import zones into the vault",
                                        base.sync_action("cloudflare"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de API de Cloudflare (Cloudflare → Mi perfil → Tokens de API) con los permisos de lectura (Zone:Read). El token viaja solo en la cabecera Authorization: Bearer y se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Cloudflare.",
    token_help_en="Paste your Cloudflare API token (Cloudflare → My Profile → API Tokens) with the read permissions (Zone:Read). The token travels only in the Authorization: Bearer header and is stored only in the system keychain. Read-only: nothing is ever written to Cloudflare.",
))

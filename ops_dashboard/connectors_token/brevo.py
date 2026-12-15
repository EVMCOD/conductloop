"""Brevo (API key) - read-only: the account, the email campaigns and the
contact lists land in the vault as clean, searchable documents.

The credential is a **Brevo API key** (Brevo -> SMTP & API -> API keys). It
lives only in the OS keychain (``connector_tokens``): it is never written to
the database, never logged, never put in a URL and never pasted into a
document.

Brevo does not want the key in ``Authorization``: it wants it in its own
header, ``api-key: <key>``. So the connector reads its own credential, keeps
the key in the parts of the credential and sends that header itself. The kit
puts nothing in a URL, and the key travels in exactly one header.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the account, the most recent email campaigns (what was sent, to whom
and how it performed) and the contact lists.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.brevo.com/v3"
CAMPAIGNS_LIMIT = 25               # how many recent campaigns are read
LISTS_LIMIT = 25                   # how many contact lists are read

# The action takes no arguments.
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The shape of a Brevo API key: a string of letters and digits (and the few
# punctuation characters a key may carry). Only that shape is accepted, so a
# paste that is not a key is refused before anything is stored. The value
# itself is never echoed back.
TOKEN_RE = re.compile(r"^[A-Za-z0-9._~+/=-]{16,512}$")

# The two failures a user can fix by themselves. The key is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("brevo: the API key was rejected (401). Paste a valid Brevo "
            "API key (Brevo -> SMTP & API -> API keys) and make sure it is "
            "not revoked.")
AUTH_403 = ("brevo: the key was accepted but may not read this (403). "
            "Check that the key belongs to this account, that it has not "
            "been revoked and that it can read the campaigns.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: the Brevo API key, and nothing else.

    What the kit gets is the key itself; the credential stays in the
    keychain and only the header travels. Nothing from the paste is echoed
    back - the message says what is wrong, never what was pasted.
    """
    token = (paste or "").strip()
    if not token:
        raise ValueError("brevo: paste your Brevo API key")
    if not TOKEN_RE.fullmatch(token):
        raise ValueError("brevo: that does not look like a Brevo API key")
    return dict(token=token)


def _headers(c: base.TokenClient) -> dict[str, str]:
    """The one header the key travels in.

    The key is read from the parts of the credential (the connector put it
    there), never from a URL and never from a second header.
    """
    token = str(c.parts.get("token") or "").strip()
    if not token:
        raise base.TokenError("not_connected", "brevo: the API key is missing", 409)
    return {"api-key": token, "Accept": "application/json"}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Brevo resource and map its failures to the kit's errors.

    Brevo answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params, headers=_headers(c))
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "brevo: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "brevo: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"brevo: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"brevo: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "brevo: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """Brevo sends ISO timestamps (``2024-01-05T09:00:00Z``)."""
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
    """The rows of a Brevo list, whatever shape the answer comes in.

    Brevo answers with the rows under ``data``; a plain list is read too,
    so a change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get("data")
        if rows is None:
            rows = answer.get(what)
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"brevo: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _has_more(answer: Any, limit: int) -> bool:
    """Whether there are more rows than the ones that were read.

    Brevo answers with ``total``: more items than the ones returned means
    there is another page behind, so nothing is pruned as if the set were
    complete.
    """
    if not isinstance(answer, dict):
        return False
    total = answer.get("total")
    if isinstance(total, int) and total > limit:
        return True
    return False


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the account answers."""
    answer = _get(c, "/account")
    account = answer if isinstance(answer, dict) else {}
    company = _text(account.get("companyName"))
    email = _text(account.get("email"))
    if company and email:
        return f"Brevo ({company} - {email})"
    if company:
        return f"Brevo ({company})"
    if email:
        return f"Brevo ({email})"
    return "Brevo"


def _sender(campaign: dict) -> str:
    """Who sent the campaign: the name and the address."""
    sender = campaign.get("sender")
    sender = sender if isinstance(sender, dict) else {}
    name = _text(sender.get("name"))
    email = _text(sender.get("email"))
    return " · ".join(p for p in (name, email) if p)


def _stats(campaign: dict) -> dict:
    """The numbers of the campaign, wherever they are in the answer."""
    stats = campaign.get("statistics")
    stats = stats if isinstance(stats, dict) else {}
    global_stats = stats.get("globalStats")
    if isinstance(global_stats, dict):
        return global_stats
    return stats


def _campaign_item(row: dict) -> base.Item | None:
    """One campaign, as a vault document."""
    cid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not cid and not name:
        return None
    status = _text(row.get("status"))
    subject = _text(row.get("subject"))
    stats = _stats(row)
    lines = [f"Brevo campaign: {name or cid}"]
    for label, value in (("id", cid), ("name", name), ("subject", subject),
                         ("status", status), ("type", _text(row.get("type"))),
                         ("sender", _sender(row)),
                         ("scheduled at", _moment(row.get("scheduledAt"))),
                         ("sent at", _moment(row.get("sendAt"))),
                         ("created at", _moment(row.get("createdAt"))),
                         ("updated at", _moment(row.get("modifiedAt")))):
        if value:
            lines.append(f"{label}: {value}")
    for metric in ("delivered", "opened", "clicked", "bounced", "unsubscribed", "spam"):
        metric_value = stats.get(metric)
        if metric_value is None:
            continue
        lines.append(f"{metric}: {metric_value}")
    title = name or f"Campaign {cid}"
    if status:
        title = f"{title} · {status}"
    return base.Item(kind="campaign", key=cid or name, title=title.strip(" ·"),
                     content="\n".join(lines),
                     updated=_ts(row.get("modifiedAt")) or _ts(row.get("createdAt")),
                     tags=tuple(t for t in ("brevo", "campaign", status) if t)[:10])


def _list_item(row: dict) -> base.Item | None:
    """One contact list, as a vault document."""
    lid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not lid and not name:
        return None
    contacts = row.get("totalContacts")
    blacklisted = row.get("totalBlacklisted")
    lines = [f"Brevo list: {name or lid}"]
    for label, value in (("id", lid), ("name", name),
                         ("contacts", contacts if isinstance(contacts, int) else ""),
                         ("blacklisted", blacklisted if isinstance(blacklisted, int) else ""),
                         ("created at", _moment(row.get("createdAt"))),
                         ("updated at", _moment(row.get("updatedAt")))):
        if value != "" and value is not None:
            lines.append(f"{label}: {value}")
    return base.Item(kind="list", key=lid or name, title=name or lid,
                     content="\n".join(lines),
                     updated=_ts(row.get("updatedAt")) or _ts(row.get("createdAt")),
                     tags=("brevo", "list"))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the campaigns and the contact lists, as vault documents."""
    campaigns = _get(c, "/emailCampaigns", dict(count=CAMPAIGNS_LIMIT, offset=0, sort="desc"))
    rows = _rows(campaigns, "campaigns")
    for row in rows[:CAMPAIGNS_LIMIT]:
        item = _campaign_item(row)
        if item is not None:
            yield item
    if _has_more(campaigns, CAMPAIGNS_LIMIT) or len(rows) >= CAMPAIGNS_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    lists = _get(c, "/contacts/lists", dict(count=LISTS_LIMIT, offset=0))
    rows = _rows(lists, "lists")
    for row in rows[:LISTS_LIMIT]:
        item = _list_item(row)
        if item is not None:
            yield item
    if _has_more(lists, LISTS_LIMIT) or len(rows) >= LISTS_LIMIT:
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the campaigns and the contact lists into the vault",
                             base.sync_action("brevo"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="brevo", name="Brevo", auth="token", allowed_hosts=("api.brevo.com",),
        description="Your Brevo campaigns, contact lists and account",
        description_es="Tus campañas, listas de contactos y cuenta de Brevo",
        category="work", brand="#0B2265",
        docs_url="https://developers.brevo.com/reference/",
        actions=ACTIONS),
    # The key travels in one header (``api-key``) and nowhere else: never in
    # a URL, never in a body, never in a document. The connector reads its
    # own credential and the kit sends no header of its own.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu clave de API de Brevo (Brevo -> SMTP y API -> Claves de API). Se guarda solo en el llavero del sistema y viaja solo en la cabecera api-key. Solo lectura: nunca se escribe nada en Brevo.",
    token_help_en="Paste your Brevo API key (Brevo -> SMTP & API -> API keys). It is stored only in the system keychain and travels only in the api-key header. Read-only: nothing is ever written to Brevo.",
))

"""Mailchimp (API key) — read-only: the audiences of the account and its most
recent campaigns land in the vault as clean, searchable documents.

The credential is a **Mailchimp API key**: a key that belongs to one account
and to the scopes that account granted. It lives only in the OS keychain
(``connector_tokens``): it is never written to the database, never logged,
never put in a URL and never pasted into a document.

A Mailchimp key carries the datacenter of the account in its own suffix
(``<key>-<dc>``, for example ``…-us7``): the API of the account lives at
``https://<dc>.api.mailchimp.com``. The connector reads that suffix itself
and builds the host from it; the key itself travels in one header,
``Authorization: Basic base64(anystring:<key>)``, and nowhere else: not in the
query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the audiences (the lists the account sends to) and the most recent
campaigns, as clean documents.
"""
from __future__ import annotations

import base64
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API_VERSION = "3.0"               # the Mailchimp API version this connector speaks
LISTS_LIMIT = 25                  # how many audiences are read
CAMPAIGNS_LIMIT = 25              # how many recent campaigns are read

# The datacenter is the suffix of the key (``…-us7``): only the shape
# Mailchimp gives it is accepted, so the host is never built out of
# something a paste made up.
DC_RE = re.compile(r"^[a-z]{2}[0-9]{1,2}$")
# The key itself: Mailchimp hands out a long hexadecimal string.
KEY_RE = re.compile(r"^[A-Za-z0-9]{8,64}$")

# The action takes no arguments.
NO_ARGS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The key is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("mailchimp: the API key was rejected (401). Paste a valid Mailchimp "
            "API key (Mailchimp → Account → Extras → API keys) and make sure "
            "it is not revoked.")
AUTH_403 = ("mailchimp: the key was accepted but may not read this (403). "
            "Check that the key belongs to this account and that it has not "
            "been revoked.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: ``<key>-<datacenter>``.

    What the kit gets is the Authorization header Mailchimp asks for
    (Basic, with any user name and the key) and the host it may talk to.
    The credential itself stays in the keychain: only the header travels.

    The datacenter is taken from the suffix after the last ``-``: the key
    never goes into a URL, a body or a document, and nothing of the paste
    is echoed back in an error.
    """
    raw = (paste or "").strip()
    key, sep, dc = raw.rpartition("-")
    key = key.strip()
    dc = dc.strip().lower()
    if not sep or not key or not dc:
        raise ValueError("mailchimp: the API key must be «<key>-<datacenter>»: "
                         "the datacenter is the suffix after the last dash "
                         "(for example «us7»)")
    if not KEY_RE.fullmatch(key):
        raise ValueError("mailchimp: the API key does not have the expected shape")
    if not DC_RE.fullmatch(dc):
        raise ValueError("mailchimp: the datacenter suffix is not valid "
                         "(it looks like «us7» or «eu1»)")
    host = f"{dc}.api.mailchimp.com"
    raw_auth = f"anystring:{key}".encode()
    return dict(dc=dc, host=host,
                header="Basic " + base64.b64encode(raw_auth).decode("ascii"),
                hosts=(host,))


def _host(c: base.TokenClient) -> str:
    """The host of the account, from the datacenter of the key."""
    host = str(c.parts.get("host") or "")
    if not host:
        raise base.TokenError("bad_config", "mailchimp: the credential has no datacenter", 400)
    return host


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Mailchimp resource and map its failures to the kit's errors.

    Mailchimp answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", f"https://{_host(c)}/{API_VERSION}{path}", params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found",
                              "mailchimp: the datacenter of the key does not answer (404). "
                              "Check the «-<dc>» suffix of your API key.", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "mailchimp: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"mailchimp: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"mailchimp: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "mailchimp: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Mailchimp sends ISO timestamps (``2024-05-20T10:00:00+00:00``)."""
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


def _rate(value: Any) -> str:
    """A rate, as a percentage with one decimal."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{float(value) * 100:.1f}%"
    return ""


def _rows(answer: Any, what: str) -> tuple[list[dict], bool]:
    """The rows of a Mailchimp collection, and whether there was more behind.

    Mailchimp answers with the rows under the name of the collection and a
    ``total_items`` count: when the count is bigger than the page, there is
    another page behind, so nothing is pruned as if the set were complete.
    """
    items = answer.get(what) if isinstance(answer, dict) else None
    if not isinstance(items, list):
        raise base.TokenError("bad_response", f"mailchimp: the answer has no {what}", 502)
    rows = [row for row in items if isinstance(row, dict)]
    total = answer.get("total_items") if isinstance(answer, dict) else None
    more = isinstance(total, int) and not isinstance(total, bool) and total > len(rows)
    return rows, more


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the account answers."""
    _get(c, "/ping")
    dc = _text(c.parts.get("dc"))
    return f"Mailchimp ({dc})" if dc else "Mailchimp"


def _list_item(row: dict) -> base.Item | None:
    """One audience (a list), as a vault document."""
    name = _text(row.get("name"))
    list_id = _text(row.get("id"))
    if not name and not list_id:
        return None
    title = name or list_id
    raw_stats = row.get("stats")
    stats: dict = raw_stats if isinstance(raw_stats, dict) else {}
    created = _text(row.get("date_created"))
    updated = _text(row.get("date_updated"))

    lines = [f"Mailchimp audience: {title}"]
    if name:
        lines.append(f"audience: {name}")
    if list_id:
        lines.append(f"audience id: {list_id}")
    members = stats.get("member_count")
    if isinstance(members, int) and not isinstance(members, bool):
        lines.append(f"members: {members}")
    unsubscribed = stats.get("unsubscribe_count")
    if isinstance(unsubscribed, int) and not isinstance(unsubscribed, bool):
        lines.append(f"unsubscribed: {unsubscribed}")
    open_rate = _rate(stats.get("open_rate"))
    if open_rate:
        lines.append(f"open rate: {open_rate}")
    if created:
        lines.append(f"created: {_moment(created)}")
    if updated:
        lines.append(f"updated: {_moment(updated)}")

    tags = ["mailchimp", "audience"]
    if name:
        tags.append(_slug(name))
    return base.Item(kind="list", key=list_id or _slug(title), title=title,
                     content="\n".join(lines), updated=_ts(updated or created),
                     tags=tuple(t for t in tags if t)[:10])


def _campaign_item(row: dict) -> base.Item | None:
    """One campaign, as a vault document."""
    campaign_id = _text(row.get("id"))
    raw_settings = row.get("settings")
    settings: dict = raw_settings if isinstance(raw_settings, dict) else {}
    raw_report = row.get("report_summary")
    report: dict = raw_report if isinstance(raw_report, dict) else {}
    subject = _text(settings.get("subject_line")) or _text(settings.get("title"))
    if not subject and not campaign_id:
        return None
    title = subject or campaign_id
    status = _text(row.get("status"))
    kind = _text(row.get("type"))
    sent = _text(row.get("send_time"))
    web_id = _text(row.get("web_id"))

    lines = [f"Mailchimp campaign: {title}"]
    if campaign_id:
        lines.append(f"campaign id: {campaign_id}")
    if subject:
        lines.append(f"subject: {subject}")
    if status:
        lines.append(f"status: {status}")
    if kind:
        lines.append(f"type: {kind}")
    from_name = _text(settings.get("from_name"))
    if from_name:
        lines.append(f"from: {from_name}")
    if sent:
        lines.append(f"sent: {_moment(sent)}")
    emails_sent = row.get("emails_sent")
    if isinstance(emails_sent, int) and not isinstance(emails_sent, bool):
        lines.append(f"emails sent: {emails_sent}")
    open_rate = _rate(report.get("open_rate"))
    if open_rate:
        lines.append(f"open rate: {open_rate}")
    click_rate = _rate(report.get("click_rate"))
    if click_rate:
        lines.append(f"click rate: {click_rate}")

    tags = ["mailchimp", "campaign"]
    if status:
        tags.append(_slug(status))
    if kind:
        tags.append(_slug(kind))
    url = f"https://mailchimp.com/campaigns/{web_id}/reports" if web_id else ""
    return base.Item(kind="campaign", key=campaign_id or _slug(title), title=title,
                     content="\n".join(lines), url=url,
                     updated=_ts(sent), tags=tuple(t for t in tags if t)[:10])


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the audiences and the recent campaigns, as vault documents."""
    partial = False

    lists, more_lists = _rows(_get(c, "/lists", {"count": LISTS_LIMIT}), "lists")
    for row in lists[:LISTS_LIMIT]:
        item = _list_item(row)
        if item is not None:
            yield item
    partial = partial or more_lists or len(lists) > LISTS_LIMIT

    campaigns, more_campaigns = _rows(
        _get(c, "/campaigns", {"count": CAMPAIGNS_LIMIT, "sort_field": "send_time", "sort_dir": "DESC"}),
        "campaigns")
    for row in campaigns[:CAMPAIGNS_LIMIT]:
        item = _campaign_item(row)
        if item is not None:
            yield item
    partial = partial or more_campaigns or len(campaigns) > CAMPAIGNS_LIMIT

    if partial:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="mailchimp", name="Mailchimp", auth="token", allowed_hosts=("*.api.mailchimp.com",),
        description="Email marketing: your audiences and the latest campaigns",
        description_es="Email marketing: tus audiencias y las últimas campañas",
        category="work", brand="#FFE01B",
        docs_url="https://mailchimp.com/developer/marketing/api/",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import audiences and campaigns into the vault",
                                        base.sync_action("mailchimp"),
                                        input_schema=NO_ARGS),
        }),
    # The credential is the key and its datacenter: the connector reads the
    # paste and the kit sends only the header it asks for. The host is not
    # in ``allowed_hosts`` — it travels with the credential, and the kit
    # checks that it resolves to a public address.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu clave de API de Mailchimp con el sufijo del centro de datos: «<clave>-<dc>» (por ejemplo «tu_clave_api-us7»). La clave se crea en Mailchimp → Cuenta → Extras → Claves de API. Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Mailchimp.",
    token_help_en="Paste your Mailchimp API key with its datacenter suffix: «<key>-<dc>» (for example «your_api_key-us7»). Create the key in Mailchimp → Account → Extras → API keys. It is stored only in the system keychain. Read-only: nothing is ever written to Mailchimp.",
))


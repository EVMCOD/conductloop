"""Customer.io (API token) - read-only: the campaigns and the broadcasts of
the account land in the vault as clean, searchable documents.

The credential is a **Customer.io API token** (Customer.io -> Settings ->
API keys). It lives only in the OS keychain (``connector_tokens``): it is
never written to the database, never logged, never put in a URL and never
pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the campaigns (``GET /campaigns``) and the broadcasts
(``GET /broadcasts``).
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.customer.io/v1"
CAMPAIGNS_LIMIT = 25             # how many campaigns are read
BROADCASTS_LIMIT = 25            # how many broadcasts are read
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("customerio: the API token was rejected (401). Paste a valid "
            "Customer.io API token (Customer.io -> Settings -> API keys) and "
            "make sure it has not been revoked.")
AUTH_403 = ("customerio: the token was accepted but may not read this (403). "
            "Check that the token belongs to this workspace and that it has "
            "not been revoked.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Customer.io resource and map its failures to the kit's errors.

    Customer.io answers with a JSON body and a status code; the kit speaks
    in error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "customerio: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "customerio: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"customerio: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"customerio: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "customerio: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """Customer.io sends unix seconds or ISO timestamps."""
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
    """The rows of a Customer.io list, whatever shape the answer comes in.

    Customer.io answers with a plain list; a dict with the rows under the
    name of the resource (``campaigns``, ``broadcasts``) is read too, so a
    change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get(what)
        if rows is None:
            rows = answer.get("data")
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"customerio: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _state(value: Any) -> str:
    """The state of a broadcast, as a word."""
    return _text(value).lower().replace("_", " ")


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the campaigns answer."""
    campaigns = _rows(_get(c, "/campaigns"), "campaigns")
    if not campaigns:
        return "Customer.io"
    return f"Customer.io ({len(campaigns)} campaigns)"


def _campaign_item(row: dict) -> base.Item | None:
    """One campaign, as a vault document."""
    cid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not cid and not name:
        return None
    lines = [f"Customer.io campaign {name or cid}"]
    for label, value in (("id", cid),
                         ("name", name),
                         ("type", _text(row.get("type"))),
                         ("created at", _moment(row.get("created")
                                                or row.get("created_at"))),
                         ("updated at", _moment(row.get("updated")
                                                or row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="campaign", key=cid or name, title=name or f"Campaign {cid}",
                     content="\n".join(lines),
                     updated=_ts(row.get("updated") or row.get("updated_at"))
                     or _ts(row.get("created") or row.get("created_at")),
                     tags=("customerio", "campaign"))


def _broadcast_item(row: dict, campaigns: dict[str, str]) -> base.Item | None:
    """One broadcast, as a vault document."""
    bid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not bid and not name:
        return None
    campaign_id = _text(row.get("campaign_id"))
    state = _state(row.get("state"))
    raw_stats = row.get("stats")
    stats: dict = raw_stats if isinstance(raw_stats, dict) else {}
    lines = [f"Customer.io broadcast {name or bid}"]
    for label, value in (("id", bid),
                         ("name", name),
                         ("subject", _text(row.get("subject"))),
                         ("state", state),
                         ("campaign", campaigns.get(campaign_id, "") or campaign_id),
                         ("segment", _text(row.get("segment_id"))),
                         ("recipients", _text(row.get("recipients")
                                              if row.get("recipients") is not None
                                              else stats.get("recipients"))),
                         ("delivered", _text(row.get("delivered")
                                             if row.get("delivered") is not None
                                             else stats.get("delivered"))),
                         ("created at", _moment(row.get("created")
                                                or row.get("created_at"))),
                         ("sent at", _moment(row.get("sent_at"))),
                         ("updated at", _moment(row.get("updated")
                                                or row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    title = f"{name or bid} · {state}" if state else (name or f"Broadcast {bid}")
    return base.Item(kind="broadcast", key=bid or name, title=title,
                     content="\n".join(lines),
                     updated=_ts(row.get("updated") or row.get("updated_at"))
                     or _ts(row.get("sent_at")) or _ts(row.get("created")),
                     tags=("customerio", "broadcast", state) if state
                     else ("customerio", "broadcast"))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the campaigns and the broadcasts, as vault documents."""
    rows = _rows(_get(c, "/campaigns"), "campaigns")
    campaigns: dict[str, str] = {}
    for row in rows[:CAMPAIGNS_LIMIT]:
        item = _campaign_item(row)
        if item is not None:
            yield item
        cid = _text(row.get("id"))
        if cid:
            campaigns[cid] = _text(row.get("name")) or cid
    if len(rows) >= CAMPAIGNS_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    rows = _rows(_get(c, "/broadcasts"), "broadcasts")
    for row in rows[:BROADCASTS_LIMIT]:
        item = _broadcast_item(row, campaigns)
        if item is not None:
            yield item
    if len(rows) >= BROADCASTS_LIMIT:
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the campaigns and the broadcasts into the vault",
                             base.sync_action("customerio"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="customerio", name="Customer.io", auth="token",
        allowed_hosts=("api.customer.io",),
        description="Your Customer.io campaigns and the broadcasts sent to your customers",
        description_es="Tus campañas de Customer.io y los envíos hechos a tus clientes",
        category="work", brand="#F26E21",
        docs_url="https://customer.io/docs/api/",
        actions=ACTIONS),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de API de Customer.io (Customer.io -> Ajustes -> Claves de API). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Customer.io.",
    token_help_en="Paste your Customer.io API token (Customer.io -> Settings -> API keys). It is stored only in the system keychain. Read-only: nothing is ever written to Customer.io.",
))

"""Lemon Squeezy (API key) - read-only: the recent orders and the recent
subscriptions of the store land in the vault as clean, searchable documents.

The credential is a **Lemon Squeezy API key** (Store -> Settings -> API).
It lives only in the OS keychain (``connector_tokens``): it is never written
to the database, never logged, never put in a URL and never pasted into a
document.

Lemon Squeezy speaks JSON:API: the key travels in ``Authorization: Bearer
<key>`` and the answer is asked for with ``Accept: application/vnd.api+json``,
so the connector sends the Accept header itself and the kit puts the key in
the Authorization header, in no other place.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 most recent orders and the 25 most recent subscriptions.
Each order becomes one document with its number, its status, who bought it,
what was bought, how much it was and when; each subscription becomes one
document with its status, the product, when it renews and when it ends.
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.lemonsqueezy.com/v1"
DASHBOARD = "https://app.lemonsqueezy.com"
LIMIT = 25                       # how many recent orders/subscriptions are read
ACCEPT = "application/vnd.api+json"
NO_ARGUMENTS = {"type": "object", "properties": {}, "required": []}

# The two failures a user can fix by themselves. The key is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("lemonsqueezy: the API key was rejected (401). Paste a valid Lemon "
          "Squeezy API key (Store -> Settings -> API) and make sure it is "
          "not revoked."),
    403: ("lemonsqueezy: the key was accepted but may not read this (403). "
          "Check that the key belongs to this store, that it has not been "
          "revoked and that the account can read the orders."),
}


def _headers() -> dict[str, str]:
    """The header Lemon Squeezy asks the answer in.

    The key is not here: the kit puts it in ``Authorization`` from the
    keychain, and only there.
    """
    return {"Accept": ACCEPT}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Lemon Squeezy resource and map its failures to the kit's errors.

    Lemon Squeezy answers with a JSON body and a status code; the kit speaks
    in error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", f"{API}{path}", params=params, headers=_headers())
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "lemonsqueezy: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"lemonsqueezy: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"lemonsqueezy: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "lemonsqueezy: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """Lemon Squeezy sends ISO timestamps (``2024-05-02T10:30:00.000000Z``)."""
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


def _day(value: Any) -> str:
    ts = _ts(value)
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d") if ts else ""


def _money(amount: Any, currency: Any) -> str:
    """Lemon Squeezy sends amounts in the smallest unit of the currency."""
    try:
        value = Decimal(str(int(amount or 0))) / 100
    except (ValueError, ArithmeticError, TypeError):
        return ""
    cur = _text(currency).upper()
    return f"{value:.2f} {cur}".strip()


def _attributes(resource: Any) -> dict:
    """The attributes of a JSON:API resource, wherever they are.

    Lemon Squeezy answers with JSON:API: the fields of a resource are under
    ``attributes``. A flat answer (no ``attributes``) is read as it is, so a
    change of shape upstream does not break the sync.
    """
    if not isinstance(resource, dict):
        return {}
    attrs = resource.get("attributes")
    if isinstance(attrs, dict):
        return attrs
    data = resource.get("data")
    if isinstance(data, dict) and isinstance(data.get("attributes"), dict):
        return data["attributes"]
    return resource


def _resources(answer: Any) -> list[dict]:
    """The resources of a JSON:API answer, as a list."""
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get("data")
        if not isinstance(rows, list):
            rows = answer.get("orders") or answer.get("subscriptions")
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", "lemonsqueezy: the answer is not a list", 502)
    return [r for r in rows if isinstance(r, dict)]


def _more_pages(answer: Any) -> bool:
    """Whether there are more pages than the one that was read."""
    if not isinstance(answer, dict):
        return False
    meta = answer.get("meta")
    page = meta.get("page") if isinstance(meta, dict) else None
    if not isinstance(page, dict):
        return False
    total = page.get("total_pages")
    return isinstance(total, int) and total > 1


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the store answers."""
    answer = _get(c, "/users/me")
    data = answer.get("data") if isinstance(answer, dict) else None
    if not isinstance(data, dict):
        raise base.TokenError("bad_response", "lemonsqueezy: the answer is not a user", 502)
    attrs = _attributes(data)
    label = _text(attrs.get("name")) or _text(attrs.get("store_name")) or _text(attrs.get("email"))
    return label or "Lemon Squeezy"


def _customer(attrs: dict) -> str:
    """Who the order belongs to, as one readable line."""
    name = _text(attrs.get("customer_name"))
    email = _text(attrs.get("customer_email"))
    return " · ".join(p for p in (name, email) if p)


def _product(attrs: dict) -> str:
    """What was bought: the product and the variant."""
    return " · ".join(p for p in (_text(attrs.get("product_name")),
                                  _text(attrs.get("variant_name"))) if p)


def _order(order: dict) -> base.Item:
    """One order, as a vault document."""
    oid = _text(order.get("id"))
    attrs = _attributes(order)
    number = _text(attrs.get("order_number")) or oid
    status = _text(attrs.get("status"))
    customer = _customer(attrs)
    currency = _text(attrs.get("currency")).upper()
    total = _money(attrs.get("total"), currency)
    identifier = _text(attrs.get("identifier"))
    lines = [f"Lemon Squeezy order {number}"]
    for label, value in (("id", oid), ("status", status), ("customer", customer),
                         ("product", _product(attrs)), ("total", total),
                         ("identifier", identifier),
                         ("created", _day(attrs.get("created_at"))),
                         ("updated", _day(attrs.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    title = f"Order {number} · {total}" if total else f"Order {number}"
    buyer = _text(attrs.get("customer_name"))
    if buyer:
        title = f"{title} · {buyer}"
    return base.Item(kind="order", key=oid, title=title.strip(" ·"),
                     content="\n".join(lines),
                     url=f"{DASHBOARD}/orders/{oid}",
                     updated=_ts(attrs.get("updated_at")) or _ts(attrs.get("created_at")),
                     tags=tuple(t for t in ("lemonsqueezy", "order", status, currency) if t)[:10])


def _subscription(subscription: dict) -> base.Item:
    """One subscription, as a vault document."""
    sid = _text(subscription.get("id"))
    attrs = _attributes(subscription)
    status = _text(attrs.get("status"))
    product = _product(attrs)
    lines = [f"Lemon Squeezy subscription {sid}"]
    for label, value in (("id", sid), ("status", status), ("product", product),
                         ("renews at", _day(attrs.get("renews_at"))),
                         ("ends at", _day(attrs.get("ends_at"))),
                         ("trial ends", _day(attrs.get("trial_end"))),
                         ("created", _day(attrs.get("created_at"))),
                         ("updated", _day(attrs.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    title = f"Subscription {status}" if status else f"Subscription {sid}"
    if product:
        title = f"{title} · {product}"
    return base.Item(kind="subscription", key=sid, title=title.strip(" ·"),
                     content="\n".join(lines),
                     url=f"{DASHBOARD}/subscriptions/{sid}",
                     updated=_ts(attrs.get("updated_at")) or _ts(attrs.get("created_at")),
                     tags=tuple(t for t in ("lemonsqueezy", "subscription", status) if t)[:10])


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the recent orders and subscriptions, as vault documents."""
    orders = _get(c, "/orders", {"page[size]": LIMIT})
    for order in _resources(orders):
        if _text(order.get("id")):
            yield _order(order)
    if _more_pages(orders):
        # More orders were there than we read: say so, so nothing is pruned
        # as if the set were complete.
        yield base.PARTIAL
    subscriptions = _get(c, "/subscriptions", {"page[size]": LIMIT})
    for subscription in _resources(subscriptions):
        if _text(subscription.get("id")):
            yield _subscription(subscription)
    if _more_pages(subscriptions):
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="lemonsqueezy", name="Lemon Squeezy", auth="token",
        allowed_hosts=("api.lemonsqueezy.com",),
        description="Your Lemon Squeezy orders and subscriptions",
        description_es="Tus pedidos y suscripciones de Lemon Squeezy",
        category="work", brand="#F5C518",
        docs_url="https://docs.lemonsqueezy.com/api",
        actions={
            "sync": registry.ActionSpec("sync", "read",
                                        "Import orders and subscriptions into the vault",
                                        base.sync_action("lemonsqueezy"),
                                        input_schema=NO_ARGUMENTS),
        }),
    # The key travels in one header (``Authorization: Bearer``) and nowhere
    # else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu clave de API de Lemon Squeezy (Tienda -> Ajustes -> API). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Lemon Squeezy.",
    token_help_en="Paste your Lemon Squeezy API key (Store -> Settings -> API). It is stored only in the system keychain. Read-only: nothing is ever written to Lemon Squeezy.",
))

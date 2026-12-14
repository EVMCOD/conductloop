"""Gumroad (Access Token) - read-only: the products of the shop and its most
recent sales land in the vault as clean, searchable documents.

The credential is a **Gumroad Access Token** (Gumroad -> Settings -> Access
tokens). It lives only in the OS keychain (``connector_tokens``): it is never
written to the database, never logged, never put in a URL and never pasted
into a document.

Gumroad speaks plain JSON with the token in ``Authorization: Bearer
<token>``, so the kit puts the token in that header and nowhere else.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the products of the shop and the most recent sales. Each product
becomes one document with its name, what it is, how much it costs, whether it
is archived and when it was changed; each sale becomes one document with its
number, what was bought, who bought it, how much was paid and whether the
sale was refunded or disputed.
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.gumroad.com/v2"
DASHBOARD = "https://app.gumroad.com"
NO_ARGUMENTS = {"type": "object", "properties": {}, "required": []}

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("gumroad: the access token was rejected (401). Paste a valid Gumroad "
          "access token (Settings -> Access tokens) and make sure it is not "
          "revoked."),
    403: ("gumroad: the token was accepted but may not read this (403). "
          "Check that the token belongs to this account, that it has not been "
          "revoked and that the account can read the products."),
}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Gumroad resource and map its failures to the kit's errors.

    Gumroad answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", f"{API}{path}", params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "gumroad: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"gumroad: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"gumroad: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "gumroad: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """Gumroad sends ISO timestamps (``2024-05-02T10:30:00.000Z``)."""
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
    """Gumroad sends amounts in the smallest unit of the currency (cents)."""
    try:
        value = Decimal(str(int(amount or 0))) / 100
    except (ValueError, ArithmeticError, TypeError):
        return ""
    cur = _text(currency).upper()
    return f"{value:.2f} {cur}".strip()


def _list_of(answer: Any, key: str) -> list[dict]:
    """The products (or the sales) of an answer, as a list of objects.

    Gumroad answers with ``{"products": [...]}``; a flat answer is read as it
    is, so a change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get(key)
        if not isinstance(rows, list):
            rows = answer.get("data")
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"gumroad: the answer has no {key}", 502)
    return [r for r in rows if isinstance(r, dict)]


def _more_pages(answer: Any) -> bool:
    """Whether there are more pages than the one that was read."""
    if not isinstance(answer, dict):
        return False
    return bool(_text(answer.get("next_page")))


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the account answers."""
    answer = _get(c, "/user")
    user = answer.get("user") if isinstance(answer, dict) else None
    if not isinstance(user, dict):
        raise base.TokenError("bad_response", "gumroad: the answer is not a user", 502)
    label = _text(user.get("name")) or _text(user.get("email"))
    return label or "Gumroad"


def _product(product: dict) -> base.Item:
    """One product, as a vault document."""
    pid = _text(product.get("id"))
    name = _text(product.get("name"))
    currency = _text(product.get("currency")).upper()
    price = _money(product.get("price"), currency)
    kind = _text(product.get("product_type"))
    archived = "yes" if product.get("archived") else ""
    description = _text(product.get("description"))
    lines = [f"Gumroad product {pid}"]
    for label, value in (("id", pid), ("name", name), ("type", kind),
                         ("price", price), ("archived", archived),
                         ("description", description),
                         ("created", _day(product.get("created_at"))),
                         ("updated", _day(product.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    title = " · ".join(p for p in (name, price) if p) or pid
    tags = tuple(t for t in ("gumroad", "product", kind, currency) if t)[:10]
    return base.Item(kind="product", key=pid, title=title.strip(" ·"),
                     content="\n".join(lines),
                     url=f"{DASHBOARD}/products/{pid}",
                     updated=_ts(product.get("updated_at")) or _ts(product.get("created_at")),
                     tags=tags)


def _sale(sale: dict) -> base.Item:
    """One sale, as a vault document."""
    sid = _text(sale.get("id"))
    number = _text(sale.get("sale_number")) or sid
    product = _text(sale.get("product_name"))
    email = _text(sale.get("email"))
    currency = _text(sale.get("currency")).upper()
    amount = _money(sale.get("amount"), currency)
    refunded = "yes" if sale.get("refunded") else ""
    disputed = "yes" if sale.get("disputed") else ""
    lines = [f"Gumroad sale {number}"]
    for label, value in (("id", sid), ("product", product), ("buyer", email),
                         ("amount", amount), ("refunded", refunded),
                         ("disputed", disputed),
                         ("sold", _day(sale.get("sale_timestamp"))),
                         ("created", _day(sale.get("created_at"))),
                         ("updated", _day(sale.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    title = " · ".join(p for p in (f"Sale {number}", amount, email) if p)
    tags = tuple(t for t in ("gumroad", "sale", currency,
                             "refunded" if refunded else "",
                             "disputed" if disputed else "") if t)[:10]
    return base.Item(kind="sale", key=sid, title=title.strip(" ·"),
                     content="\n".join(lines),
                     url=f"{DASHBOARD}/sales/{sid}",
                     updated=_ts(sale.get("updated_at")) or _ts(sale.get("sale_timestamp")),
                     tags=tags)


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the products and the recent sales, as vault documents."""
    products = _get(c, "/products")
    for product in _list_of(products, "products"):
        if _text(product.get("id")):
            yield _product(product)
    if _more_pages(products):
        # More products were there than we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL
    sales = _get(c, "/sales")
    for sale in _list_of(sales, "sales"):
        if _text(sale.get("id")):
            yield _sale(sale)
    if _more_pages(sales):
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="gumroad", name="Gumroad", auth="token",
        allowed_hosts=("api.gumroad.com",),
        description="Your Gumroad products and recent sales",
        description_es="Tus productos y ventas recientes de Gumroad",
        category="work", brand="#FF90E8",
        docs_url="https://gumroad.com/api",
        actions={
            "sync": registry.ActionSpec("sync", "read",
                                        "Import products and sales into the vault",
                                        base.sync_action("gumroad"),
                                        input_schema=NO_ARGUMENTS),
        }),
    # The token travels in one header (``Authorization: Bearer``) and nowhere
    # else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de acceso de Gumroad (Ajustes -> Tokens de acceso). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Gumroad.",
    token_help_en="Paste your Gumroad access token (Settings -> Access tokens). It is stored only in the system keychain. Read-only: nothing is ever written to Gumroad.",
))

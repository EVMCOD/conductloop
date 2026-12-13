"""Shopify (store domain + Admin API access token) — read-only: the recent
orders and the recent products of the store land in the vault as clean,
searchable documents.

The credential is a **Shopify Admin API access token** plus the store it
belongs to: the token of a custom app with the ``read_orders`` and
``read_products`` scopes, and the domain of the shop
(``<name>.myshopify.com``). The two travel in a single paste —
``<tienda>|<token>`` — and the whole thing lives only in the OS keychain
(``connector_tokens``): it is never written to the database, never logged,
never put in a URL and never pasted into a document.

The store is the one host that is not known in advance, so it travels with
the credential: the kit only talks to it over https and only when it
resolves to a public address, the same rule the RSS connector applies to the
feeds the user configures.

Shopify does not want the token in ``Authorization``: it wants it in its own
header, ``X-Shopify-Access-Token``. So the connector reads its own
credential, keeps the token in the parts of the credential and sends that
header itself. The kit puts nothing in a URL, and the token travels in
exactly one header.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 most recent orders and the 25 most recent products.
"""
from __future__ import annotations

import html
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API_VERSION = "2025-01"          # the version of the Shopify Admin API we speak
LIMIT = 25                       # how many recent orders/products are read
CREDENTIAL_FORMAT = "store|token"

# A Shopify store is always <name>.myshopify.com: the Admin API answers
# there and nowhere else, so no other host is ever asked for a credential.
STORE_RE = re.compile(r"^[a-z0-9][a-z0-9-]*\.myshopify\.com$")

# The two failures a user can fix by themselves. The credential is never
# part of the message: a message can end up in a log, in the audit trail or
# on screen.
AUTH_HELP = {
    401: ("shopify: the Admin API access token was rejected (401). Paste a "
          "valid token (your store → Settings → Apps and sales channels → "
          "Develop apps → your app → Admin API access token) and make sure "
          "it is not revoked."),
    403: ("shopify: the token was accepted but may not read this (403). Give "
          "the app the read_orders and read_products scopes, install it on "
          "the store and check that it has not expired."),
}


def _store(raw: str) -> str:
    """The store host, from ``acme.myshopify.com`` or the full URL.

    The value is never echoed back in an error: the message says what is
    wrong, not what was pasted.
    """
    host = (raw or "").strip().lower()
    if "://" in host:
        host = host.split("://", 1)[1]
    host = host.split("/", 1)[0].strip()
    if not STORE_RE.fullmatch(host):
        raise ValueError("shopify: the store must be a Shopify store domain "
                         "(for example acme.myshopify.com)")
    return host


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: ``<store>|<admin_api_token>``.

    What the kit gets is the store it may talk to and the token; the
    credential itself stays in the keychain and only the header the
    connector builds travels.
    """
    store, sep, token = (paste or "").strip().partition("|")
    if not sep:
        raise ValueError("shopify: the credential must be «" + CREDENTIAL_FORMAT + "»")
    host = _store(store)
    token = token.strip()
    if not token:
        raise ValueError("shopify: the credential must be «" + CREDENTIAL_FORMAT + "»")
    if len(token) > 4096 or any(ch.isspace() for ch in token):
        raise ValueError("shopify: paste the Admin API access token without spaces")
    return dict(store=host, token=token, hosts=(host,))


def _headers(c: base.TokenClient) -> dict[str, str]:
    """The one header the token travels in.

    The token is read from the parts of the credential (the connector put it
    there), never from a URL and never from a second header.
    """
    token = str(c.parts.get("token") or "").strip()
    if not token:
        raise base.TokenError("not_connected", "shopify: the token is missing", 409)
    headers = dict(Accept="application/json")
    headers["X-Shopify-Access-Token"] = token
    return headers


def _api(c: base.TokenClient) -> str:
    """The base URL of the store: the Admin API of the shop the user gave."""
    store = str(c.parts.get("store") or "").strip()
    if not store:
        raise base.TokenError("bad_config", "shopify: the credential has no store", 400)
    return "https://" + store + "/admin/api/" + API_VERSION


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Shopify resource and map its failures to the kit's errors.

    Shopify answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", _api(c) + path, params=params, headers=_headers(c))
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "shopify: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", "shopify: HTTP " + str(r.status_code), 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", "shopify: HTTP " + str(r.status_code), 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "shopify: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Shopify sends ISO timestamps (``2025-01-10T10:12:00Z``)."""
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


def _day(value: Any) -> str:
    ts = _ts(value)
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d") if ts else ""


def _plain(value: Any, limit: int = 600) -> str:
    """The description of a product: Shopify sends it as HTML.

    The markup is dropped and the entities are resolved, so the document
    holds readable text and not noise that the brain would search.
    """
    s = _text(value)
    if not s:
        return ""
    s = re.sub(r"<\s*br\s*/?\s*>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<\s*/\s*p\s*>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()[:limit]


def _money(order: dict, key: str) -> str:
    """An amount with the currency of the order (``129.90 EUR``)."""
    amount = _text(order.get(key))
    currency = _text(order.get("currency"))
    return " ".join(p for p in (amount, currency) if p)


def _customer(order: dict) -> tuple[str, str]:
    """The name and the email of the buyer."""
    customer = order.get("customer")
    customer = customer if isinstance(customer, dict) else {}
    name = " ".join(p for p in (_text(customer.get("first_name")),
                                _text(customer.get("last_name"))) if p)
    email = _text(customer.get("email")) or _text(order.get("email"))
    return name, email


def _line_items(order: dict) -> str:
    """The items of an order, in one line: ``2 × Blue Mug (MUG-1)``."""
    lines = order.get("line_items")
    if not isinstance(lines, list):
        return ""
    out: list[str] = []
    for line in lines:
        if not isinstance(line, dict):
            continue
        title = _text(line.get("title"))
        if not title:
            continue
        quantity = _text(line.get("quantity"))
        prefix = quantity + " × " if quantity and quantity != "1" else ""
        sku = _text(line.get("sku"))
        out.append(prefix + title + (" (" + sku + ")" if sku else ""))
    return ", ".join(out[:10])


def _variant(product: dict) -> tuple[str, str]:
    """The price and the SKU of the first variant of a product."""
    variants = product.get("variants")
    if not isinstance(variants, list) or not variants:
        return "", ""
    first = variants[0]
    if not isinstance(first, dict):
        return "", ""
    return _text(first.get("price")), _text(first.get("sku"))


def _product_tags(product: dict) -> list[str]:
    """The tags of a product: a list, or a comma-separated string."""
    raw = product.get("tags")
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, list):
        return []
    return [_text(t) for t in raw if _text(t)]


def _records(answer: Any, key: str, what: str) -> list[dict]:
    """The records of an answer, whatever shape it comes in.

    Shopify wraps the collection in an ``orders`` / ``products`` key; a plain
    list is read too, so a change of shape upstream does not break the sync.
    """
    if isinstance(answer, dict):
        if answer.get("errors"):
            raise base.TokenError("bad_response", "shopify: the " + what + " answer failed", 502)
        answer = answer.get(key)
    if not isinstance(answer, list):
        raise base.TokenError("bad_response", "shopify: the " + what + " answer is not a list", 502)
    return [x for x in answer if isinstance(x, dict)]


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the store answers."""
    answer = _get(c, "/shop.json")
    shop = answer.get("shop") if isinstance(answer, dict) else None
    if not isinstance(shop, dict):
        raise base.TokenError("bad_response", "shopify: the answer is not a shop", 502)
    name = _text(shop.get("name"))
    store = _text(c.parts.get("store"))
    if name and store:
        return name + " (" + store + ")"
    return name or store or "Shopify"


def _order_item(order: dict, store: str) -> base.Item:
    """One order, as a vault document."""
    oid = _text(order.get("id"))
    number = _text(order.get("name"))
    if not number and order.get("order_number") is not None:
        number = "#" + _text(order.get("order_number"))
    customer, email = _customer(order)
    payment = _text(order.get("financial_status"))
    fulfillment = _text(order.get("fulfillment_status"))
    total = _money(order, "total_price")
    lines = ["Shopify order " + (number or oid)]
    for label, text in (
        ("customer", customer),
        ("email", email),
        ("payment", payment),
        ("fulfillment", fulfillment),
        ("total", total),
        ("created", _day(order.get("created_at"))),
        ("updated", _day(order.get("updated_at"))),
        ("items", _line_items(order)),
    ):
        if text:
            lines.append(label + ": " + text)
    title = " · ".join(p for p in (number, customer, total) if p) or ("Order " + oid)
    tags = (["shopify", "order"] + ([_slug(payment)] if payment else [])
            + ([_slug(fulfillment)] if fulfillment else []))
    return base.Item(kind="order", key=oid, title=title,
                     content="\n".join(lines),
                     url="https://" + store + "/admin/orders/" + oid,
                     updated=_ts(order.get("updated_at")) or _ts(order.get("created_at")),
                     tags=tuple(t for t in tags if t))


def _product_item(product: dict, store: str) -> base.Item:
    """One product, as a vault document."""
    pid = _text(product.get("id"))
    title = _text(product.get("title"))
    vendor = _text(product.get("vendor"))
    kind = _text(product.get("product_type"))
    status = _text(product.get("status"))
    price, sku = _variant(product)
    names = _product_tags(product)
    lines = ["Shopify product " + pid]
    for label, text in (
        ("title", title),
        ("vendor", vendor),
        ("type", kind),
        ("status", status),
        ("sku", sku),
        ("price", price),
        ("updated", _day(product.get("updated_at"))),
        ("tags", ", ".join(names[:10])),
        ("description", _plain(product.get("body_html"))),
    ):
        if text:
            lines.append(label + ": " + text)
    doc_title = " · ".join(p for p in (title, vendor, price) if p) or ("Product " + pid)
    doc_tags = (["shopify", "product"] + ([_slug(status)] if status else [])
                + [_slug(t) for t in names[:5]])
    return base.Item(kind="product", key=pid, title=doc_title,
                     content="\n".join(lines),
                     url="https://" + store + "/admin/products/" + pid,
                     updated=_ts(product.get("updated_at")) or _ts(product.get("created_at")),
                     tags=tuple(t for t in doc_tags if t))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the recent orders and the recent products, as vault documents."""
    store = _text(c.parts.get("store"))
    orders = _get(c, "/orders.json", {"status": "any", "limit": LIMIT})
    for order in _records(orders, "orders", "orders")[:LIMIT]:
        yield _order_item(order, store)
    products = _get(c, "/products.json", {"limit": LIMIT})
    for product in _records(products, "products", "products")[:LIMIT]:
        yield _product_item(product, store)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="shopify", name="Shopify", auth="token", allowed_hosts=("*.myshopify.com",),
        description="Recent orders and products of your store",
        description_es="Pedidos y productos recientes de tu tienda",
        category="work", brand="#95BF47",
        docs_url="https://shopify.dev/docs/api/admin-rest",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import orders and products into the vault",
                                        base.sync_action("shopify"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The credential is more than one secret (the store + the Admin API
    # token): the connector reads the paste and the kit sends only the
    # header Shopify asks for. The store itself is not in ``allowed_hosts`` —
    # it travels with the credential, and the kit checks that it resolves to
    # a public address.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu credencial de Shopify con este formato: «tienda|token» (por ejemplo «acme.myshopify.com|shpat_xxxx»). El token de Admin API se crea en tu tienda → Ajustes → Apps y canales de venta → Develop apps → tu app → Admin API access token, con los scopes read_orders y read_products. Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Shopify.",
    token_help_en="Paste your Shopify credential like this: «store|token» (for example «acme.myshopify.com|shpat_xxxx»). Create the Admin API access token in your store → Settings → Apps and sales channels → Develop apps → your app → Admin API access token, with the read_orders and read_products scopes. It is stored only in the system keychain. Read-only: nothing is ever written to Shopify.",
))

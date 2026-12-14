"""Paddle (API key) - read-only: the subscriptions, the transactions and the
products of the account land in the vault as clean, searchable documents.

The credential is a **Paddle API key** (Paddle -> Developer tools -> API
keys). It lives only in the OS keychain (``connector_tokens``): it is never
written to the database, never logged, never put in a URL and never pasted
into a document.

The key travels in one header, ``Authorization: Bearer <key>``, and nowhere
else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the most recent subscriptions and transactions (who subscribed, to
what, how much, when the next billing is) and the products and prices of
the catalogue.
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.paddle.com"
DASHBOARD = "https://my.paddle.com"
SUBSCRIPTIONS_LIMIT = 25           # how many recent subscriptions are read
TRANSACTIONS_LIMIT = 25            # how many recent transactions are read
PRODUCTS_LIMIT = 25                # how many products are read
PRICES_LIMIT = 25                  # how many prices are read

# The action takes no arguments.
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The key is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("paddle: the API key was rejected (401). Paste a valid Paddle "
            "API key (Paddle -> Developer tools -> API keys) and make sure "
            "it is not revoked.")
AUTH_403 = ("paddle: the key was accepted but may not read this (403). "
            "Check that the key belongs to this account, that it has not "
            "been revoked and that it can read the subscriptions.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Paddle resource and map its failures to the kit's errors.

    Paddle answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "paddle: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "paddle: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"paddle: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"paddle: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "paddle: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """Paddle sends ISO timestamps (``2024-01-05T09:00:00Z``)."""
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
    """A timestamp, as a plain day in UTC."""
    ts = _ts(value)
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d") if ts else ""


def _money(amount: Any, currency: Any) -> str:
    """Paddle sends amounts in the smallest unit of the currency."""
    try:
        value = Decimal(str(int(amount or 0))) / 100
    except (ValueError, ArithmeticError, TypeError):
        return ""
    cur = _text(currency).upper()
    return f"{value:.2f} {cur}".strip()


def _rows(answer: Any, what: str) -> list[dict]:
    """The rows of a Paddle list, whatever shape the answer comes in.

    Paddle answers with the rows under ``data``; a plain list is read too,
    so a change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get("data")
        if rows is None:
            rows = answer.get(what)
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"paddle: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _more_pages(answer: Any) -> bool:
    """Whether there are more pages than the one that was read.

    Paddle answers with ``pagination``: a ``next`` link means there is
    another page behind, so nothing is pruned as if the set were complete.
    """
    if not isinstance(answer, dict):
        return False
    page = answer.get("pagination")
    if not isinstance(page, dict):
        return False
    return bool(page.get("next"))


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the catalogue answers."""
    products = _rows(_get(c, "/products"), "products")
    if not products:
        return "Paddle"
    if len(products) == 1:
        name = _text(products[0].get("name"))
        return f"Paddle ({name})" if name else "Paddle (1 product)"
    return f"Paddle ({len(products)} products)"


def _customer(row: dict) -> str:
    """Who the subscription belongs to, as one readable line."""
    customer = row.get("customer")
    customer = customer if isinstance(customer, dict) else {}
    name = _text(customer.get("name"))
    email = _text(customer.get("email"))
    return " · ".join(p for p in (name, email) if p)


def _cycle(value: Any) -> str:
    """A billing cycle, as one readable line (``monthly``, ``yearly``...)."""
    cycle = value if isinstance(value, dict) else {}
    interval = _text(cycle.get("interval"))
    count = cycle.get("interval_count")
    if not interval:
        return ""
    if isinstance(count, (int, float)) and not isinstance(count, bool) and int(count) > 1:
        return f"{interval} x{int(count)}"
    return interval


def _subscription_item(row: dict) -> base.Item | None:
    """One subscription, as a vault document."""
    sid = _text(row.get("id"))
    if not sid:
        return None
    status = _text(row.get("status"))
    customer = _customer(row)
    lines = [f"Paddle subscription {sid}"]
    for label, value in (("id", sid), ("status", status), ("customer", customer),
                         ("product id", _text(row.get("product_id"))),
                         ("price id", _text(row.get("price_id"))),
                         ("billing cycle", _cycle(row.get("billing_cycle"))),
                         ("next billed at", _day(row.get("next_billed_at"))),
                         ("trial ends at", _day(row.get("trial_end_at"))),
                         ("created at", _day(row.get("created_at"))),
                         ("updated at", _day(row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    title = f"Subscription {status}" if status else f"Subscription {sid}"
    if customer:
        title = f"{title} · {customer}"
    return base.Item(kind="subscription", key=sid, title=title.strip(" ·"),
                     content="\n".join(lines),
                     url=f"{DASHBOARD}/subscription/{sid}",
                     updated=_ts(row.get("updated_at")) or _ts(row.get("created_at")),
                     tags=tuple(t for t in ("paddle", "subscription", status) if t)[:10])


def _transaction_item(row: dict) -> base.Item | None:
    """One transaction, as a vault document."""
    tid = _text(row.get("id"))
    if not tid:
        return None
    status = _text(row.get("status"))
    currency = _text(row.get("currency_code")).upper()
    total = _money(row.get("amount"), currency)
    lines = [f"Paddle transaction {tid}"]
    for label, value in (("id", tid), ("status", status), ("amount", total),
                         ("tax", _money(row.get("tax_amount"), currency)),
                         ("payout", _money(row.get("payout_amount"), currency)),
                         ("invoice id", _text(row.get("invoice_id"))),
                         ("subscription id", _text(row.get("subscription_id"))),
                         ("product id", _text(row.get("product_id"))),
                         ("created at", _day(row.get("created_at")))):
        if value:
            lines.append(f"{label}: {value}")
    title = f"Transaction {tid}" if not total else f"Transaction {total}"
    if status:
        title = f"{title} · {status}"
    return base.Item(kind="transaction", key=tid, title=title.strip(" ·"),
                     content="\n".join(lines),
                     updated=_ts(row.get("created_at")),
                     tags=tuple(t for t in ("paddle", "transaction", status, currency) if t)[:10])


def _product_item(row: dict) -> base.Item | None:
    """One product, as a vault document."""
    pid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not pid and not name:
        return None
    lines = [f"Paddle product: {name or pid}"]
    for label, value in (("id", pid), ("name", name),
                         ("type", _text(row.get("type"))),
                         ("description", _text(row.get("description"))),
                         ("created at", _day(row.get("created_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="product", key=pid or name, title=name or pid,
                     content="\n".join(lines),
                     updated=_ts(row.get("created_at")),
                     tags=("paddle", "product"))


def _price_item(row: dict) -> base.Item | None:
    """One price, as a vault document."""
    pid = _text(row.get("id"))
    if not pid:
        return None
    currency = _text(row.get("currency_code")).upper()
    price = _money(row.get("unit_price"), currency)
    lines = [f"Paddle price: {pid}"]
    for label, value in (("id", pid), ("product id", _text(row.get("product_id"))),
                         ("type", _text(row.get("type"))),
                         ("description", _text(row.get("description"))),
                         ("price", price),
                         ("billing cycle", _cycle(row.get("billing_cycle"))),
                         ("trial period", "yes" if row.get("trial_period") else ""),
                         ("created at", _day(row.get("created_at")))):
        if value:
            lines.append(f"{label}: {value}")
    title = f"Price {price}" if price else f"Price {pid}"
    return base.Item(kind="price", key=pid, title=title,
                     content="\n".join(lines),
                     updated=_ts(row.get("created_at")),
                     tags=tuple(t for t in ("paddle", "price", currency) if t)[:10])


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the subscriptions, transactions, products and prices."""
    subscriptions = _get(c, "/subscriptions", dict(per_page=SUBSCRIPTIONS_LIMIT))
    rows = _rows(subscriptions, "subscriptions")
    for row in rows[:SUBSCRIPTIONS_LIMIT]:
        item = _subscription_item(row)
        if item is not None:
            yield item
    if _more_pages(subscriptions) or len(rows) >= SUBSCRIPTIONS_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    transactions = _get(c, "/transactions", dict(per_page=TRANSACTIONS_LIMIT))
    rows = _rows(transactions, "transactions")
    for row in rows[:TRANSACTIONS_LIMIT]:
        item = _transaction_item(row)
        if item is not None:
            yield item
    if _more_pages(transactions) or len(rows) >= TRANSACTIONS_LIMIT:
        yield base.PARTIAL

    products = _get(c, "/products")
    rows = _rows(products, "products")
    for row in rows[:PRODUCTS_LIMIT]:
        item = _product_item(row)
        if item is not None:
            yield item
    if _more_pages(products) or len(rows) >= PRODUCTS_LIMIT:
        yield base.PARTIAL

    prices = _get(c, "/prices")
    rows = _rows(prices, "prices")
    for row in rows[:PRICES_LIMIT]:
        item = _price_item(row)
        if item is not None:
            yield item
    if _more_pages(prices) or len(rows) >= PRICES_LIMIT:
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the subscriptions, transactions and products into the vault",
                             base.sync_action("paddle"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="paddle", name="Paddle", auth="token", allowed_hosts=("api.paddle.com",),
        description="Your Paddle subscriptions, transactions and products",
        description_es="Tus suscripciones, transacciones y productos de Paddle",
        category="work", brand="#0A2540",
        docs_url="https://developer.paddle.com/api-reference/overview",
        actions=ACTIONS),
    # The key travels in one header (``Authorization: Bearer <key>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu clave de API de Paddle (Paddle -> Herramientas para desarrolladores -> Claves de API). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Paddle.",
    token_help_en="Paste your Paddle API key (Paddle -> Developer tools -> API keys). It is stored only in the system keychain. Read-only: nothing is ever written to Paddle.",
))

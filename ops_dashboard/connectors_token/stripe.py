"""Stripe (API key) — read-only: the balance, the recent subscriptions and
the recent invoices of the account land in the vault as clean, searchable
documents.

The credential is a Stripe API key: a secret key (``sk_…``) or, better, a
**restricted key** (``rk_…``) that can only read what this connector reads
(the balance, the subscriptions, the invoices). It lives only in the OS
keychain (``connector_tokens``): it is never written to the database, never
logged, never put in a URL and never pasted into a document.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 most recent subscriptions and the 25 most recent invoices.
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.stripe.com/v1"
LIMIT = 25                       # how many recent subscriptions/invoices are read

# The two failures a user can fix by themselves. The key is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: "stripe: the API key was rejected (401). Paste a valid Stripe key (sk_… or rk_…).",
    403: ("stripe: the key is not allowed to read this resource (403). Use a "
          "restricted key with read access to the balance, the subscriptions "
          "and the invoices."),
}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Stripe resource and map its failures to the kit's errors.

    Stripe answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", f"{API}{path}", params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "stripe: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"stripe: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"stripe: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "stripe: the answer is not JSON", 502) from None


def _ts(value: Any) -> int:
    """Stripe sends unix seconds; a few fields arrive as ISO strings."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    try:
        return int(datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def _day(value: Any) -> str:
    ts = _ts(value)
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d") if ts else ""


def _money(cents: Any, currency: Any) -> str:
    """Stripe sends amounts in the smallest unit of the currency (cents)."""
    try:
        amount = Decimal(str(int(cents or 0))) / 100
    except (ValueError, ArithmeticError, TypeError):
        return ""
    cur = str(currency or "").strip().upper()
    return f"{amount:.2f} {cur}".strip()


def _customer(obj: dict) -> str:
    """Who the subscription or the invoice belongs to, as one readable line."""
    name = str(obj.get("customer_name") or "").strip()
    email = str(obj.get("customer_email") or "").strip()
    cid = str(obj.get("customer") or "").strip()
    cust = obj.get("customer")
    if isinstance(cust, dict):
        name = name or str(cust.get("name") or "").strip()
        email = email or str(cust.get("email") or "").strip()
        cid = cid or str(cust.get("id") or "").strip()
    label = " · ".join(p for p in (name, email) if p)
    return label or cid


def _items(s: dict) -> list[dict]:
    items = s.get("items")
    data = items.get("data") if isinstance(items, dict) else items
    return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []


def _price_of(s: dict) -> dict:
    """The price behind a subscription, wherever the API version puts it."""
    if isinstance(s.get("price"), dict):
        return s["price"]
    if isinstance(s.get("plan"), dict):
        return s["plan"]
    first = _items(s)
    if first and isinstance(first[0].get("price"), dict):
        return first[0]["price"]
    return {}


def _price_label(s: dict) -> str:
    price = _price_of(s)
    if not price:
        return ""
    recurring: dict[str, Any] = {}
    raw = price.get("recurring")
    if isinstance(raw, dict):
        recurring = raw
    name = str(price.get("nickname") or "").strip()
    amount = _money(price.get("unit_amount") or price.get("amount"), price.get("currency") or s.get("currency"))
    interval = str(recurring.get("interval") or price.get("interval") or "").strip()
    return " · ".join(p for p in (name, amount, interval) if p)


def _period(s: dict) -> tuple[Any, Any]:
    """The current period of a subscription (on it, or on its first item)."""
    start, end = s.get("current_period_start"), s.get("current_period_end")
    first = _items(s)
    if first:
        start = start or first[0].get("current_period_start")
        end = end or first[0].get("current_period_end")
    return start, end


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the balance is readable."""
    _get(c, "/balance")
    # The account name is a nicety, not the test: a restricted key often
    # cannot read the account. A failure here must not fail the connection.
    label = ""
    try:
        account = _get(c, "/account")
    except base.TokenError:
        account = None
    if isinstance(account, dict):
        profile = account.get("business_profile")
        profile = profile if isinstance(profile, dict) else {}
        settings = account.get("settings")
        settings = settings if isinstance(settings, dict) else {}
        dashboard = settings.get("dashboard")
        dashboard = dashboard if isinstance(dashboard, dict) else {}
        label = str(profile.get("name") or dashboard.get("display_name")
                    or account.get("email") or account.get("id") or "").strip()
    return label or "Stripe"


def _subscription(s: dict) -> base.Item:
    sid = str(s.get("id") or "")
    status = str(s.get("status") or "").strip()
    customer = _customer(s)
    currency = str(s.get("currency") or "").strip().upper()
    start, end = _period(s)
    lines = [f"Stripe subscription {sid}"]
    for label, value in (
        ("status", status),
        ("customer", customer),
        ("price", _price_label(s)),
        ("period", f"{_day(start)} → {_day(end)}" if start or end else ""),
        ("cancel at period end", "yes" if s.get("cancel_at_period_end") else ""),
        ("created", _day(s.get("created"))),
    ):
        if value:
            lines.append(f"{label}: {value}")
    title = f"Subscription {status} · {customer}" if customer else f"Subscription {status}"
    return base.Item(kind="subscription", key=sid, title=title.strip(" ·"),
                     content="\n".join(lines),
                     url=f"https://dashboard.stripe.com/subscriptions/{sid}",
                     updated=_ts(s.get("created")) or _ts(start),
                     tags=tuple(t for t in ("stripe", status, currency) if t)[:10])


def _invoice_lines(inv: dict) -> list[dict]:
    lines = inv.get("lines")
    data = lines.get("data") if isinstance(lines, dict) else lines
    return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []


def _invoice(inv: dict) -> base.Item:
    iid = str(inv.get("id") or "")
    number = str(inv.get("number") or iid).strip()
    status = str(inv.get("status") or "").strip()
    customer = _customer(inv)
    currency = str(inv.get("currency") or "").strip().upper()
    due = _money(inv.get("amount_due"), currency)
    paid = _money(inv.get("amount_paid"), currency)
    total = _money(inv.get("total"), currency)
    lines = [f"Stripe invoice {number} ({iid})"]
    for label, value in (
        ("status", status),
        ("customer", customer),
        ("amount due", due),
        ("amount paid", paid),
        ("total", total),
        ("due date", _day(inv.get("due_date"))),
        ("created", _day(inv.get("created"))),
    ):
        if value:
            lines.append(f"{label}: {value}")
    detail = _invoice_lines(inv)
    if detail:
        lines.append("lines:")
        for ln in detail:
            desc = str(ln.get("description") or "").strip()
            period = ln.get("period") if isinstance(ln.get("period"), dict) else {}
            when = f"{_day(period.get('start'))} → {_day(period.get('end'))}" if period else ""
            amount = _money(ln.get("amount"), currency)
            label = " · ".join(p for p in (desc, amount, when) if p)
            if label:
                lines.append(f"  - {label}")
    url = str(inv.get("hosted_invoice_url") or inv.get("invoice_pdf") or "")
    title = f"Invoice {number} · {due}" + (f" · {customer}" if customer else "")
    return base.Item(kind="invoice", key=iid, title=title.strip(" ·"),
                     content="\n".join(lines), url=url,
                     updated=_ts(inv.get("created")) or _ts(inv.get("due_date")),
                     tags=tuple(t for t in ("stripe", status, currency) if t)[:10])


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the recent subscriptions and invoices, as vault documents."""
    subs = _get(c, "/subscriptions", {"limit": LIMIT})
    if not isinstance(subs, dict):
        raise base.TokenError("bad_response", "stripe: the subscriptions answer is not a list", 502)
    for s in subs.get("data") or []:
        if isinstance(s, dict) and s.get("id"):
            yield _subscription(s)
    invoices = _get(c, "/invoices", {"limit": LIMIT})
    if not isinstance(invoices, dict):
        raise base.TokenError("bad_response", "stripe: the invoices answer is not a list", 502)
    for inv in invoices.get("data") or []:
        if isinstance(inv, dict) and inv.get("id"):
            yield _invoice(inv)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="stripe", name="Stripe", auth="token", allowed_hosts=("api.stripe.com",),
        description="Subscriptions, invoices and balances",
        description_es="Suscripciones, facturas y saldos",
        category="work", brand="#635BFF",
        docs_url="https://dashboard.stripe.com/apikeys",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import subscriptions and invoices into the vault",
                                        base.sync_action("stripe"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu clave de API de Stripe (Panel → Developers → API keys); mejor una clave restringida de solo lectura. Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Stripe.",
    token_help_en="Paste your Stripe API key (Dashboard → Developers → API keys); a read-only restricted key is better. It is stored only in the system keychain. Read-only: nothing is ever written to Stripe.",
))

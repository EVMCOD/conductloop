"""Stripe connector (API key): the key lives only in the keychain, the
connection is tested against the balance, the recent subscriptions and
invoices become clean untrusted vault documents, and nothing is ever written
to Stripe. The key never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, stripe  # noqa: E402

TOKEN = "sk_test_stripe_not_real"
WRONG = "sk_test_stripe_wrong_key"


@pytest.fixture
def st(tmp_path):
    rec = Recorded.load("stripe/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(stripe.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        return {r[0]: (r[1], r[2], json.loads(r[3])) for r in conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'stripe'")}


def test_the_key_is_kept_in_the_keychain_only(st):
    from ops_dashboard import db
    base.connect("stripe", token=TOKEN)
    assert store.get_account("stripe")["status"] == "connected"
    assert store.get_account("stripe")["account_label"] == "Acme Example"
    assert st["kc"].items and any(TOKEN in v for v in st["kc"].items.values())
    assert db.list_connections() == []                      # no plaintext copy in the database
    # The key goes in the Authorization header and nowhere else.
    assert st["rec"].calls[0]["url"].endswith("/v1/balance")
    assert st["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in st["rec"].calls)


def test_a_wrong_key_is_refused_with_a_clear_message(st):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("stripe", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "stripe" in str(e.value)
    assert WRONG not in str(e.value)                         # the key is not echoed back
    assert st["kc"].items == {}                              # a refused key is not stored
    assert store.get_account("stripe")["status"] != "connected"
    assert store.get_account("stripe")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_the_balance_is_the_connection_test(st):
    base.connect("stripe", token=TOKEN)
    assert [c["url"].split("?")[0] for c in st["rec"].calls][:2] == [
        "https://api.stripe.com/v1/balance", "https://api.stripe.com/v1/account"]


def test_sync_ingests_subscriptions_and_invoices(st):
    from ops_dashboard import db
    base.connect("stripe", token=TOKEN)
    assert base.run_sync("stripe") == {"fetched": 2, "inserted_or_updated": 2, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {"stripe/subscription/sub_1", "stripe/invoice/in_1"}

    title, content, meta = docs["stripe/subscription/sub_1"]
    assert title == "Subscription active · Ana Example · ana@example.test"
    assert "status: active" in content and "customer: Ana Example · ana@example.test" in content
    assert "price: Pro · 49.00 EUR · month" in content
    assert "period: 2023-11-14 → 2023-12-14" in content and "created: 2023-11-14" in content
    assert meta["untrusted"] is True and "stripe" in meta["tags"] and "active" in meta["tags"]
    assert meta["url"] == "https://dashboard.stripe.com/subscriptions/sub_1"

    title, content, meta = docs["stripe/invoice/in_1"]
    assert title == "Invoice ACME-0001 · 49.00 EUR · Ana Example · ana@example.test"
    assert "status: paid" in content and "amount due: 49.00 EUR" in content
    assert "amount paid: 49.00 EUR" in content and "due date: 2023-11-17" in content
    assert "Pro (monthly) · 49.00 EUR · 2023-11-14 → 2023-12-14" in content
    assert meta["untrusted"] is True and "paid" in meta["tags"]
    assert meta["url"] == "https://invoice.stripe.com/i/acme_0001"

    # Only the two lists were asked for, and nothing was written upstream.
    assert any(c["url"].endswith("/v1/subscriptions?limit=25") for c in st["rec"].calls)
    assert any(c["url"].endswith("/v1/invoices?limit=25") for c in st["rec"].calls)
    assert st["rec"].writes() == []
    assert base.run_sync("stripe")["unchanged"] == 2


def test_the_key_never_leaks(st):
    from ops_dashboard import db
    base.connect("stripe", token=TOKEN)
    base.run_sync("stripe")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("stripe"), ensure_ascii=False)
    assert all(TOKEN not in c["url"] and TOKEN not in str(c["body"]) for c in st["rec"].calls)


def test_stripe_is_read_only(st):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("stripe")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("stripe")["has_writes"] is False
    base.connect("stripe", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("stripe", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("stripe")["permission"] == "read"


def test_the_connector_is_in_the_catalog(st):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("stripe")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#635BFF"
    assert spec.allowed_hosts == ("api.stripe.com",)
    assert "stripe" in [c.id for c in base.all_connectors()]


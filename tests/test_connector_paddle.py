"""Paddle connector (API key): the key lives only in the keychain and travels
in the ``Authorization: Bearer`` header, the connection is tested against
``/products``, the subscriptions, transactions, products and prices become
clean untrusted vault documents, and nothing is ever written to Paddle. The
key never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, paddle  # noqa: E402

TOKEN = "paddleDummyTokenForTests01"
WRONG = "paddleWrongTokenForTests01"
NO_SCOPE = "paddleNoScopeTokenForTests01"


@pytest.fixture
def pd(tmp_path):
    rec = Recorded.load("paddle/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(paddle.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'paddle'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_key_is_kept_in_the_keychain_only(pd):
    from ops_dashboard import db
    base.connect("paddle", token=TOKEN)
    assert store.get_account("paddle")["status"] == "connected"
    assert store.get_account("paddle")["account_label"] == "Paddle (2 products)"
    assert pd["kc"].items and any(TOKEN in v for v in pd["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The key goes in one header and nowhere else.
    assert pd["rec"].calls[0]["url"] == "https://api.paddle.com/products"
    assert pd["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in pd["rec"].calls)


def test_the_products_endpoint_is_the_connection_test(pd):
    base.connect("paddle", token=TOKEN)
    assert [c["url"] for c in pd["rec"].calls] == [
        "https://api.paddle.com/products"]


def test_a_wrong_key_is_refused_with_a_clear_message(pd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("paddle", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "paddle" in str(e.value)
    assert WRONG not in str(e.value)                      # the key is not echoed back
    assert pd["kc"].items == {}                          # a refused key is not stored
    assert store.get_account("paddle")["status"] != "connected"
    assert store.get_account("paddle")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_key_without_permission_is_refused_with_a_clear_message(pd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("paddle", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "paddle" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert pd["kc"].items == {}
    assert store.get_account("paddle")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_key_is_refused(pd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("paddle", token="")
    assert e.value.code == "bad_token"
    assert pd["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_subscriptions_transactions_products_and_prices(pd):
    from ops_dashboard import db
    base.connect("paddle", token=TOKEN)
    assert base.run_sync("paddle") == {"fetched": 8, "inserted_or_updated": 8, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "paddle/subscription/sub_01hqz3k6ijkl",
        "paddle/subscription/sub_01hqz3k8qrst",
        "paddle/transaction/txn_01hqz3kbyz12",
        "paddle/transaction/txn_01hqz3kc3d4",
        "paddle/product/pri_01hqz3k4abcd",
        "paddle/product/pri_01hqz3k5efgh",
        "paddle/price/pri_01hqz3k5efgh_monthly",
        "paddle/price/pri_01hqz3k4abcd_yearly",
    }

    title, content, meta = docs["paddle/subscription/sub_01hqz3k6ijkl"]
    assert title == "Subscription active · Ana Ruiz · ana@acme.example.com"
    assert "Paddle subscription sub_01hqz3k6ijkl" in content
    assert "status: active" in content
    assert "customer: Ana Ruiz · ana@acme.example.com" in content
    assert "billing cycle: month" in content
    assert "next billed at: 2024-03-05" in content
    assert "created at: 2024-01-05" in content
    assert meta["untrusted"] is True
    assert "paddle" in meta["tags"] and "subscription" in meta["tags"] and "active" in meta["tags"]
    assert meta["url"] == "https://my.paddle.com/subscription/sub_01hqz3k6ijkl"

    _title, content, meta = docs["paddle/subscription/sub_01hqz3k8qrst"]
    assert "status: canceled" in content
    assert "customer: Luis Vega · luis@acme.example.com" in content
    assert meta["untrusted"] is True

    title, content, meta = docs["paddle/transaction/txn_01hqz3kbyz12"]
    assert title == "Transaction 12.00 USD · settled"
    assert "Paddle transaction txn_01hqz3kbyz12" in content
    assert "amount: 12.00 USD" in content
    assert "tax: 2.40 USD" in content
    assert "payout: 9.60 USD" in content
    assert "subscription id: sub_01hqz3k6ijkl" in content
    assert meta["untrusted"] is True

    _title, content, _meta = docs["paddle/transaction/txn_01hqz3kc3d4"]
    assert "amount: 99.00 EUR" in content

    title, content, meta = docs["paddle/product/pri_01hqz3k4abcd"]
    assert title == "Pro plan"
    assert "Paddle product: Pro plan" in content
    assert "description: Everything of the Pro plan" in content
    assert "created at: 2024-01-05" in content
    assert meta["untrusted"] is True

    title, content, meta = docs["paddle/price/pri_01hqz3k5efgh_monthly"]
    assert title == "Price 12.00 USD"
    assert "Paddle price: pri_01hqz3k5efgh_monthly" in content
    assert "price: 12.00 USD" in content
    assert "billing cycle: month" in content
    assert meta["untrusted"] is True

    # Only the four resources were asked for, and nothing was written upstream.
    assert [c["url"] for c in pd["rec"].calls] == [
        "https://api.paddle.com/products",
        "https://api.paddle.com/subscriptions?per_page=25",
        "https://api.paddle.com/transactions?per_page=25",
        "https://api.paddle.com/products",
        "https://api.paddle.com/prices",
    ]
    assert pd["rec"].writes() == []
    assert base.run_sync("paddle")["unchanged"] == 8


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        kind = path.strip("/").split("/")[0]
        return {"data": [{"id": f"{kind}_{i:03d}", "name": "Item", "status": "active",
                          "customer": {"name": "Ana", "email": "ana@acme.example.com"},
                          "created_at": "2024-01-01T00:00:00Z"} for i in range(30)],
                "pagination": {"next": "https://api.paddle.com/next"}}

    monkeypatch.setattr(paddle, "_get", fake_get)
    items = list(paddle.sync(None, {}))
    assert len([i for i in items if i.kind == "subscription"]) == paddle.SUBSCRIPTIONS_LIMIT
    assert len([i for i in items if i.kind == "transaction"]) == paddle.TRANSACTIONS_LIMIT
    assert len([i for i in items if i.kind == "product"]) == paddle.PRODUCTS_LIMIT
    assert len([i for i in items if i.kind == "price"]) == paddle.PRICES_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(pd):
    from ops_dashboard import db
    base.connect("paddle", token=TOKEN)
    base.run_sync("paddle")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("paddle"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in pd["rec"].calls)
    assert all("token=" not in c["url"] for c in pd["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in pd["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in pd["rec"].calls)


def test_paddle_is_read_only(pd):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("paddle")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("paddle")["has_writes"] is False
    base.connect("paddle", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("paddle", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("paddle")["permission"] == "read"


def test_the_connector_is_in_the_catalog(pd):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("paddle")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#0A2540"
    assert "paddle" in [c.id for c in base.all_connectors()]

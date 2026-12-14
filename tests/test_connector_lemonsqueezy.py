"""Lemon Squeezy connector (API key): the key lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/v1/users/me``, the recent orders and subscriptions become clean
untrusted vault documents, and nothing is ever written to Lemon Squeezy. The
key never leaks. Recorded responses, no network.
"""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, lemonsqueezy  # noqa: E402

# Fake keys: alphanumeric words, long enough to be a key and short enough
# that no secret scanner mistakes them for one.
API_KEY = "lemonSqueezyApiKeyNotReal01"
WRONG = "lemonSqueezyWrongApiKeyNotReal02"
NO_SCOPE = "lemonSqueezyNoScopeApiKeyNotReal03"

ME = "https://api.lemonsqueezy.com/v1/users/me"
ORDERS = "https://api.lemonsqueezy.com/v1/orders?page[size]=25"
SUBSCRIPTIONS = "https://api.lemonsqueezy.com/v1/subscriptions?page[size]=25"
ACCEPT = "application/vnd.api+json"


@pytest.fixture
def ls(tmp_path):
    rec = Recorded.load("lemonsqueezy/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(lemonsqueezy.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'lemonsqueezy'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_key_is_kept_in_the_keychain_only(ls):
    from ops_dashboard import db
    base.connect("lemonsqueezy", token=API_KEY)
    assert store.get_account("lemonsqueezy")["status"] == "connected"
    assert store.get_account("lemonsqueezy")["account_label"] == "Ana Example"
    assert ls["kc"].items and any(API_KEY in v for v in ls["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The key goes in the Authorization header and nowhere else.
    assert ls["rec"].calls[0]["url"] == ME
    assert ls["rec"].calls[0]["auth"] == f"Bearer {API_KEY}"
    assert ls["rec"].calls[0]["headers"]["accept"] == ACCEPT
    assert all(API_KEY not in c["url"] for c in ls["rec"].calls)


def test_the_users_me_endpoint_is_the_connection_test(ls):
    base.connect("lemonsqueezy", token=API_KEY)
    assert [c["url"] for c in ls["rec"].calls] == [ME]
    assert ls["rec"].calls[0]["method"] == "GET"


def test_a_wrong_key_is_refused_with_a_clear_message(ls):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("lemonsqueezy", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "lemonsqueezy" in str(e.value)
    assert WRONG not in str(e.value)                      # the key is not echoed back
    assert ls["kc"].items == {}                           # a refused key is not stored
    assert store.get_account("lemonsqueezy")["status"] != "connected"
    assert store.get_account("lemonsqueezy")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_key_without_permission_is_refused_with_a_clear_message(ls):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("lemonsqueezy", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "lemonsqueezy" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert ls["kc"].items == {}
    assert store.get_account("lemonsqueezy")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_credential_is_refused(ls):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("lemonsqueezy", token="")
    assert e.value.code == "bad_token"
    assert ls["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_recent_orders_and_subscriptions(ls):
    from ops_dashboard import db
    base.connect("lemonsqueezy", token=API_KEY)
    assert base.run_sync("lemonsqueezy") == {"fetched": 6, "inserted_or_updated": 6, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "lemonsqueezy/order/5101",
        "lemonsqueezy/order/5102",
        "lemonsqueezy/order/5103",
        "lemonsqueezy/subscription/7201",
        "lemonsqueezy/subscription/7202",
        "lemonsqueezy/subscription/7203",
    }

    title, content, meta = docs["lemonsqueezy/order/5101"]
    assert title == "Order 1001 · 19.99 USD · Ana Example"
    assert "Lemon Squeezy order 1001" in content
    assert "id: 5101" in content
    assert "status: paid" in content
    assert "customer: Ana Example · ana@example.test" in content
    assert "product: Pro plan · Monthly" in content
    assert "total: 19.99 USD" in content
    assert "created: 2024-05-01" in content and "updated: 2024-05-02" in content
    assert meta["untrusted"] is True
    assert "lemonsqueezy" in meta["tags"] and "order" in meta["tags"]
    assert "paid" in meta["tags"] and "USD" in meta["tags"]
    assert meta["url"] == "https://app.lemonsqueezy.com/orders/5101"

    title, content, meta = docs["lemonsqueezy/order/5102"]
    assert title == "Order 1002 · 49.00 EUR · Luis Ejemplo"
    assert "status: refunded" in content
    assert "total: 49.00 EUR" in content
    assert meta["untrusted"] is True and "refunded" in meta["tags"]

    title, content, meta = docs["lemonsqueezy/order/5103"]
    assert title == "Order 1003 · 0.00 USD"
    assert "status: pending" in content
    assert "customer:" not in content                      # nobody to name
    assert "total: 0.00 USD" in content
    assert meta["untrusted"] is True and "pending" in meta["tags"]

    title, content, meta = docs["lemonsqueezy/subscription/7201"]
    assert title == "Subscription active · Pro plan · Monthly"
    assert "Lemon Squeezy subscription 7201" in content
    assert "id: 7201" in content
    assert "status: active" in content
    assert "product: Pro plan · Monthly" in content
    assert "renews at: 2024-06-01" in content
    assert "ends at:" not in content                        # it does not end
    assert meta["untrusted"] is True
    assert "lemonsqueezy" in meta["tags"] and "subscription" in meta["tags"]
    assert "active" in meta["tags"]
    assert meta["url"] == "https://app.lemonsqueezy.com/subscriptions/7201"

    title, content, meta = docs["lemonsqueezy/subscription/7202"]
    assert title == "Subscription cancelled · Course · One-time"
    assert "status: cancelled" in content
    assert "ends at: 2024-04-28" in content
    assert meta["untrusted"] is True and "cancelled" in meta["tags"]

    title, content, meta = docs["lemonsqueezy/subscription/7203"]
    assert title == "Subscription on_trial · Addon · Yearly"
    assert "status: on_trial" in content
    assert "trial ends: 2024-05-02" in content
    assert meta["untrusted"] is True and "on_trial" in meta["tags"]

    # Only the orders and the subscriptions were asked for, and nothing was
    # written upstream.
    calls = [(urlsplit(c["url"]), dict(parse_qsl(urlsplit(c["url"]).query)))
             for c in ls["rec"].calls]
    orders = [q for (u, q) in calls if u.path == "/v1/orders"]
    subscriptions = [q for (u, q) in calls if u.path == "/v1/subscriptions"]
    assert orders and orders[0]["page[size]"] == "25"
    assert subscriptions and subscriptions[0]["page[size]"] == "25"
    assert ls["rec"].writes() == []
    assert base.run_sync("lemonsqueezy")["unchanged"] == 6


def test_the_key_never_leaks(ls):
    from ops_dashboard import db
    base.connect("lemonsqueezy", token=API_KEY)
    base.run_sync("lemonsqueezy")
    docs = _docs(db)
    assert API_KEY not in json.dumps(docs, ensure_ascii=False)
    assert API_KEY not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert API_KEY not in json.dumps(base.load_state("lemonsqueezy"), ensure_ascii=False)
    assert API_KEY not in str(store.get_account("lemonsqueezy"))
    for call in ls["rec"].calls:
        assert API_KEY not in call["url"]
        assert API_KEY not in str(call["body"])
        assert call["auth"] == f"Bearer {API_KEY}"          # only the header travels


def test_lemonsqueezy_is_read_only(ls):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("lemonsqueezy")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]      # no write action at all
    assert base.view("lemonsqueezy")["has_writes"] is False
    base.connect("lemonsqueezy", token=API_KEY)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("lemonsqueezy", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("lemonsqueezy")["permission"] == "read"


def test_the_connector_is_in_the_catalog(ls):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("lemonsqueezy")
    assert spec is not None
    assert spec.description and spec.description_es            # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#F5C518"
    assert spec.allowed_hosts == ("api.lemonsqueezy.com",)
    assert "lemonsqueezy" in [c.id for c in base.all_connectors()]

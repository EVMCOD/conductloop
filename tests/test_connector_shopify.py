"""Shopify connector (store + Admin API access token): the credential lives
only in the keychain and travels in Shopify's own ``X-Shopify-Access-Token``
header, the connection is tested against ``/admin/api/2025-01/shop.json``, the
recent orders and the recent products become clean untrusted vault documents,
and nothing is ever written to Shopify. The token never leaks. Recorded
responses, no network."""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, shopify  # noqa: E402

STORE = "acme-store.myshopify.com"
TOKEN = "shpat_TESTshopifynotreal0123456789"
WRONG = "shpat_WRONGshopifytest0123456789"
NO_SCOPE = "shpat_NOSCOPEshopifytest0123456789"
CREDENTIAL = STORE + "|" + TOKEN


@pytest.fixture
def sh(tmp_path):
    rec = Recorded.load("shopify/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(shopify.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'shopify'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def _split(url):
    return urlsplit(url)


def test_the_credential_is_kept_in_the_keychain_only(sh):
    from ops_dashboard import db
    base.connect("shopify", token=CREDENTIAL)
    assert store.get_account("shopify")["status"] == "connected"
    assert store.get_account("shopify")["account_label"] == "Acme Store (acme-store.myshopify.com)"
    assert sh["kc"].items and any(TOKEN in v for v in sh["kc"].items.values())
    assert db.list_connections() == []                 # no plaintext copy in the database
    # The token goes in Shopify's own header and nowhere else.
    assert sh["rec"].calls[0]["url"] == "https://acme-store.myshopify.com/admin/api/2025-01/shop.json"
    assert sh["rec"].calls[0]["auth"] is None          # never in Authorization
    assert sh["rec"].calls[0]["headers"]["x-shopify-access-token"] == TOKEN
    assert sh["rec"].calls[0]["headers"]["accept"] == "application/json"
    assert all(TOKEN not in c["url"] for c in sh["rec"].calls)


def test_a_wrong_token_is_refused_with_a_clear_message(sh):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("shopify", token=STORE + "|" + WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "shopify" in str(e.value)
    assert WRONG not in str(e.value)                   # the token is not echoed back
    assert sh["kc"].items == {}                        # a refused token is not stored
    assert store.get_account("shopify")["status"] != "connected"
    assert store.get_account("shopify")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(sh):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("shopify", token=STORE + "|" + NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "shopify" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert sh["kc"].items == {}
    assert store.get_account("shopify")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_credential_the_connector_cannot_read_is_refused(sh):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("shopify", token=TOKEN)           # no store in the paste
    assert e.value.code == "bad_token"
    assert TOKEN not in str(e.value)
    with pytest.raises(actions.ActionError) as e:
        base.connect("shopify", token="acme.example.test|" + TOKEN)
    assert e.value.code == "bad_token"                # not a Shopify store domain
    assert TOKEN not in str(e.value)
    assert sh["kc"].items == {}
    assert _docs(db) == {}


def test_the_shop_endpoint_is_the_connection_test(sh):
    base.connect("shopify", token=CREDENTIAL)
    assert [c["url"] for c in sh["rec"].calls] == [
        "https://acme-store.myshopify.com/admin/api/2025-01/shop.json"]


def test_sync_ingests_orders_and_products(sh):
    from ops_dashboard import db
    base.connect("shopify", token=CREDENTIAL)
    assert base.run_sync("shopify") == {"fetched": 4, "inserted_or_updated": 4, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {"shopify/order/820982911", "shopify/order/820982912",
                         "shopify/product/7001", "shopify/product/7002"}

    title, content, meta = docs["shopify/order/820982911"]
    assert title == "#1001 · Ana Example · 53.90 EUR"
    assert "Shopify order #1001" in content
    assert "customer: Ana Example" in content
    assert "email: ana@example.test" in content
    assert "payment: paid" in content
    assert "fulfillment: fulfilled" in content
    assert "total: 53.90 EUR" in content
    assert "created: 2025-01-10" in content
    assert "updated: 2025-01-10" in content
    assert "items: 2 × Blue Mug (MUG-1), Sticker pack (STK-1)" in content
    assert meta["untrusted"] is True
    assert "shopify" in meta["tags"] and "order" in meta["tags"] and "paid" in meta["tags"]
    assert meta["url"] == "https://acme-store.myshopify.com/admin/orders/820982911"

    title, content, meta = docs["shopify/order/820982912"]
    assert title == "#1002 · Luis Caso · 24.95 EUR"
    assert "payment: pending" in content
    assert "fulfillment:" not in content                # not fulfilled yet: nothing to show
    assert "items: Blue Mug (MUG-1)" in content
    assert meta["untrusted"] is True and "order" in meta["tags"]

    title, content, meta = docs["shopify/product/7001"]
    assert title == "Blue Mug · Acme · 24.95"
    assert "Shopify product 7001" in content
    assert "title: Blue Mug" in content
    assert "vendor: Acme" in content
    assert "type: Drinkware" in content
    assert "status: active" in content
    assert "sku: MUG-1" in content
    assert "price: 24.95" in content
    assert "updated: 2025-01-09" in content
    assert "tags: mugs, gift" in content
    # The description arrives as HTML; the document holds readable text.
    assert "description: A sturdy ceramic mug." in content
    assert "<b>" not in content and "<p>" not in content
    assert meta["untrusted"] is True and "product" in meta["tags"]
    assert meta["url"] == "https://acme-store.myshopify.com/admin/products/7001"

    title, content, meta = docs["shopify/product/7002"]
    assert title == "Sticker pack · Acme · 4.00"
    assert "status: draft" in content
    assert "tags: stickers, gift" in content             # tags as a comma-separated string
    assert "description:" not in content                  # no description: nothing to show
    assert meta["untrusted"] is True

    # Only the two lists were asked for, and nothing was written upstream.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in sh["rec"].calls]
    orders = [q for (u, q) in calls if u.path == "/admin/api/2025-01/orders.json"]
    assert orders and orders[0]["status"] == "any" and orders[0]["limit"] == "25"
    products = [q for (u, q) in calls if u.path == "/admin/api/2025-01/products.json"]
    assert products and products[0]["limit"] == "25"
    assert sh["rec"].writes() == []
    assert base.run_sync("shopify")["unchanged"] == 4


def test_the_token_never_leaks(sh):
    from ops_dashboard import db
    base.connect("shopify", token=CREDENTIAL)
    base.run_sync("shopify")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("shopify"), ensure_ascii=False)
    for call in sh["rec"].calls:
        assert TOKEN not in call["url"]
        assert TOKEN not in str(call["body"])
        assert call["auth"] is None                     # never in Authorization
        assert call["headers"]["x-shopify-access-token"] == TOKEN


def test_shopify_is_read_only(sh):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("shopify")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("shopify")["has_writes"] is False
    base.connect("shopify", token=CREDENTIAL)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("shopify", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("shopify")["permission"] == "read"


def test_the_connector_is_in_the_catalog(sh):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("shopify")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#95BF47"
    assert spec.allowed_hosts == ("*.myshopify.com",)
    assert "shopify" in [c.id for c in base.all_connectors()]

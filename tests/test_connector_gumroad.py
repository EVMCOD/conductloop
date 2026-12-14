"""Gumroad connector (Access Token): the token lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/v2/user``, the products and the recent sales become clean untrusted
vault documents, and nothing is ever written to Gumroad. The token never
leaks. Recorded responses, no network.
"""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, gumroad  # noqa: E402

# Fake tokens: alphanumeric words, long enough to be a token and short enough
# that no secret scanner mistakes them for one.
TOKEN = "gumroadAccessTokenNotReal01"
WRONG = "gumroadWrongTokenNotReal02"
NO_SCOPE = "gumroadNoScopeTokenNotReal03"

USER = "https://api.gumroad.com/v2/user"
PRODUCTS = "https://api.gumroad.com/v2/products"
SALES = "https://api.gumroad.com/v2/sales"


@pytest.fixture
def gr(tmp_path):
    rec = Recorded.load("gumroad/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(gumroad.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'gumroad'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(gr):
    from ops_dashboard import db
    base.connect("gumroad", token=TOKEN)
    assert store.get_account("gumroad")["status"] == "connected"
    assert store.get_account("gumroad")["account_label"] == "Ana Example"
    assert gr["kc"].items and any(TOKEN in v for v in gr["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The token goes in the Authorization header and nowhere else.
    assert gr["rec"].calls[0]["url"] == USER
    assert gr["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in gr["rec"].calls)


def test_the_user_endpoint_is_the_connection_test(gr):
    base.connect("gumroad", token=TOKEN)
    assert [c["url"] for c in gr["rec"].calls] == [USER]
    assert gr["rec"].calls[0]["method"] == "GET"


def test_a_wrong_token_is_refused_with_a_clear_message(gr):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("gumroad", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "gumroad" in str(e.value)
    assert WRONG not in str(e.value)                      # the token is not echoed back
    assert gr["kc"].items == {}                           # a refused token is not stored
    assert store.get_account("gumroad")["status"] != "connected"
    assert store.get_account("gumroad")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(gr):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("gumroad", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "gumroad" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert gr["kc"].items == {}
    assert store.get_account("gumroad")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_credential_is_refused(gr):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("gumroad", token="")
    assert e.value.code == "bad_token"
    assert gr["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_products_and_the_recent_sales(gr):
    from ops_dashboard import db
    base.connect("gumroad", token=TOKEN)
    assert base.run_sync("gumroad") == {"fetched": 6, "inserted_or_updated": 6, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "gumroad/product/prod_course",
        "gumroad/product/prod_membership",
        "gumroad/product/prod_old_pack",
        "gumroad/sale/sale_9001",
        "gumroad/sale/sale_9002",
        "gumroad/sale/sale_9003",
    }

    title, content, meta = docs["gumroad/product/prod_course"]
    assert title == "Course · 49.00 EUR"
    assert "Gumroad product prod_course" in content
    assert "id: prod_course" in content
    assert "name: Course" in content
    assert "type: product" in content
    assert "price: 49.00 EUR" in content
    assert "description: A complete course of photography" in content
    assert "created: 2024-04-01" in content and "updated: 2024-04-20" in content
    assert meta["untrusted"] is True
    assert "gumroad" in meta["tags"] and "product" in meta["tags"]
    assert "EUR" in meta["tags"]
    assert meta["url"] == "https://app.gumroad.com/products/prod_course"

    title, content, meta = docs["gumroad/product/prod_membership"]
    assert title == "Membership · 15.00 USD"
    assert "type: membership" in content
    assert "price: 15.00 USD" in content
    assert "archived:" not in content                      # it is not archived
    assert meta["untrusted"] is True and "membership" in meta["tags"]

    title, content, meta = docs["gumroad/product/prod_old_pack"]
    assert title == "Old pack · 0.00 USD"
    assert "archived: yes" in content
    assert "description:" not in content                   # it has no description
    assert meta["untrusted"] is True

    title, content, meta = docs["gumroad/sale/sale_9001"]
    assert title == "Sale 9001 · 49.00 EUR · luis@example.test"
    assert "Gumroad sale 9001" in content
    assert "id: sale_9001" in content
    assert "product: Course" in content
    assert "buyer: luis@example.test" in content
    assert "amount: 49.00 EUR" in content
    assert "refunded:" not in content and "disputed:" not in content
    assert "sold: 2024-05-01" in content
    assert meta["untrusted"] is True
    assert "gumroad" in meta["tags"] and "sale" in meta["tags"]
    assert meta["url"] == "https://app.gumroad.com/sales/sale_9001"

    title, content, meta = docs["gumroad/sale/sale_9002"]
    assert title == "Sale 9002 · 15.00 USD · maria@example.test"
    assert "refunded: yes" in content
    assert "updated: 2024-04-26" in content
    assert meta["untrusted"] is True and "refunded" in meta["tags"]

    title, content, meta = docs["gumroad/sale/sale_9003"]
    assert title == "Sale 9003 · 49.00 EUR"
    assert "disputed: yes" in content
    assert "buyer:" not in content                          # nobody to name
    assert meta["untrusted"] is True and "disputed" in meta["tags"]

    # Only the products and the sales were asked for, and nothing was
    # written upstream.
    calls = [(urlsplit(c["url"]), dict(parse_qsl(urlsplit(c["url"]).query)))
             for c in gr["rec"].calls]
    assert [u.path for (u, _q) in calls] == ["/v2/user", "/v2/products", "/v2/sales"]
    assert all(not q for (_u, q) in calls)
    assert gr["rec"].writes() == []
    assert base.run_sync("gumroad")["unchanged"] == 6


def test_the_token_never_leaks(gr):
    from ops_dashboard import db
    base.connect("gumroad", token=TOKEN)
    base.run_sync("gumroad")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("gumroad"), ensure_ascii=False)
    assert TOKEN not in str(store.get_account("gumroad"))
    for call in gr["rec"].calls:
        assert TOKEN not in call["url"]
        assert TOKEN not in str(call["body"])
        assert call["auth"] == f"Bearer {TOKEN}"          # only the header travels


def test_gumroad_is_read_only(gr):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("gumroad")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]      # no write action at all
    assert base.view("gumroad")["has_writes"] is False
    base.connect("gumroad", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("gumroad", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("gumroad")["permission"] == "read"


def test_the_connector_is_in_the_catalog(gr):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("gumroad")
    assert spec is not None
    assert spec.description and spec.description_es            # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#FF90E8"
    assert spec.allowed_hosts == ("api.gumroad.com",)
    assert "gumroad" in [c.id for c in base.all_connectors()]


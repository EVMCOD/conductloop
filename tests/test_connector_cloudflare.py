"""Cloudflare connector (API token): the token lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/user/tokens/verify``, the zones become clean untrusted vault
documents, and nothing is ever written to Cloudflare. The token never leaks.
Recorded responses, no network."""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, cloudflare  # noqa: E402

TOKEN = "cf_TEST_token_not_real"
WRONG = "cf_WRONG_token_test"
NO_SCOPE = "cf_NOSCOPE_token_test"


@pytest.fixture
def cf(tmp_path):
    rec = Recorded.load("cloudflare/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(cloudflare.CONNECTOR)
        yield env


def _split(url):
    return urlsplit(url)


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'cloudflare'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(cf):
    from ops_dashboard import db
    base.connect("cloudflare", token=TOKEN)
    assert store.get_account("cloudflare")["status"] == "connected"
    assert store.get_account("cloudflare")["account_label"] == "Cloudflare token tok_9f8e7d6c5b4a (active)"
    assert cf["kc"].items and any(TOKEN in v for v in cf["kc"].items.values())
    assert db.list_connections() == []                      # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert cf["rec"].calls[0]["url"] == "https://api.cloudflare.com/client/v4/user/tokens/verify"
    assert cf["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in cf["rec"].calls)


def test_the_verify_endpoint_is_the_connection_test(cf):
    base.connect("cloudflare", token=TOKEN)
    assert [c["url"] for c in cf["rec"].calls] == [
        "https://api.cloudflare.com/client/v4/user/tokens/verify"]


def test_a_wrong_token_is_refused_with_a_clear_message(cf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("cloudflare", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "cloudflare" in str(e.value)
    assert WRONG not in str(e.value)                        # the token is not echoed back
    assert cf["kc"].items == {}                             # a refused token is not stored
    assert store.get_account("cloudflare")["status"] != "connected"
    assert store.get_account("cloudflare")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(cf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("cloudflare", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "cloudflare" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert cf["kc"].items == {}
    assert store.get_account("cloudflare")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(cf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("cloudflare", token="")
    assert e.value.code == "bad_token"
    assert cf["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_zones(cf):
    from ops_dashboard import db
    base.connect("cloudflare", token=TOKEN)
    assert base.run_sync("cloudflare") == {"fetched": 2, "inserted_or_updated": 2, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "cloudflare/zone/zone_8a7b6c5d4e3f",
        "cloudflare/zone/zone_1b2c3d4e5f60",
    }

    title, content, meta = docs["cloudflare/zone/zone_8a7b6c5d4e3f"]
    assert title == "acme.example.com"
    assert "Cloudflare zone acme.example.com" in content
    assert "zone: acme.example.com" in content
    assert "status: active" in content
    assert "plan: Free Website" in content
    assert "name servers: ns1.cloudflare.com, ns2.cloudflare.com" in content
    assert "modified: 2024-05-02 09:15 UTC" in content
    assert meta["untrusted"] is True
    assert "cloudflare" in meta["tags"] and "zone" in meta["tags"]
    assert "active" in meta["tags"]
    assert "free-website" in meta["tags"]

    title, content, meta = docs["cloudflare/zone/zone_1b2c3d4e5f60"]
    assert title == "docs-site.test"
    assert "status: pending" in content
    assert "plan: Pro Website" in content
    assert "modified: 2024-04-28 16:45 UTC" in content
    assert meta["untrusted"] is True

    # Only the zones were asked for, and nothing was written upstream.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in cf["rec"].calls]
    zones = [q for (u, q) in calls if u.path == "/client/v4/zones"]
    assert zones and zones[0]["per_page"] == "25"
    assert cf["rec"].writes() == []
    assert base.run_sync("cloudflare")["unchanged"] == 2


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More zones than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    zones = [{"id": f"zone_{i}", "name": f"example{i}.test"} for i in range(cloudflare.LIMIT + 1)]

    def fake_zones(_c):
        return zones, True

    monkeypatch.setattr(cloudflare, "_zones", fake_zones)
    items = list(cloudflare.sync(None, {}))
    assert len([i for i in items if i.kind == "zone"]) == cloudflare.LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(cf):
    from ops_dashboard import db
    base.connect("cloudflare", token=TOKEN)
    base.run_sync("cloudflare")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("cloudflare"), ensure_ascii=False)
    assert TOKEN not in str(store.get_account("cloudflare"))
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in cf["rec"].calls)
    assert all("token=" not in c["url"] for c in cf["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in cf["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in cf["rec"].calls)


def test_cloudflare_is_read_only(cf):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("cloudflare")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("cloudflare")["has_writes"] is False
    base.connect("cloudflare", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("cloudflare", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("cloudflare")["permission"] == "read"


def test_the_connector_is_in_the_catalog(cf):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("cloudflare")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#F6821F"
    assert "cloudflare" in [c.id for c in base.all_connectors()]

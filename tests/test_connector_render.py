"""Render connector (API key): the key lives only in the keychain and travels
in the ``Authorization: Bearer`` header, the connection is tested against
``/v1/owners``, the services become clean untrusted vault documents, and
nothing is ever written to Render. The key never leaks.
Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, render  # noqa: E402

KEY = "renderTestKeyNotReal01"
WRONG = "renderWrongKeyNotReal02"
NO_SCOPE = "renderNoScopeKeyNotReal03"

OWNERS_URL = "https://api.render.com/v1/owners?limit=1"
SERVICES_URL = "https://api.render.com/v1/services?limit=25"


@pytest.fixture
def rn(tmp_path):
    rec = Recorded.load("render/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(render.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'render'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_key_is_kept_in_the_keychain_only(rn):
    from ops_dashboard import db
    base.connect("render", token=KEY)
    assert store.get_account("render")["status"] == "connected"
    assert store.get_account("render")["account_label"] == "Ana Example (ana@example.test)"
    assert rn["kc"].items and any(KEY in v for v in rn["kc"].items.values())
    assert db.list_connections() == []                     # no plaintext copy in the database
    # The key goes in one header and nowhere else.
    assert rn["rec"].calls[0]["url"] == OWNERS_URL
    assert rn["rec"].calls[0]["auth"] == f"Bearer {KEY}"
    assert all(KEY not in c["url"] for c in rn["rec"].calls)


def test_the_owners_endpoint_is_the_connection_test(rn):
    base.connect("render", token=KEY)
    assert [c["url"] for c in rn["rec"].calls] == [OWNERS_URL]


def test_a_wrong_key_is_refused_with_a_clear_message(rn):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("render", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "render" in str(e.value)
    assert KEY not in str(e.value)                        # the key is not echoed back
    assert rn["kc"].items == {}                            # a refused key is not stored
    assert store.get_account("render")["status"] != "connected"
    assert store.get_account("render")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_key_that_may_not_read_is_refused_with_a_clear_message(rn):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("render", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "render" in str(e.value)
    assert KEY not in str(e.value)
    assert rn["kc"].items == {}
    assert store.get_account("render")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_key_is_refused(rn):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("render", token="")
    assert e.value.code == "bad_token"
    assert KEY not in str(e.value)
    assert rn["kc"].items == {}
    assert _docs(db) == {}
    assert rn["rec"].calls == []                           # nothing was even asked


def test_a_key_with_spaces_is_refused(rn):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("render", token=KEY + " oops")
    assert e.value.code == "bad_token"
    assert KEY not in str(e.value)
    assert rn["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_services(rn):
    from ops_dashboard import db
    base.connect("render", token=KEY)
    assert base.run_sync("render") == {"fetched": 3, "inserted_or_updated": 3, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "render/service/srv-8f3k2m1p",
        "render/service/srv-2d4n6q8r",
        "render/service/srv-9w7x5v3t",
    }

    title, content, meta = docs["render/service/srv-8f3k2m1p"]
    assert title == "acme-storefront"
    assert "Render service: acme-storefront" in content
    assert "id: srv-8f3k2m1p" in content
    assert "name: acme-storefront" in content
    assert "type: web_service" in content
    assert "repo: acme/storefront" in content
    assert "branch: main" in content
    assert "suspended: false" in content
    assert "url: https://acme-storefront.onrender.com" in content
    assert "updated: 2024-05-02 09:15 UTC" in content
    assert meta["url"] == "https://acme-storefront.onrender.com"
    assert meta["untrusted"] is True
    assert "render" in meta["tags"] and "service" in meta["tags"]

    _title, content, _meta = docs["render/service/srv-2d4n6q8r"]
    assert "type: static_site" in content
    assert "repo: acme/docs" in content                    # a full URL is read as owner/repo
    assert "branch: release" in content
    assert "suspended: true" in content
    assert "updated: 2024-04-11 14:05 UTC" in content

    _title, content, meta = docs["render/service/srv-9w7x5v3t"]
    assert "type: worker" in content
    assert "suspended: false" in content
    assert "repo:" not in content                           # an empty repo is not kept
    assert "branch:" not in content
    assert "url:" not in content
    # A service without a public url links to its page in the dashboard.
    assert meta["url"] == "https://dashboard.render.com/services/srv-9w7x5v3t"

    # Only the owners and the services were asked for, and nothing was
    # written upstream.
    assert [c["url"] for c in rn["rec"].calls] == [OWNERS_URL, SERVICES_URL]
    assert rn["rec"].writes() == []
    assert base.run_sync("render")["unchanged"] == 3


def test_the_reads_are_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More services than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    services = [dict(id="srv-" + str(i), name="Service " + str(i), type="web_service")
                for i in range(render.LIMIT + 1)]

    monkeypatch.setattr(render, "_get", lambda _c, _path, _params=None: services)
    items = list(render.sync(None, {}))
    assert len([i for i in items if i.kind == "service"]) == render.LIMIT
    assert items[-1] is base.PARTIAL


def test_the_key_never_leaks(rn):
    from ops_dashboard import db
    base.connect("render", token=KEY)
    base.run_sync("render")
    docs = _docs(db)
    assert KEY not in json.dumps(docs, ensure_ascii=False)
    assert KEY not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert KEY not in json.dumps(base.load_state("render"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(KEY not in c["url"] for c in rn["rec"].calls)
    assert all("key=" not in c["url"] for c in rn["rec"].calls)
    assert all(KEY not in str(c["body"]) for c in rn["rec"].calls)
    assert all(c["auth"] == f"Bearer {KEY}" for c in rn["rec"].calls)


def test_render_is_read_only(rn):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("render")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("render")["has_writes"] is False
    base.connect("render", token=KEY)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("render", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("render")["permission"] == "read"


def test_the_connector_is_in_the_catalog(rn):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("render")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#00A0E9"
    assert "render" in [c.id for c in base.all_connectors()]


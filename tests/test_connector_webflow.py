"""Webflow connector (API v2 token): the token lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/v2/sites``, the sites and their CMS collections become clean
untrusted vault documents, and nothing is ever written to Webflow. The token
never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, webflow  # noqa: E402

TOKEN = "wf_TEST_api_token_not_real_0123456789"
WRONG = "wf_WRONG_api_token_not_real"
NO_SCOPE = "wf_NOSCOPE_api_token_not_real"

SITE_A = "62f9c1a3e4b5d6f7089a0b1c"
SITE_B = "62f9c1a3e4b5d6f7089a0b1d"


@pytest.fixture
def wf(tmp_path):
    rec = Recorded.load("webflow/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(webflow.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'webflow'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(wf):
    from ops_dashboard import db
    base.connect("webflow", token=TOKEN)
    assert store.get_account("webflow")["status"] == "connected"
    assert store.get_account("webflow")["account_label"] == "Webflow (2 sites)"
    assert wf["kc"].items and any(TOKEN in v for v in wf["kc"].items.values())
    assert db.list_connections() == []                     # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert wf["rec"].calls[0]["url"] == "https://api.webflow.com/v2/sites"
    assert wf["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in wf["rec"].calls)


def test_the_sites_endpoint_is_the_connection_test(wf):
    base.connect("webflow", token=TOKEN)
    assert [c["url"] for c in wf["rec"].calls] == [
        "https://api.webflow.com/v2/sites"]


def test_a_wrong_token_is_refused_with_a_clear_message(wf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("webflow", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "webflow" in str(e.value)
    assert WRONG not in str(e.value)                        # the token is not echoed back
    assert wf["kc"].items == {}                            # a refused token is not stored
    assert store.get_account("webflow")["status"] != "connected"
    assert store.get_account("webflow")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(wf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("webflow", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "webflow" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert wf["kc"].items == {}
    assert store.get_account("webflow")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(wf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("webflow", token="")
    assert e.value.code == "bad_token"
    assert wf["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_sites_and_the_collections(wf):
    from ops_dashboard import db
    base.connect("webflow", token=TOKEN)
    assert base.run_sync("webflow") == {"fetched": 5, "inserted_or_updated": 5, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        f"webflow/site/{SITE_A}",
        f"webflow/site/{SITE_B}",
        f"webflow/collection/{SITE_A}:6633f4b2a7c8d9e0f1a2b3c4",
        f"webflow/collection/{SITE_A}:6633f4b2a7c8d9e0f1a2b3c5",
        f"webflow/collection/{SITE_B}:7711aa22b3c4d5e6f7a8b9c0",
    }

    title, content, meta = docs[f"webflow/site/{SITE_A}"]
    assert title == "Acme Marketing"
    assert "Webflow site: Acme Marketing" in content
    assert "site: Acme Marketing" in content
    assert f"site id: {SITE_A}" in content
    assert "short name: acme-marketing" in content
    assert "created: 2024-01-15 09:00 UTC" in content
    assert "last updated: 2024-05-20 11:30 UTC" in content
    assert "last published: 2024-05-18 08:15 UTC" in content
    assert meta["untrusted"] is True
    assert "webflow" in meta["tags"] and "site" in meta["tags"]

    title, content, meta = docs[f"webflow/site/{SITE_B}"]
    assert title == "Acme Docs"
    assert "last published: 2024-04-10 10:20 UTC" in content
    assert meta["untrusted"] is True

    title, content, meta = docs[f"webflow/collection/{SITE_A}:6633f4b2a7c8d9e0f1a2b3c4"]
    assert title == "Blog Posts"
    assert "Webflow collection: Blog Posts (Acme Marketing)" in content
    assert "site: Acme Marketing" in content
    assert "collection id: 6633f4b2a7c8d9e0f1a2b3c4" in content
    assert "slug: blog-posts" in content
    assert "type: collection" in content
    assert "created: 2024-01-15 09:05 UTC" in content
    assert "last updated: 2024-05-19 12:00 UTC" in content
    assert meta["untrusted"] is True
    assert "webflow" in meta["tags"] and "collection" in meta["tags"]

    title, content, _meta = docs[f"webflow/collection/{SITE_A}:6633f4b2a7c8d9e0f1a2b3c5"]
    assert title == "Authors"
    assert "slug: authors" in content

    title, content, _meta = docs[f"webflow/collection/{SITE_B}:7711aa22b3c4d5e6f7a8b9c0"]
    assert title == "Help Center"
    assert "Webflow collection: Help Center (Acme Docs)" in content

    # Only the sites and the collections were asked for, and nothing was
    # written upstream.
    assert [c["url"] for c in wf["rec"].calls] == [
        "https://api.webflow.com/v2/sites",
        "https://api.webflow.com/v2/sites",
        f"https://api.webflow.com/v2/sites/{SITE_A}/collections",
        f"https://api.webflow.com/v2/sites/{SITE_B}/collections",
    ]
    assert wf["rec"].writes() == []
    assert base.run_sync("webflow")["unchanged"] == 5


def test_a_site_without_a_cms_is_not_a_failure(wf):
    """A site with no CMS answers 404: the sync goes on with the rest."""
    from ops_dashboard import db
    rec = wf["rec"]
    rec.entries.insert(0, {"method": "GET",
                           "url": f"https://api.webflow.com/v2/sites/{SITE_B}/collections",
                           "match_auth": f"Bearer {TOKEN}", "status": 404,
                           "json": {"message": "Collections not found", "code": "not_found"}})
    base.connect("webflow", token=TOKEN)
    base.run_sync("webflow")
    docs = _docs(db)
    assert f"webflow/collection/{SITE_B}:7711aa22b3c4d5e6f7a8b9c0" not in docs
    assert f"webflow/site/{SITE_B}" in docs
    assert f"webflow/collection/{SITE_A}:6633f4b2a7c8d9e0f1a2b3c4" in docs


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More sites and collections than the caps allow: the read stops at the
    cap and the sync says it did not finish, so nothing is pruned as if the
    set were complete."""
    sites = [dict(id=f"s{i:04d}", name=f"Site {i}") for i in range(webflow.SITES_LIMIT + 1)]
    collections = [dict(id=f"c{i:04d}", name=f"Collection {i}")
                   for i in range(webflow.COLLECTIONS_LIMIT + 1)]

    monkeypatch.setattr(webflow, "_sites", lambda _c: (sites, True))
    monkeypatch.setattr(webflow, "_collections", lambda _c, _sid: (collections, True))
    items = list(webflow.sync(None, {}))
    assert len([i for i in items if i.kind == "site"]) == webflow.SITES_LIMIT
    assert len([i for i in items if i.kind == "collection"]) == (
        webflow.TOP_SITES_LIMIT * webflow.COLLECTIONS_LIMIT)
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(wf):
    from ops_dashboard import db
    base.connect("webflow", token=TOKEN)
    base.run_sync("webflow")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("webflow"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in wf["rec"].calls)
    assert all("token=" not in c["url"] for c in wf["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in wf["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in wf["rec"].calls)


def test_webflow_is_read_only(wf):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("webflow")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("webflow")["has_writes"] is False
    base.connect("webflow", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("webflow", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("webflow")["permission"] == "read"


def test_the_connector_is_in_the_catalog(wf):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("webflow")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#4353ff"
    assert "webflow" in [c.id for c in base.all_connectors()]

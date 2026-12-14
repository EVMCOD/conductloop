"""Dub connector (API key): the token lives only in the keychain and travels
in the ``Authorization: Bearer`` header, the connection is tested against
``/domains``, the domains and the recent links become clean untrusted vault
documents, and nothing is ever written to Dub. The token never leaks.
Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, dub  # noqa: E402

TOKEN = "dubDummyTokenForTests01"
WRONG = "dubWrongTokenForTests01"
NO_SCOPE = "dubNoScopeTokenForTests01"


@pytest.fixture
def db_(tmp_path):
    rec = Recorded.load("dub/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(dub.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'dub'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(db_):
    from ops_dashboard import db
    base.connect("dub", token=TOKEN)
    assert store.get_account("dub")["status"] == "connected"
    assert store.get_account("dub")["account_label"] == "Dub (acme.com)"
    assert db_["kc"].items and any(TOKEN in v for v in db_["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert db_["rec"].calls[0]["url"] == "https://api.dub.co/domains"
    assert db_["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in db_["rec"].calls)


def test_the_domains_endpoint_is_the_connection_test(db_):
    base.connect("dub", token=TOKEN)
    assert [c["url"] for c in db_["rec"].calls] == [
        "https://api.dub.co/domains"]


def test_a_wrong_token_is_refused_with_a_clear_message(db_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("dub", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "dub" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert db_["kc"].items == {}                         # a refused token is not stored
    assert store.get_account("dub")["status"] != "connected"
    assert store.get_account("dub")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(db_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("dub", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "dub" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert db_["kc"].items == {}
    assert store.get_account("dub")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(db_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("dub", token="this is not a token")
    assert e.value.code == "bad_token"
    assert "this is not a token" not in str(e.value)
    assert db_["kc"].items == {}
    assert db_["rec"].calls == []                        # no request was even made
    assert _docs(db) == {}


def test_an_empty_token_is_refused(db_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("dub", token="")
    assert e.value.code == "bad_token"
    assert db_["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_domains_and_the_recent_links(db_):
    from ops_dashboard import db
    base.connect("dub", token=TOKEN)
    expected = dict(fetched=4, inserted_or_updated=4, unchanged=0)
    assert base.run_sync("dub") == expected
    docs = _docs(db)
    want = [
        "dub/domain/dom-001",
        "dub/domain/dom-002",
        "dub/link/lnk-001",
        "dub/link/lnk-002",
    ]
    assert set(docs) == set(want)

    title, content, meta = docs["dub/domain/dom-001"]
    assert title == "acme.com"
    assert "Dub domain acme.com" in content
    assert "id: dom-001" in content
    assert "slug: acme.com" in content
    assert "type: domain" in content
    assert "project: prj-001" in content
    assert "verified: yes" in content
    assert "created at: 2023-02-01 10:00 UTC" in content
    assert meta["untrusted"] is True
    assert "dub" in meta["tags"] and "domain" in meta["tags"]

    title, content, _meta = docs["dub/domain/dom-002"]
    assert title == "go.acme.com"
    assert "created at: 2023-09-14 09:00 UTC" in content

    title, content, meta = docs["dub/link/lnk-001"]
    assert title == "Spring campaign"
    assert "Dub link Spring campaign" in content
    assert "id: lnk-001" in content
    assert "key: spring" in content
    assert "url: https://acme.com/spring" in content
    assert "domain: acme.com" in content
    assert "clicks: 42" in content
    assert "created at: 2024-03-01 09:00 UTC" in content
    assert "updated at: 2024-03-20 11:15 UTC" in content
    assert meta["untrusted"] is True
    assert "dub" in meta["tags"] and "link" in meta["tags"]

    title, content, _meta = docs["dub/link/lnk-002"]
    assert title == "Product docs"
    assert "key: docs" in content
    assert "clicks: 128" in content

    # Only the two resources were asked for, and nothing was written
    # upstream.
    assert [c["url"] for c in db_["rec"].calls] == [
        "https://api.dub.co/domains",
        "https://api.dub.co/domains",
        "https://api.dub.co/links",
    ]
    assert db_["rec"].writes() == []
    assert base.run_sync("dub")["unchanged"] == 4


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        if path == dub.DOMAINS_PATH:
            return [dict(id=f"d{i}", slug=f"d{i}.com") for i in range(30)]
        return [dict(id=f"l{i}", key=f"k{i}", url=f"https://x.test/{i}") for i in range(60)]

    monkeypatch.setattr(dub, "_get", fake_get)
    items = list(dub.sync(None, {}))
    assert len([i for i in items if i.kind == "domain"]) == dub.DOMAINS_LIMIT
    assert len([i for i in items if i.kind == "link"]) == dub.LINKS_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(db_):
    from ops_dashboard import db
    base.connect("dub", token=TOKEN)
    base.run_sync("dub")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("dub"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in db_["rec"].calls)
    assert all("token=" not in c["url"] for c in db_["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in db_["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in db_["rec"].calls)


def test_dub_is_read_only(db_):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("dub")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("dub")["has_writes"] is False
    base.connect("dub", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("dub", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("dub")["permission"] == "read"


def test_the_connector_is_in_the_catalog(db_):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("dub")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "web" and spec.brand == "#18181B"
    assert "dub" in [c.id for c in base.all_connectors()]

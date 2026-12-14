"""Productboard connector (API token): the token lives only in the keychain
and travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/features``, the roadmap features and the customer notes become
clean untrusted vault documents, and nothing is ever written to
Productboard. The token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, productboard  # noqa: E402

TOKEN = "productboardDummyTokenForTests01"
WRONG = "productboardWrongTokenForTests01"
NO_SCOPE = "productboardNoScopeTokenForTests01"


@pytest.fixture
def pb(tmp_path):
    rec = Recorded.load("productboard/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(productboard.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'productboard'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(pb):
    from ops_dashboard import db
    base.connect("productboard", token=TOKEN)
    assert store.get_account("productboard")["status"] == "connected"
    assert store.get_account("productboard")["account_label"] == "Productboard (2 features)"
    assert pb["kc"].items and any(TOKEN in v for v in pb["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert pb["rec"].calls[0]["url"] == "https://api.productboard.com/features"
    assert pb["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in pb["rec"].calls)


def test_the_api_version_travels_with_every_request(pb):
    """The version of the API is not a secret, but it has to be there."""
    base.connect("productboard", token=TOKEN)
    assert pb["rec"].calls
    assert all(c["headers"].get("x-version") == "1" for c in pb["rec"].calls)


def test_the_features_endpoint_is_the_connection_test(pb):
    base.connect("productboard", token=TOKEN)
    assert [c["url"] for c in pb["rec"].calls] == [
        "https://api.productboard.com/features"]


def test_a_wrong_token_is_refused_with_a_clear_message(pb):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("productboard", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "productboard" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert pb["kc"].items == {}                          # a refused token is not stored
    assert store.get_account("productboard")["status"] != "connected"
    assert store.get_account("productboard")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(pb):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("productboard", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "productboard" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert pb["kc"].items == {}
    assert store.get_account("productboard")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(pb):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("productboard", token="this is not a token")
    assert e.value.code == "bad_token"
    assert "this is not a token" not in str(e.value)
    assert pb["kc"].items == {}
    assert pb["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_token_is_refused(pb):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("productboard", token="")
    assert e.value.code == "bad_token"
    assert pb["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_features_and_the_notes(pb):
    from ops_dashboard import db
    base.connect("productboard", token=TOKEN)
    expected = dict(fetched=4, inserted_or_updated=4, unchanged=0)
    assert base.run_sync("productboard") == expected
    docs = _docs(db)
    want = [
        "productboard/feature/feat-001",
        "productboard/feature/feat-002",
        "productboard/note/note-001",
        "productboard/note/note-002",
    ]
    assert set(docs) == set(want)

    title, content, meta = docs["productboard/feature/feat-001"]
    assert title == "Roadmap portal · in progress"
    assert "Productboard feature Roadmap portal" in content
    assert "id: feat-001" in content
    assert "description: A portal where the customers see the roadmap" in content
    assert "state: in progress" in content
    assert "roadmap: Q1 Platform" in content
    assert "created at: 2024-01-15 09:00 UTC" in content
    assert "updated at: 2024-03-04 10:30 UTC" in content
    assert meta["untrusted"] is True
    assert "productboard" in meta["tags"] and "feature" in meta["tags"]

    title, content, _meta = docs["productboard/feature/feat-002"]
    assert title == "Slack notifications · released"
    assert "state: released" in content
    assert "created at: 2024-01-20 08:00 UTC" in content
    assert "updated at: 2024-02-27 16:00 UTC" in content

    title, content, meta = docs["productboard/note/note-001"]
    assert title == "The portal needs SSO"
    assert "Productboard note The portal needs SSO" in content
    assert "id: note-001" in content
    assert "content: Customers want to sign in with their own identity provider." in content
    assert "customer: Ana Ruiz" in content
    assert "author: Sam Lee" in content
    assert "created at: 2024-02-01 11:00 UTC" in content
    assert "updated at: 2024-02-02 09:00 UTC" in content
    assert meta["untrusted"] is True
    assert "productboard" in meta["tags"] and "note" in meta["tags"]

    title, content, _meta = docs["productboard/note/note-002"]
    assert title == "Loved the new board view"
    assert "customer: Kim Ono" in content
    assert "created at: 2024-02-10 13:00 UTC" in content

    # Only the two resources were asked for, and nothing was written
    # upstream.
    assert [c["url"] for c in pb["rec"].calls] == [
        "https://api.productboard.com/features",
        "https://api.productboard.com/features",
        "https://api.productboard.com/notes",
    ]
    assert pb["rec"].writes() == []
    assert base.run_sync("productboard")["unchanged"] == 4


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        if path == "/features":
            return [dict(id=f"f{i}", name=f"Feature {i}") for i in range(30)]
        return [dict(id=f"n{i}", title=f"Note {i}") for i in range(30)]

    monkeypatch.setattr(productboard, "_get", fake_get)
    items = list(productboard.sync(None, {}))
    assert len([i for i in items if i.kind == "feature"]) == productboard.FEATURES_LIMIT
    assert len([i for i in items if i.kind == "note"]) == productboard.NOTES_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(pb):
    from ops_dashboard import db
    base.connect("productboard", token=TOKEN)
    base.run_sync("productboard")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("productboard"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in pb["rec"].calls)
    assert all("token=" not in c["url"] for c in pb["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in pb["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in pb["rec"].calls)


def test_productboard_is_read_only(pb):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("productboard")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("productboard")["has_writes"] is False
    base.connect("productboard", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("productboard", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("productboard")["permission"] == "read"


def test_the_connector_is_in_the_catalog(pb):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("productboard")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#0B6EDB"
    assert "productboard" in [c.id for c in base.all_connectors()]

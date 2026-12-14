"""Front connector (API token): the token lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/inboxes``, the shared inboxes and the recent conversations become
clean untrusted vault documents, and nothing is ever written to Front. The
token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, front  # noqa: E402

TOKEN = "frontDummyTokenForTests01"
WRONG = "frontWrongTokenForTests01"
NO_SCOPE = "frontNoScopeTokenForTests01"


@pytest.fixture
def fr(tmp_path):
    rec = Recorded.load("front/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(front.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'front'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(fr):
    from ops_dashboard import db
    base.connect("front", token=TOKEN)
    assert store.get_account("front")["status"] == "connected"
    assert store.get_account("front")["account_label"] == "Front (2 inboxes)"
    assert fr["kc"].items and any(TOKEN in v for v in fr["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert fr["rec"].calls[0]["url"] == "https://api2.frontapp.com/inboxes"
    assert fr["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in fr["rec"].calls)


def test_the_inboxes_endpoint_is_the_connection_test(fr):
    base.connect("front", token=TOKEN)
    assert [c["url"] for c in fr["rec"].calls] == [
        "https://api2.frontapp.com/inboxes"]


def test_a_wrong_token_is_refused_with_a_clear_message(fr):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("front", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "front" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert fr["kc"].items == {}                          # a refused token is not stored
    assert store.get_account("front")["status"] != "connected"
    assert store.get_account("front")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(fr):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("front", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "front" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert fr["kc"].items == {}
    assert store.get_account("front")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(fr):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("front", token="this is not a token")
    assert e.value.code == "bad_token"
    assert "this is not a token" not in str(e.value)
    assert fr["kc"].items == {}
    assert fr["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_token_is_refused(fr):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("front", token="")
    assert e.value.code == "bad_token"
    assert fr["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_inboxes_and_the_conversations(fr):
    from ops_dashboard import db
    base.connect("front", token=TOKEN)
    expected = dict(fetched=4, inserted_or_updated=4, unchanged=0)
    assert base.run_sync("front") == expected
    docs = _docs(db)
    want = [
        "front/inbox/inbox-001",
        "front/inbox/inbox-002",
        "front/conversation/conv-001",
        "front/conversation/conv-002",
    ]
    assert set(docs) == set(want)

    title, content, meta = docs["front/inbox/inbox-001"]
    assert title == "Support"
    assert "Front inbox Support" in content
    assert "id: inbox-001" in content
    assert "address: support@acme.test" in content
    assert "team: team-001" in content
    assert "created at: 2023-11-02 10:00 UTC" in content
    assert "updated at: 2024-02-01 09:00 UTC" in content
    assert meta["untrusted"] is True
    assert "front" in meta["tags"] and "inbox" in meta["tags"]

    title, content, _meta = docs["front/inbox/inbox-002"]
    assert title == "Billing"
    assert "address: billing@acme.test" in content
    assert "created at: 2024-01-05 10:00 UTC" in content

    title, content, meta = docs["front/conversation/conv-001"]
    assert title == "Cannot log in to my account · open"
    assert "Front conversation Cannot log in to my account" in content
    assert "id: conv-001" in content
    assert "state: open" in content
    assert "inbox: Support" in content
    assert "assignee: Ana Ruiz" in content
    assert "customer: Kim Ono" in content
    assert "tags: login" in content
    assert "created at: 2024-02-11 08:30 UTC" in content
    assert "updated at: 2024-02-11 09:15 UTC" in content
    assert meta["untrusted"] is True
    assert "front" in meta["tags"] and "conversation" in meta["tags"]

    title, content, _meta = docs["front/conversation/conv-002"]
    assert title == "Invoice for January · closed"
    assert "state: closed" in content
    assert "inbox: Billing" in content
    assert "tags: billing, invoice" in content
    assert "updated at: 2024-02-16 11:20 UTC" in content

    # Only the two resources were asked for, and nothing was written
    # upstream.
    assert [c["url"] for c in fr["rec"].calls] == [
        "https://api2.frontapp.com/inboxes",
        "https://api2.frontapp.com/inboxes",
        "https://api2.frontapp.com/conversations",
    ]
    assert fr["rec"].writes() == []
    assert base.run_sync("front")["unchanged"] == 4


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        if path == "/inboxes":
            return [dict(id=f"i{i}", name=f"Inbox {i}") for i in range(30)]
        return [dict(id=f"c{i}", subject=f"Conversation {i}") for i in range(30)]

    monkeypatch.setattr(front, "_get", fake_get)
    items = list(front.sync(None, {}))
    assert len([i for i in items if i.kind == "inbox"]) == front.INBOXES_LIMIT
    assert len([i for i in items if i.kind == "conversation"]) == front.CONVERSATIONS_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(fr):
    from ops_dashboard import db
    base.connect("front", token=TOKEN)
    base.run_sync("front")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("front"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in fr["rec"].calls)
    assert all("token=" not in c["url"] for c in fr["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in fr["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in fr["rec"].calls)


def test_front_is_read_only(fr):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("front")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("front")["has_writes"] is False
    base.connect("front", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("front", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("front")["permission"] == "read"


def test_the_connector_is_in_the_catalog(fr):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("front")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#1F3B73"
    assert "front" in [c.id for c in base.all_connectors()]

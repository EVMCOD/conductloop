"""Help Scout connector (access token): the token lives only in the keychain
and travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/mailboxes``, the mailboxes and the recent conversations become
clean untrusted vault documents, and nothing is ever written to Help Scout.
The token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, helpscout  # noqa: E402

TOKEN = "helpscoutDummyTokenForTests01"
WRONG = "helpscoutWrongTokenForTests01"
NO_SCOPE = "helpscoutNoScopeTokenForTests01"


@pytest.fixture
def hs(tmp_path):
    rec = Recorded.load("helpscout/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(helpscout.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'helpscout'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(hs):
    from ops_dashboard import db
    base.connect("helpscout", token=TOKEN)
    assert store.get_account("helpscout")["status"] == "connected"
    assert store.get_account("helpscout")["account_label"] == "Help Scout (2 mailboxes)"
    assert hs["kc"].items and any(TOKEN in v for v in hs["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert hs["rec"].calls[0]["url"] == "https://api.helpscout.net/v2/mailboxes"
    assert hs["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in hs["rec"].calls)


def test_the_mailboxes_endpoint_is_the_connection_test(hs):
    base.connect("helpscout", token=TOKEN)
    assert [c["url"] for c in hs["rec"].calls] == [
        "https://api.helpscout.net/v2/mailboxes"]


def test_a_wrong_token_is_refused_with_a_clear_message(hs):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("helpscout", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "helpscout" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert hs["kc"].items == {}                          # a refused token is not stored
    assert store.get_account("helpscout")["status"] != "connected"
    assert store.get_account("helpscout")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(hs):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("helpscout", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "helpscout" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert hs["kc"].items == {}
    assert store.get_account("helpscout")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(hs):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("helpscout", token="this is not a token")
    assert e.value.code == "bad_token"
    assert "this is not a token" not in str(e.value)
    assert hs["kc"].items == {}
    assert hs["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_token_is_refused(hs):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("helpscout", token="")
    assert e.value.code == "bad_token"
    assert hs["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_mailboxes_and_the_recent_conversations(hs):
    from ops_dashboard import db
    base.connect("helpscout", token=TOKEN)
    assert base.run_sync("helpscout") == {"fetched": 4, "inserted_or_updated": 4, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "helpscout/mailbox/1",
        "helpscout/mailbox/2",
        "helpscout/conversation/1001",
        "helpscout/conversation/1002",
    }

    title, content, meta = docs["helpscout/mailbox/1"]
    assert title == "Support · active"
    assert "Help Scout mailbox: Support" in content
    assert "id: 1" in content
    assert "email: support@acme.example.com" in content
    assert "status: active" in content
    assert "created at: 2023-01-05 09:00 UTC" in content
    assert meta["untrusted"] is True
    assert "helpscout" in meta["tags"] and "mailbox" in meta["tags"]

    _title, content, _meta = docs["helpscout/mailbox/2"]
    assert "email: billing@acme.example.com" in content

    title, content, meta = docs["helpscout/conversation/1001"]
    assert title == "Cannot reset my password · active"
    assert "Help Scout conversation: Cannot reset my password" in content
    assert "id: 1001" in content
    assert "status: active" in content
    assert "customer: Ana Ruiz · ana@acme.example.com" in content
    assert "assignee: Luis Vega · luis@acme.example.com" in content
    assert "tags: password, login" in content
    assert "preview: I tried to reset my password" in content
    assert "created at: 2024-02-05 09:00 UTC" in content
    assert "updated at: 2024-02-05 10:30 UTC" in content
    assert meta["untrusted"] is True
    assert "helpscout" in meta["tags"] and "conversation" in meta["tags"]

    _title, content, _meta = docs["helpscout/conversation/1002"]
    assert "status: pending" in content
    assert "customer: Marta Soto · marta@acme.example.com" in content
    assert "assignee" not in content                      # nobody has it yet

    # Only the two resources were asked for, and nothing was written upstream.
    assert [c["url"] for c in hs["rec"].calls] == [
        "https://api.helpscout.net/v2/mailboxes",
        "https://api.helpscout.net/v2/mailboxes",
        "https://api.helpscout.net/v2/conversations?limit=25",
    ]
    assert hs["rec"].writes() == []
    assert base.run_sync("helpscout")["unchanged"] == 4


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        rows = [{"id": i, "name": "Item", "subject": "A subject", "status": "active"}
                for i in range(30)]
        if path == "/mailboxes":
            return {"_embedded": {"mailboxes": rows}, "total": 90}
        return {"_embedded": {"conversations": rows}, "total": 90}

    monkeypatch.setattr(helpscout, "_get", fake_get)
    items = list(helpscout.sync(None, {}))
    assert len([i for i in items if i.kind == "mailbox"]) == helpscout.MAILBOXES_LIMIT
    assert len([i for i in items if i.kind == "conversation"]) == helpscout.CONVERSATIONS_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(hs):
    from ops_dashboard import db
    base.connect("helpscout", token=TOKEN)
    base.run_sync("helpscout")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("helpscout"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in hs["rec"].calls)
    assert all("token=" not in c["url"] for c in hs["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in hs["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in hs["rec"].calls)


def test_helpscout_is_read_only(hs):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("helpscout")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("helpscout")["has_writes"] is False
    base.connect("helpscout", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("helpscout", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("helpscout")["permission"] == "read"


def test_the_connector_is_in_the_catalog(hs):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("helpscout")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#1E3A5F"
    assert "helpscout" in [c.id for c in base.all_connectors()]

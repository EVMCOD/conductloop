"""Brevo connector (API key): the key lives only in the keychain and travels
in the ``api-key`` header (and in no other), the connection is tested
against ``/account``, the campaigns and the contact lists become clean
untrusted vault documents, and nothing is ever written to Brevo. The key
never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, brevo  # noqa: E402

TOKEN = "brevoDummyTokenForTests01"
WRONG = "brevoWrongTokenForTests01"
NO_SCOPE = "brevoNoScopeTokenForTests01"


@pytest.fixture
def bv(tmp_path):
    rec = Recorded.load("brevo/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(brevo.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'brevo'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_key_is_kept_in_the_keychain_only(bv):
    from ops_dashboard import db
    base.connect("brevo", token=TOKEN)
    assert store.get_account("brevo")["status"] == "connected"
    assert store.get_account("brevo")["account_label"] == "Brevo (Acme - ana@acme.example.com)"
    assert bv["kc"].items and any(TOKEN in v for v in bv["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The key goes in the header Brevo asks for, and nowhere else.
    assert bv["rec"].calls[0]["url"] == "https://api.brevo.com/v3/account"
    assert bv["rec"].calls[0]["headers"]["api-key"] == TOKEN
    assert "authorization" not in bv["rec"].calls[0]["headers"]
    assert all(TOKEN not in c["url"] for c in bv["rec"].calls)


def test_the_account_endpoint_is_the_connection_test(bv):
    base.connect("brevo", token=TOKEN)
    assert [c["url"] for c in bv["rec"].calls] == [
        "https://api.brevo.com/v3/account"]


def test_a_wrong_key_is_refused_with_a_clear_message(bv):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("brevo", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "brevo" in str(e.value)
    assert WRONG not in str(e.value)                      # the key is not echoed back
    assert bv["kc"].items == {}                          # a refused key is not stored
    assert store.get_account("brevo")["status"] != "connected"
    assert store.get_account("brevo")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_key_without_permission_is_refused_with_a_clear_message(bv):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("brevo", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "brevo" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert bv["kc"].items == {}
    assert store.get_account("brevo")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_that_is_not_a_key_is_refused_before_anything_is_stored(bv):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("brevo", token="this is not a key")
    assert e.value.code == "bad_token"
    assert "this is not a key" not in str(e.value)
    assert bv["kc"].items == {}
    assert bv["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_key_is_refused(bv):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("brevo", token="")
    assert e.value.code == "bad_token"
    assert bv["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_campaigns_and_the_contact_lists(bv):
    from ops_dashboard import db
    base.connect("brevo", token=TOKEN)
    assert base.run_sync("brevo") == {"fetched": 4, "inserted_or_updated": 4, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "brevo/campaign/231",
        "brevo/campaign/232",
        "brevo/list/12",
        "brevo/list/13",
    }

    title, content, meta = docs["brevo/campaign/231"]
    assert title == "Spring sale · sent"
    assert "Brevo campaign: Spring sale" in content
    assert "subject: Spring sale, 20% off" in content
    assert "status: sent" in content
    assert "sender: Acme · marketing@acme.example.com" in content
    assert "sent at: 2024-02-05 09:00 UTC" in content
    assert "delivered: 1180" in content
    assert "opened: 540" in content
    assert "clicked: 210" in content
    assert "bounced: 12" in content
    assert meta["untrusted"] is True
    assert "brevo" in meta["tags"] and "campaign" in meta["tags"] and "sent" in meta["tags"]

    title, content, meta = docs["brevo/campaign/232"]
    assert title == "Newsletter February · draft"
    assert "status: draft" in content
    assert "scheduled at: 2024-03-01 08:00 UTC" in content
    assert meta["untrusted"] is True

    title, content, meta = docs["brevo/list/12"]
    assert title == "Newsletter subscribers"
    assert "Brevo list: Newsletter subscribers" in content
    assert "contacts: 1840" in content
    assert "blacklisted: 12" in content
    assert "created at: 2023-06-01 10:00 UTC" in content
    assert meta["untrusted"] is True
    assert "brevo" in meta["tags"] and "list" in meta["tags"]

    _title, content, _meta = docs["brevo/list/13"]
    assert "contacts: 320" in content

    # Only the two resources were asked for, and nothing was written upstream.
    assert [c["url"] for c in bv["rec"].calls] == [
        "https://api.brevo.com/v3/account",
        "https://api.brevo.com/v3/emailCampaigns?count=25&offset=0&sort=desc",
        "https://api.brevo.com/v3/contacts/lists?count=25&offset=0",
    ]
    assert bv["rec"].writes() == []
    assert base.run_sync("brevo")["unchanged"] == 4


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        return {"data": [{"id": i, "name": "Item", "status": "sent"} for i in range(30)],
                "count": 30, "total": 90}

    monkeypatch.setattr(brevo, "_get", fake_get)
    items = list(brevo.sync(None, {}))
    assert len([i for i in items if i.kind == "campaign"]) == brevo.CAMPAIGNS_LIMIT
    assert len([i for i in items if i.kind == "list"]) == brevo.LISTS_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(bv):
    from ops_dashboard import db
    base.connect("brevo", token=TOKEN)
    base.run_sync("brevo")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("brevo"), ensure_ascii=False)
    # Not in a URL and not in a body: the secret travels in one header.
    assert all(TOKEN not in c["url"] for c in bv["rec"].calls)
    assert all("token=" not in c["url"] for c in bv["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in bv["rec"].calls)
    assert all(c["headers"].get("api-key") == TOKEN for c in bv["rec"].calls)
    assert all("authorization" not in c["headers"] for c in bv["rec"].calls)


def test_brevo_is_read_only(bv):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("brevo")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("brevo")["has_writes"] is False
    base.connect("brevo", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("brevo", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("brevo")["permission"] == "read"


def test_the_connector_is_in_the_catalog(bv):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("brevo")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#0B2265"
    assert "brevo" in [c.id for c in base.all_connectors()]

"""SendGrid connector (API key): the key lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/scopes``, the stats, the templates and the sender identities
become clean untrusted vault documents, and nothing is ever written to
SendGrid. The key never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, sendgrid  # noqa: E402

TOKEN = "sendgridDummyTokenForTests01"
WRONG = "sendgridWrongTokenForTests01"
NO_SCOPE = "sendgridNoScopeTokenForTests01"


@pytest.fixture
def sg(tmp_path):
    rec = Recorded.load("sendgrid/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(sendgrid.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'sendgrid'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_key_is_kept_in_the_keychain_only(sg):
    from ops_dashboard import db
    base.connect("sendgrid", token=TOKEN)
    assert store.get_account("sendgrid")["status"] == "connected"
    assert store.get_account("sendgrid")["account_label"] == "SendGrid (3 scopes)"
    assert sg["kc"].items and any(TOKEN in v for v in sg["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The key goes in one header and nowhere else.
    assert sg["rec"].calls[0]["url"] == "https://api.sendgrid.com/v3/scopes"
    assert sg["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in sg["rec"].calls)


def test_the_scopes_endpoint_is_the_connection_test(sg):
    base.connect("sendgrid", token=TOKEN)
    assert [c["url"] for c in sg["rec"].calls] == [
        "https://api.sendgrid.com/v3/scopes"]


def test_a_wrong_key_is_refused_with_a_clear_message(sg):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("sendgrid", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "sendgrid" in str(e.value)
    assert WRONG not in str(e.value)                      # the key is not echoed back
    assert sg["kc"].items == {}                          # a refused key is not stored
    assert store.get_account("sendgrid")["status"] != "connected"
    assert store.get_account("sendgrid")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_key_without_permission_is_refused_with_a_clear_message(sg):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("sendgrid", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "sendgrid" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert sg["kc"].items == {}
    assert store.get_account("sendgrid")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_key_is_refused(sg):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("sendgrid", token="")
    assert e.value.code == "bad_token"
    assert sg["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_stats_the_templates_and_the_senders(sg):
    from ops_dashboard import db
    base.connect("sendgrid", token=TOKEN)
    assert base.run_sync("sendgrid") == {"fetched": 6, "inserted_or_updated": 6, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "sendgrid/stat/2024-02-05",
        "sendgrid/stat/2024-02-04",
        "sendgrid/template/d-8f2a1b3c4d5e",
        "sendgrid/template/d-9a3b2c4d5e6f",
        "sendgrid/sender/12345",
        "sendgrid/sender/12346",
    }

    title, content, meta = docs["sendgrid/stat/2024-02-05"]
    assert title == "SendGrid stats 2024-02-05"
    assert "date: 2024-02-05" in content
    assert "delivered: 1180" in content
    assert "opens: 540" in content
    assert "clicks: 210" in content
    assert "bounces: 12" in content
    assert "unsubscribes: 3" in content
    assert meta["untrusted"] is True
    assert "sendgrid" in meta["tags"] and "stat" in meta["tags"]

    _title, content, meta = docs["sendgrid/stat/2024-02-04"]
    assert "delivered: 1090" in content
    assert meta["untrusted"] is True

    title, content, meta = docs["sendgrid/template/d-8f2a1b3c4d5e"]
    assert title == "Welcome email"
    assert "SendGrid template: Welcome email" in content
    assert "id: d-8f2a1b3c4d5e" in content
    assert "generation: dynamic" in content
    assert "updated at: 2024-02-01 10:00 UTC" in content
    assert meta["untrusted"] is True

    _title, content, _meta = docs["sendgrid/template/d-9a3b2c4d5e6f"]
    assert "name: Password reset" in content

    title, content, meta = docs["sendgrid/sender/12345"]
    assert title == "Acme Inc"
    assert "SendGrid sender: Acme Inc" in content
    assert "id: 12345" in content
    assert "email: billing@acme.example.com" in content
    assert "hostname: acme.example.com" in content
    assert "verified: yes" in content
    assert "default: yes" in content
    assert meta["untrusted"] is True

    _title, content, _meta = docs["sendgrid/sender/12346"]
    assert "verified: no" in content
    assert "default" not in content

    # Only the three resources were asked for, and nothing was written upstream.
    assert [c["url"] for c in sg["rec"].calls] == [
        "https://api.sendgrid.com/v3/scopes",
        "https://api.sendgrid.com/v3/stats",
        "https://api.sendgrid.com/v3/templates?generations=limit&offset=0",
        "https://api.sendgrid.com/v3/sender_identities",
    ]
    assert sg["rec"].writes() == []
    assert base.run_sync("sendgrid")["unchanged"] == 6


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        rows = [{"id": f"row{i:03d}", "name": "Item", "date": "2024-01-01"} for i in range(30)]
        if path.endswith("/stats"):
            return rows
        return {"_metadata": {"count": 30, "next_offset": 30}, "result": rows}

    monkeypatch.setattr(sendgrid, "_get", fake_get)
    items = list(sendgrid.sync(None, {}))
    assert len([i for i in items if i.kind == "stat"]) == sendgrid.STATS_LIMIT
    assert len([i for i in items if i.kind == "template"]) == sendgrid.TEMPLATES_LIMIT
    assert len([i for i in items if i.kind == "sender"]) == sendgrid.SENDERS_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(sg):
    from ops_dashboard import db
    base.connect("sendgrid", token=TOKEN)
    base.run_sync("sendgrid")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("sendgrid"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in sg["rec"].calls)
    assert all("token=" not in c["url"] for c in sg["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in sg["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in sg["rec"].calls)


def test_sendgrid_is_read_only(sg):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("sendgrid")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("sendgrid")["has_writes"] is False
    base.connect("sendgrid", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("sendgrid", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("sendgrid")["permission"] == "read"


def test_the_connector_is_in_the_catalog(sg):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("sendgrid")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#1A82E2"
    assert "sendgrid" in [c.id for c in base.all_connectors()]

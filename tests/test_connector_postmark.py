"""Postmark connector (API token): the token lives only in the keychain and
travels in the ``X-Postmark-Server-Token`` header (and in no other), the
connection is tested against ``/servers``, the servers, the delivery stats,
the bounces and the templates become clean untrusted vault documents, and
nothing is ever written to Postmark. The token never leaks. Recorded
responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, postmark  # noqa: E402

TOKEN = "postmarkDummyTokenForTests01"
WRONG = "postmarkWrongTokenForTests01"
NO_SCOPE = "postmarkNoScopeTokenForTests01"


@pytest.fixture
def pm(tmp_path):
    rec = Recorded.load("postmark/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(postmark.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'postmark'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(pm):
    from ops_dashboard import db
    base.connect("postmark", token=TOKEN)
    assert store.get_account("postmark")["status"] == "connected"
    assert store.get_account("postmark")["account_label"] == "Postmark (2 servers)"
    assert pm["kc"].items and any(TOKEN in v for v in pm["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The token goes in the header Postmark asks for, and nowhere else.
    assert pm["rec"].calls[0]["url"] == "https://api.postmarkapp.com/servers"
    assert pm["rec"].calls[0]["headers"]["x-postmark-server-token"] == TOKEN
    assert "authorization" not in pm["rec"].calls[0]["headers"]
    assert all(TOKEN not in c["url"] for c in pm["rec"].calls)


def test_the_servers_endpoint_is_the_connection_test(pm):
    base.connect("postmark", token=TOKEN)
    assert [c["url"] for c in pm["rec"].calls] == [
        "https://api.postmarkapp.com/servers"]


def test_a_wrong_token_is_refused_with_a_clear_message(pm):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("postmark", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "postmark" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert pm["kc"].items == {}                          # a refused token is not stored
    assert store.get_account("postmark")["status"] != "connected"
    assert store.get_account("postmark")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(pm):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("postmark", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "postmark" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert pm["kc"].items == {}
    assert store.get_account("postmark")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_that_is_not_a_token_is_refused_before_anything_is_stored(pm):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("postmark", token="this is not a token")
    assert e.value.code == "bad_token"
    assert "this is not a token" not in str(e.value)
    assert pm["kc"].items == {}
    assert pm["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_token_is_refused(pm):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("postmark", token="")
    assert e.value.code == "bad_token"
    assert pm["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_servers_the_stats_the_bounces_and_the_templates(pm):
    from ops_dashboard import db
    base.connect("postmark", token=TOKEN)
    assert base.run_sync("postmark") == {"fetched": 9, "inserted_or_updated": 9, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "postmark/server/1234",
        "postmark/server/1235",
        "postmark/delivery/totals",
        "postmark/day/2024-02-05",
        "postmark/day/2024-02-04",
        "postmark/bounce/42",
        "postmark/bounce/43",
        "postmark/template/welcome-email",
        "postmark/template/invoice-reminder",
    }

    title, content, meta = docs["postmark/server/1234"]
    assert title == "Acme Transactional"
    assert "Postmark server: Acme Transactional" in content
    assert "id: 1234" in content
    assert "type: Transactional" in content
    assert "created at: 2023-04-01 10:00 UTC" in content
    assert "track opens: yes" in content
    assert meta["untrusted"] is True
    assert "postmark" in meta["tags"] and "server" in meta["tags"]

    _title, content, _meta = docs["postmark/server/1235"]
    assert "type: Broadcast" in content
    assert "track opens: no" in content

    title, content, meta = docs["postmark/delivery/totals"]
    assert title == "Postmark delivery stats"
    assert "sent: 480" in content
    assert "delivered: 473" in content
    assert "bounced: 6" in content
    assert "spam complaints: 1" in content
    assert meta["untrusted"] is True

    title, content, meta = docs["postmark/day/2024-02-05"]
    assert title == "Postmark delivery 2024-02-05"
    assert "date: 2024-02-05" in content
    assert "sent: 120" in content
    assert "delivered: 118" in content
    assert "bounced: 2" in content
    assert meta["untrusted"] is True

    _title, content, _meta = docs["postmark/day/2024-02-04"]
    assert "sent: 95" in content

    title, content, meta = docs["postmark/bounce/42"]
    assert title == "ana@acme.example.com · HardBounce"
    assert "Postmark bounce: ana@acme.example.com" in content
    assert "id: 42" in content
    assert "type: HardBounce" in content
    assert "tag: welcome-email" in content
    assert "bounced at: 2024-02-05 09:00 UTC" in content
    assert "active: no" in content
    assert meta["untrusted"] is True
    assert "postmark" in meta["tags"] and "bounce" in meta["tags"]

    _title, content, _meta = docs["postmark/bounce/43"]
    assert "type: SoftBounce" in content
    assert "active: yes" in content

    title, content, meta = docs["postmark/template/welcome-email"]
    assert title == "Welcome email · Welcome to Acme"
    assert "Postmark template: Welcome email" in content
    assert "subject: Welcome to Acme" in content
    assert "description: The first email of a new customer" in content
    assert "updated at: 2024-01-20 10:30 UTC" in content
    assert meta["untrusted"] is True
    assert "postmark" in meta["tags"] and "template" in meta["tags"]

    # Only the four resources were asked for, and nothing was written upstream.
    assert [c["url"] for c in pm["rec"].calls] == [
        "https://api.postmarkapp.com/servers",
        "https://api.postmarkapp.com/servers",
        "https://api.postmarkapp.com/delivery-stats",
        "https://api.postmarkapp.com/bounces?count=25&offset=0",
        "https://api.postmarkapp.com/templates",
    ]
    assert pm["rec"].writes() == []
    assert base.run_sync("postmark")["unchanged"] == 9


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        rows = [{"ID": i, "Name": "Item", "Email": "a@b.test", "Type": "HardBounce",
                 "Date": "2024-01-01"} for i in range(30)]
        if path == "/servers":
            return rows
        if path == "/delivery-stats":
            return {"TotalSent": 30, "Days": [{"Date": f"2024-01-{i:02d}"} for i in range(30)]}
        if path == "/bounces":
            return {"TotalCount": 90, "Bounces": rows}
        return {"TotalCount": 90, "Templates": rows}

    monkeypatch.setattr(postmark, "_get", fake_get)
    items = list(postmark.sync(None, {}))
    assert len([i for i in items if i.kind == "server"]) == postmark.SERVERS_LIMIT
    assert len([i for i in items if i.kind == "day"]) == postmark.DAYS_LIMIT
    assert len([i for i in items if i.kind == "bounce"]) == postmark.BOUNCES_LIMIT
    assert len([i for i in items if i.kind == "template"]) == postmark.TEMPLATES_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(pm):
    from ops_dashboard import db
    base.connect("postmark", token=TOKEN)
    base.run_sync("postmark")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("postmark"), ensure_ascii=False)
    # Not in a URL and not in a body: the secret travels in one header.
    assert all(TOKEN not in c["url"] for c in pm["rec"].calls)
    assert all("token=" not in c["url"] for c in pm["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in pm["rec"].calls)
    assert all(c["headers"].get("x-postmark-server-token") == TOKEN for c in pm["rec"].calls)
    assert all("authorization" not in c["headers"] for c in pm["rec"].calls)


def test_postmark_is_read_only(pm):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("postmark")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("postmark")["has_writes"] is False
    base.connect("postmark", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("postmark", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("postmark")["permission"] == "read"


def test_the_connector_is_in_the_catalog(pm):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("postmark")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#1F9CE8"
    assert "postmark" in [c.id for c in base.all_connectors()]

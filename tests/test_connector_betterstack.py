"""Better Stack connector (API token): the token lives only in the keychain
and travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/monitors``, the monitors and the recent incidents become clean
untrusted vault documents, and nothing is ever written to Better Stack. The
token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, betterstack  # noqa: E402

TOKEN = "betterstackDummyTokenForTests01"
WRONG = "betterstackWrongTokenForTests01"
NO_SCOPE = "betterstackNoScopeTokenForTests01"


@pytest.fixture
def bs(tmp_path):
    rec = Recorded.load("betterstack/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(betterstack.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'betterstack'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(bs):
    from ops_dashboard import db
    base.connect("betterstack", token=TOKEN)
    assert store.get_account("betterstack")["status"] == "connected"
    assert store.get_account("betterstack")["account_label"] == "Better Stack (2 monitors)"
    assert bs["kc"].items and any(TOKEN in v for v in bs["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert bs["rec"].calls[0]["url"] == "https://uptime.betterstack.com/api/v2/monitors"
    assert bs["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in bs["rec"].calls)


def test_the_monitors_endpoint_is_the_connection_test(bs):
    base.connect("betterstack", token=TOKEN)
    assert [c["url"] for c in bs["rec"].calls] == [
        "https://uptime.betterstack.com/api/v2/monitors"]


def test_a_wrong_token_is_refused_with_a_clear_message(bs):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("betterstack", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "betterstack" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert bs["kc"].items == {}                          # a refused token is not stored
    assert store.get_account("betterstack")["status"] != "connected"
    assert store.get_account("betterstack")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(bs):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("betterstack", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "betterstack" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert bs["kc"].items == {}
    assert store.get_account("betterstack")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(bs):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("betterstack", token="this is not a token")
    assert e.value.code == "bad_token"
    assert "this is not a token" not in str(e.value)
    assert bs["kc"].items == {}
    assert bs["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_token_is_refused(bs):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("betterstack", token="")
    assert e.value.code == "bad_token"
    assert bs["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_monitors_and_the_recent_incidents(bs):
    from ops_dashboard import db
    base.connect("betterstack", token=TOKEN)
    assert base.run_sync("betterstack") == {"fetched": 4, "inserted_or_updated": 4, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "betterstack/monitor/123456",
        "betterstack/monitor/123457",
        "betterstack/incident/555",
        "betterstack/incident/554",
    }

    title, content, meta = docs["betterstack/monitor/123456"]
    assert title == "Acme website · up"
    assert "Better Stack monitor: Acme website" in content
    assert "id: 123456" in content
    assert "url: https://acme.example.com" in content
    assert "status: up" in content
    assert "paused: no" in content
    assert "http status: 200" in content
    assert "response time: 142 ms" in content
    assert "last check at: 2024-02-05 09:00 UTC" in content
    assert meta["untrusted"] is True
    assert "betterstack" in meta["tags"] and "monitor" in meta["tags"]

    _title, content, _meta = docs["betterstack/monitor/123457"]
    assert "status: down" in content
    assert "http status: 503" in content
    assert "response time: 3200 ms" in content

    title, content, meta = docs["betterstack/incident/555"]
    assert title == "Incident 555 · ongoing"
    assert "Better Stack incident 555" in content
    assert "monitor id: 123457" in content
    assert "status: ongoing" in content
    assert "impact: critical" in content
    assert "started at: 2024-02-05 08:40 UTC" in content
    assert "update: investigating (2024-02-05 08:45 UTC)" in content
    assert "update: identified (2024-02-05 09:05 UTC)" in content
    assert meta["untrusted"] is True
    assert "betterstack" in meta["tags"] and "incident" in meta["tags"]

    _title, content, _meta = docs["betterstack/incident/554"]
    assert "status: resolved" in content
    assert "resolved at: 2024-01-28 14:12 UTC" in content

    # Only the two resources were asked for, and nothing was written upstream.
    assert [c["url"] for c in bs["rec"].calls] == [
        "https://uptime.betterstack.com/api/v2/monitors",
        "https://uptime.betterstack.com/api/v2/monitors",
        "https://uptime.betterstack.com/api/v2/incidents",
    ]
    assert bs["rec"].writes() == []
    assert base.run_sync("betterstack")["unchanged"] == 4


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        rows = [{"id": str(i), "url": "https://acme.example.com",
                 "pronounceable_name": "Item", "status": "up"} for i in range(30)]
        return {"data": rows, "meta": {"current_page": 1, "next_page": 2}}

    monkeypatch.setattr(betterstack, "_get", fake_get)
    items = list(betterstack.sync(None, {}))
    assert len([i for i in items if i.kind == "monitor"]) == betterstack.MONITORS_LIMIT
    assert len([i for i in items if i.kind == "incident"]) == betterstack.INCIDENTS_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(bs):
    from ops_dashboard import db
    base.connect("betterstack", token=TOKEN)
    base.run_sync("betterstack")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("betterstack"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in bs["rec"].calls)
    assert all("token=" not in c["url"] for c in bs["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in bs["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in bs["rec"].calls)


def test_betterstack_is_read_only(bs):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("betterstack")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("betterstack")["has_writes"] is False
    base.connect("betterstack", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("betterstack", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("betterstack")["permission"] == "read"


def test_the_connector_is_in_the_catalog(bs):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("betterstack")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#1B1B1B"
    assert "betterstack" in [c.id for c in base.all_connectors()]

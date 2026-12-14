"""Checkly connector (API token): the token lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/checks``, the synthetic checks and their recent statuses become
clean untrusted vault documents, and nothing is ever written to Checkly. The
token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, checkly  # noqa: E402

TOKEN = "checklyDummyTokenForTests01"
WRONG = "checklyWrongTokenForTests01"
NO_SCOPE = "checklyNoScopeTokenForTests01"


@pytest.fixture
def ck(tmp_path):
    rec = Recorded.load("checkly/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(checkly.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'checkly'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(ck):
    from ops_dashboard import db
    base.connect("checkly", token=TOKEN)
    assert store.get_account("checkly")["status"] == "connected"
    assert store.get_account("checkly")["account_label"] == "Checkly (2 checks)"
    assert ck["kc"].items and any(TOKEN in v for v in ck["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert ck["rec"].calls[0]["url"] == "https://api.checklyhq.com/v1/checks"
    assert ck["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in ck["rec"].calls)


def test_the_checks_endpoint_is_the_connection_test(ck):
    base.connect("checkly", token=TOKEN)
    assert [c["url"] for c in ck["rec"].calls] == [
        "https://api.checklyhq.com/v1/checks"]


def test_a_wrong_token_is_refused_with_a_clear_message(ck):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("checkly", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "checkly" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert ck["kc"].items == {}                          # a refused token is not stored
    assert store.get_account("checkly")["status"] != "connected"
    assert store.get_account("checkly")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(ck):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("checkly", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "checkly" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert ck["kc"].items == {}
    assert store.get_account("checkly")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(ck):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("checkly", token="this is not a token")
    assert e.value.code == "bad_token"
    assert "this is not a token" not in str(e.value)
    assert ck["kc"].items == {}
    assert ck["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_token_is_refused(ck):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("checkly", token="")
    assert e.value.code == "bad_token"
    assert ck["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_checks_and_their_recent_statuses(ck):
    from ops_dashboard import db
    base.connect("checkly", token=TOKEN)
    assert base.run_sync("checkly") == {"fetched": 4, "inserted_or_updated": 4, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "checkly/check/ck1",
        "checkly/check/ck2",
        "checkly/status/st1",
        "checkly/status/st2",
    }

    title, content, meta = docs["checkly/check/ck1"]
    assert title == "Homepage"
    assert "Checkly check Homepage" in content
    assert "id: ck1" in content
    assert "name: Homepage" in content
    assert "type: BROWSER" in content
    assert "group: Web" in content
    assert "activated: yes" in content
    assert "updated at: 2024-02-05 09:00 UTC" in content
    assert meta["untrusted"] is True
    assert "checkly" in meta["tags"] and "check" in meta["tags"]

    title, content, _meta = docs["checkly/check/ck2"]
    assert title == "API health"
    assert "type: API" in content
    assert "group: API" in content

    title, content, meta = docs["checkly/status/st1"]
    assert title == "Homepage · live"
    assert "Checkly check status st1" in content
    assert "id: st1" in content
    assert "check id: ck1" in content
    assert "check: Homepage" in content
    assert "status: live" in content
    assert "started at: 2024-02-05 08:55 UTC" in content
    assert "completed at: 2024-02-05 09:00 UTC" in content
    assert meta["untrusted"] is True
    assert "checkly" in meta["tags"] and "status" in meta["tags"]

    title, content, _meta = docs["checkly/status/st2"]
    assert title == "API health · failed"
    assert "check id: ck2" in content
    assert "status: failed" in content

    # Only the two resources were asked for, and nothing was written
    # upstream.
    assert [c["url"] for c in ck["rec"].calls] == [
        "https://api.checklyhq.com/v1/checks",
        "https://api.checklyhq.com/v1/checks",
        "https://api.checklyhq.com/v1/check-statuses",
    ]
    assert ck["rec"].writes() == []
    assert base.run_sync("checkly")["unchanged"] == 4


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        if path == "/checks":
            return [{"id": str(i), "name": f"Check {i}"} for i in range(30)]
        return [{"id": f"s{i}", "check_id": "0", "status": "LIVE"} for i in range(30)]

    monkeypatch.setattr(checkly, "_get", fake_get)
    items = list(checkly.sync(None, {}))
    assert len([i for i in items if i.kind == "check"]) == checkly.CHECKS_LIMIT
    assert len([i for i in items if i.kind == "status"]) == checkly.STATUSES_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(ck):
    from ops_dashboard import db
    base.connect("checkly", token=TOKEN)
    base.run_sync("checkly")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("checkly"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in ck["rec"].calls)
    assert all("token=" not in c["url"] for c in ck["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in ck["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in ck["rec"].calls)


def test_checkly_is_read_only(ck):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("checkly")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("checkly")["has_writes"] is False
    base.connect("checkly", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("checkly", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("checkly")["permission"] == "read"


def test_the_connector_is_in_the_catalog(ck):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("checkly")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#0B9C8A"
    assert "checkly" in [c.id for c in base.all_connectors()]

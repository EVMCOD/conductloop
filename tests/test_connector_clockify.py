"""Clockify connector (API key): the key lives only in the keychain and
travels in Clockify's own ``X-Api-Key`` header, the connection is tested
against ``/api/v1/user``, the recent time entries of the active workspace
become clean untrusted vault documents, and nothing is ever written to
Clockify. The key never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, clockify  # noqa: E402

# Fake keys: alphanumeric words, long enough to be a key and short enough
# that no secret scanner mistakes them for one.
TOKEN = "clockifyTestTokenNotReal01"
WRONG = "clockifyWrongTokenNotReal02"
NO_SCOPE = "clockifyNoScopeTokenNotReal03"

USER_ID = "5b8f7c6d5e4f3a2b1c0d9e8f"
WORKSPACE_ID = "65b1a2c3d4e5f60718293a4b"
USER = "https://api.clockify.me/api/v1/user"
ENTRIES = (f"https://api.clockify.me/api/v1/workspaces/{WORKSPACE_ID}"
           f"/user/{USER_ID}/time-entries?page-size=25")


@pytest.fixture
def cf(tmp_path):
    rec = Recorded.load("clockify/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(clockify.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'clockify'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_key_is_kept_in_the_keychain_only(cf):
    from ops_dashboard import db
    base.connect("clockify", token=TOKEN)
    assert store.get_account("clockify")["status"] == "connected"
    assert store.get_account("clockify")["account_label"] == "Clockify (Ana Ruiz)"
    assert cf["kc"].items and any(TOKEN in v for v in cf["kc"].items.values())
    assert db.list_connections() == []                 # no plaintext copy in the database
    # The key goes in Clockify's own header and nowhere else.
    assert cf["rec"].calls[0]["url"] == USER
    assert cf["rec"].calls[0]["auth"] is None          # never in Authorization
    assert cf["rec"].calls[0]["headers"]["x-api-key"] == TOKEN
    assert all(TOKEN not in c["url"] for c in cf["rec"].calls)


def test_the_user_endpoint_is_the_connection_test(cf):
    base.connect("clockify", token=TOKEN)
    assert [c["url"] for c in cf["rec"].calls] == [USER]
    assert cf["rec"].calls[0]["method"] == "GET"


def test_a_wrong_key_is_refused_with_a_clear_message(cf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("clockify", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "clockify" in str(e.value)
    assert WRONG not in str(e.value)                    # the key is not echoed back
    assert cf["kc"].items == {}                         # a refused key is not stored
    assert store.get_account("clockify")["status"] != "connected"
    assert store.get_account("clockify")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_key_without_permission_is_refused_with_a_clear_message(cf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("clockify", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "clockify" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert cf["kc"].items == {}
    assert store.get_account("clockify")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_key_is_refused(cf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("clockify", token="")
    assert e.value.code == "bad_token"
    assert cf["kc"].items == {}
    assert _docs(db) == {}


def test_a_key_with_spaces_is_refused(cf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("clockify", token="clockify key with spaces")
    assert e.value.code == "bad_token"
    assert "clockify key with spaces" not in str(e.value)
    assert cf["kc"].items == {}
    assert _docs(db) == {}


def test_a_paste_that_is_not_a_key_is_refused(cf):
    """A paste that does not look like a key is refused before anything is
    stored, before any request is made, and the paste is not echoed back."""
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("clockify", token="short")
    assert e.value.code == "bad_token"
    assert "short" not in str(e.value)
    assert cf["kc"].items == {}
    assert cf["rec"].calls == []
    assert _docs(db) == {}


def test_sync_ingests_the_time_entries(cf):
    from ops_dashboard import db
    base.connect("clockify", token=TOKEN)
    assert base.run_sync("clockify") == {"fetched": 3, "inserted_or_updated": 3, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "clockify/entry/6223a1b2c3d4e5f60718293a4",
        "clockify/entry/6223a1b2c3d4e5f60718293a5",
        "clockify/entry/6223a1b2c3d4e5f60718293a6",
    }

    title, content, meta = docs["clockify/entry/6223a1b2c3d4e5f60718293a4"]
    assert title == "Writing the release notes"
    assert "Clockify time entry: Writing the release notes" in content
    assert "id: 6223a1b2c3d4e5f60718293a4" in content
    assert "description: Writing the release notes" in content
    assert "duration: 1:30:00" in content
    assert "start: 2024-05-02 09:00 UTC" in content
    assert "end: 2024-05-02 10:30 UTC" in content
    assert "billable: yes" in content
    assert meta["untrusted"] is True
    assert "clockify" in meta["tags"] and "entry" in meta["tags"]
    assert "billable" in meta["tags"]

    title, content, meta = docs["clockify/entry/6223a1b2c3d4e5f60718293a5"]
    assert title == "Reviewing pull requests"
    assert "duration: 0:30:00" in content
    assert "start: 2024-05-02 11:00 UTC" in content
    assert "end: 2024-05-02 11:30 UTC" in content
    assert "billable: no" in content
    assert meta["untrusted"] is True
    assert "non-billable" in meta["tags"]

    title, content, meta = docs["clockify/entry/6223a1b2c3d4e5f60718293a6"]
    assert title == "Sprint planning"
    assert "duration: running" in content               # a timer that is still running
    assert "start: 2024-05-03 08:00 UTC" in content
    assert "end:" not in content
    assert meta["untrusted"] is True

    # Only those reads were made, and nothing was written upstream.
    assert [c["url"] for c in cf["rec"].calls] == [USER, USER, ENTRIES]
    assert cf["rec"].writes() == []
    # A second sync reads the same three entries again: nothing changed, so
    # nothing is rewritten.
    assert base.run_sync("clockify")["unchanged"] == 3
    assert set(_docs(db)) == set(docs)


def test_the_workspace_falls_back_to_the_workspaces_of_the_user(monkeypatch):
    """An account with no active workspace: the workspaces of the user are
    asked for and the first one is read."""
    seen = []

    def fake_get(_c, path, _params=None):
        seen.append(path)
        if path == "/user":
            return {"id": "user-1", "name": "Ana Ruiz"}
        if path == "/user/user-1/workspaces":
            return [{"id": "ws-2", "name": "Acme"}]
        return []

    monkeypatch.setattr(clockify, "_get", fake_get)
    items = list(clockify.sync(None, {}))
    assert seen == ["/user", "/user/user-1/workspaces",
                    "/workspaces/ws-2/user/user-1/time-entries"]
    assert items == []


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More entries than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    entries = [{"id": f"6223{i:04d}", "description": f"Entry {i}",
                "timeInterval": {"start": "2024-05-02T09:00:00Z", "end": "2024-05-02T10:00:00Z",
                                 "duration": "PT1H"}}
               for i in range(clockify.ENTRIES_LIMIT + 5)]

    def fake_get(_c, path, _params=None):
        if path == "/user":
            return {"id": "user-1", "activeWorkspace": "ws-1"}
        return entries

    monkeypatch.setattr(clockify, "_get", fake_get)
    items = list(clockify.sync(None, {}))
    assert len([i for i in items if i.kind == "entry"]) == clockify.ENTRIES_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_key_never_leaks(cf):
    from ops_dashboard import db
    base.connect("clockify", token=TOKEN)
    base.run_sync("clockify")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("clockify"), ensure_ascii=False)
    assert TOKEN not in str(store.get_account("clockify"))
    # Not in a URL either: the secret travels in one header and nowhere else.
    for call in cf["rec"].calls:
        assert TOKEN not in call["url"]
        assert TOKEN not in str(call["body"])
        assert call["auth"] is None
        assert call["headers"]["x-api-key"] == TOKEN


def test_clockify_is_read_only(cf):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("clockify")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("clockify")["has_writes"] is False
    base.connect("clockify", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("clockify", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("clockify")["permission"] == "read"


def test_the_connector_is_in_the_catalog(cf):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("clockify")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#03A9F4"
    assert spec.allowed_hosts == ("api.clockify.me",)
    assert "clockify" in [c.id for c in base.all_connectors()]

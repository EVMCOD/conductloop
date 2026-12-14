"""Shortcut connector (API token): the credential lives only in the keychain
and travels in the ``Shortcut-Token`` header, the connection is tested
against ``/api/v3/member``, the epics and the recent stories become clean
untrusted vault documents, and nothing is ever written to Shortcut. The
credential never leaks. Recorded responses, no network.
"""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, shortcut  # noqa: E402

# Fake credentials: alphanumeric words, long enough to be a token and short
# enough that no secret scanner mistakes them for one.
TOKEN = "shortcutTestTokenNotReal01"
WRONG = "shortcutWrongTokenNotReal02"
NO_SCOPE = "shortcutNoScopeTokenNotReal03"

MEMBER = "https://api.app.shortcut.com/api/v3/member"
EPICS = "https://api.app.shortcut.com/api/v3/epics"
STORIES = "https://api.app.shortcut.com/api/v3/search/stories?query=is%3Astory&page_size=25"


@pytest.fixture
def sc(tmp_path):
    rec = Recorded.load("shortcut/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(shortcut.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'shortcut'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_credential_is_kept_in_the_keychain_only(sc):
    from ops_dashboard import db
    base.connect("shortcut", token=TOKEN)
    assert store.get_account("shortcut")["status"] == "connected"
    assert store.get_account("shortcut")["account_label"] == "Shortcut (Ana Ruiz - Acme Product)"
    assert sc["kc"].items and any(TOKEN in v for v in sc["kc"].items.values())
    assert db.list_connections() == []                 # no plaintext copy in the database
    # The credential goes in the one header Shortcut asks for and nowhere else.
    assert sc["rec"].calls[0]["url"] == MEMBER
    assert sc["rec"].calls[0]["headers"]["shortcut-token"] == TOKEN
    assert sc["rec"].calls[0]["auth"] is None          # not in Authorization either
    assert all(TOKEN not in c["url"] for c in sc["rec"].calls)


def test_the_member_endpoint_is_the_connection_test(sc):
    base.connect("shortcut", token=TOKEN)
    assert [c["url"] for c in sc["rec"].calls] == [MEMBER]
    assert sc["rec"].calls[0]["method"] == "GET"


def test_a_wrong_credential_is_refused_with_a_clear_message(sc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("shortcut", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "shortcut" in str(e.value)
    assert WRONG not in str(e.value)                   # the credential is not echoed back
    assert "shortcutWrongTokenNotReal02" not in str(e.value)
    assert sc["kc"].items == {}                        # a refused credential is not stored
    assert store.get_account("shortcut")["status"] != "connected"
    assert store.get_account("shortcut")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_credential_without_permission_is_refused_with_a_clear_message(sc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("shortcut", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "shortcut" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert "shortcutNoScopeTokenNotReal03" not in str(e.value)
    assert sc["kc"].items == {}
    assert store.get_account("shortcut")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_credential_is_refused(sc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("shortcut", token="")
    assert e.value.code == "bad_token"
    assert sc["kc"].items == {}
    assert _docs(db) == {}


def test_a_credential_that_is_not_a_token_is_refused(sc):
    """A paste the connector cannot read is refused before anything is
    stored, and the paste is not echoed back."""
    from ops_dashboard import db
    for paste in ("abc", "shortcut token with spaces", "shortcut!not!a!token"):
        with pytest.raises(actions.ActionError) as e:
            base.connect("shortcut", token=paste)
        assert e.value.code == "bad_token", paste
        assert paste not in str(e.value)
        assert sc["kc"].items == {}
        assert _docs(db) == {}


def test_sync_ingests_the_epics_and_the_stories(sc):
    from ops_dashboard import db
    base.connect("shortcut", token=TOKEN)
    assert base.run_sync("shortcut") == {"fetched": 5, "inserted_or_updated": 5, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "shortcut/epic/501",
        "shortcut/epic/502",
        "shortcut/story/9001",
        "shortcut/story/9002",
        "shortcut/story/9003",
    }

    title, content, meta = docs["shortcut/epic/501"]
    assert title == "Q3 platform rewrite"
    assert "Shortcut epic: Q3 platform rewrite" in content
    assert "id: 501" in content
    assert "name: Q3 platform rewrite" in content
    assert "description: Rewrite the platform on the new stack." in content
    assert "created: 2024-04-01 09:00 UTC" in content
    assert meta["untrusted"] is True
    assert "shortcut" in meta["tags"] and "epic" in meta["tags"]

    title, content, meta = docs["shortcut/epic/502"]
    assert title == "Billing cleanup"
    assert "id: 502" in content
    assert meta["untrusted"] is True

    title, content, meta = docs["shortcut/story/9001"]
    assert title == "Login fails on Safari"
    assert "Shortcut story: Login fails on Safari" in content
    assert "id: 9001" in content
    assert "description: Users report a blank page after login in Safari 17." in content
    assert "state: In Progress" in content
    assert "estimate: 3" in content
    assert "owner: Ana Ruiz" in content
    assert meta["untrusted"] is True
    assert "shortcut" in meta["tags"] and "story" in meta["tags"]
    assert "in-progress" in meta["tags"] and "ana-ruiz" in meta["tags"]

    title, content, meta = docs["shortcut/story/9002"]
    assert title == "Add the export button to the reports"
    assert "state: Ready for Development" in content
    assert "owner: Leo Martín" in content
    assert meta["untrusted"] is True

    title, content, meta = docs["shortcut/story/9003"]
    assert title == "Copy of the old onboarding"
    assert "state: Done" in content
    assert "completed: 2024-03-20" in content
    assert "owner:" not in content                       # a story without an owner
    assert meta["untrusted"] is True

    # Only those reads were made, and nothing was written upstream.
    assert [c["url"] for c in sc["rec"].calls] == [MEMBER, EPICS, STORIES]
    assert sc["rec"].writes() == []
    # A second sync reads the same five documents again: nothing changed, so
    # nothing is rewritten.
    assert base.run_sync("shortcut")["unchanged"] == 5
    assert set(_docs(db)) == set(docs)


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the cap allows: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    epics = [{"id": 500 + i, "name": f"Epic {i}"} for i in range(shortcut.EPICS_LIMIT + 5)]

    def fake_get(_c, path, _params=None):
        if path == "/epics":
            return epics
        return {"data": [], "next": None}

    monkeypatch.setattr(shortcut, "_get", fake_get)
    items = list(shortcut.sync(None, {}))
    assert len([i for i in items if i.kind == "epic"]) == shortcut.EPICS_LIMIT
    assert items[-1] is base.PARTIAL


def test_a_next_page_of_stories_says_the_sync_is_not_complete(monkeypatch):
    """The search says there is another page: the read did not finish."""
    def fake_get(_c, path, _params=None):
        if path == "/epics":
            return []
        return {"data": [{"id": 9001, "name": "A story"}], "next": "https://api.app.shortcut.com/next"}

    monkeypatch.setattr(shortcut, "_get", fake_get)
    items = list(shortcut.sync(None, {}))
    assert [i.kind for i in items] == ["story", "__partial__"]
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(sc):
    from ops_dashboard import db
    base.connect("shortcut", token=TOKEN)
    base.run_sync("shortcut")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("shortcut"), ensure_ascii=False)
    assert TOKEN not in str(store.get_account("shortcut"))
    # Not in a URL either: the secret travels in one header and nowhere else.
    for call in sc["rec"].calls:
        assert TOKEN not in call["url"]
        assert TOKEN not in str(call["body"])
        assert call["headers"]["shortcut-token"] == TOKEN
        assert call["auth"] is None


def test_shortcut_is_read_only(sc):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("shortcut")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("shortcut")["has_writes"] is False
    base.connect("shortcut", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("shortcut", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("shortcut")["permission"] == "read"


def test_the_connector_is_in_the_catalog(sc):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("shortcut")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#4A154B"
    assert spec.allowed_hosts == ("api.app.shortcut.com",)
    assert "shortcut" in [c.id for c in base.all_connectors()]

"""Kit connector (v4 API key): the key lives only in the keychain and travels
in the ``X-Kit-Api-Key`` header, the connection is tested against
``/v4/account``, the recent broadcasts and the tags become clean untrusted
vault documents, and nothing is ever written to Kit. The key never leaks.
Recorded responses, no network.
"""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, kit  # noqa: E402

# Fake keys: alphanumeric words, long enough to be a key and short enough
# that no secret scanner mistakes them for one.
TOKEN = "kitTestApiKeyNotReal01"
WRONG = "kitWrongApiKeyNotReal02"
NO_SCOPE = "kitNoScopeApiKeyNotReal03"

ACCOUNT = "https://api.kit.com/v4/account"
BROADCASTS = "https://api.kit.com/v4/broadcasts?per_page=25"
TAGS = "https://api.kit.com/v4/tags?per_page=25"


@pytest.fixture
def kt(tmp_path):
    rec = Recorded.load("kit/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(kit.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'kit'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_key_is_kept_in_the_keychain_only(kt):
    from ops_dashboard import db
    base.connect("kit", token=TOKEN)
    assert store.get_account("kit")["status"] == "connected"
    assert store.get_account("kit")["account_label"] == "Kit (Ana Example)"
    assert kt["kc"].items and any(TOKEN in v for v in kt["kc"].items.values())
    assert db.list_connections() == []                    # no plaintext copy in the database
    # The key goes in the X-Kit-Api-Key header and nowhere else.
    assert kt["rec"].calls[0]["url"] == ACCOUNT
    assert kt["rec"].calls[0]["headers"]["x-kit-api-key"] == TOKEN
    assert kt["rec"].calls[0]["auth"] is None             # no Authorization header at all
    assert all(TOKEN not in c["url"] for c in kt["rec"].calls)


def test_the_account_endpoint_is_the_connection_test(kt):
    base.connect("kit", token=TOKEN)
    assert [c["url"] for c in kt["rec"].calls] == [ACCOUNT]
    assert kt["rec"].calls[0]["method"] == "GET"


def test_a_wrong_key_is_refused_with_a_clear_message(kt):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("kit", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "kit" in str(e.value)
    assert WRONG not in str(e.value)                      # the key is not echoed back
    assert kt["kc"].items == {}                           # a refused key is not stored
    assert store.get_account("kit")["status"] != "connected"
    assert store.get_account("kit")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_key_without_permission_is_refused_with_a_clear_message(kt):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("kit", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "kit" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert kt["kc"].items == {}
    assert store.get_account("kit")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_credential_is_refused(kt):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("kit", token="")
    assert e.value.code == "bad_token"
    assert kt["kc"].items == {}
    assert _docs(db) == {}


def test_a_credential_with_spaces_is_refused(kt):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("kit", token="kit key with spaces")
    assert e.value.code == "bad_token"
    assert "kit key with spaces" not in str(e.value)
    assert kt["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_broadcasts_and_the_tags(kt):
    from ops_dashboard import db
    base.connect("kit", token=TOKEN)
    assert base.run_sync("kit") == {"fetched": 6, "inserted_or_updated": 6, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "kit/broadcast/1287415",
        "kit/broadcast/1287416",
        "kit/broadcast/1287417",
        "kit/tag/1053",
        "kit/tag/1054",
        "kit/tag/1055",
    }

    title, content, meta = docs["kit/broadcast/1287415"]
    assert title == "How to plan a launch week"
    assert "Kit broadcast: How to plan a launch week" in content
    assert "id: 1287415" in content
    assert "subject: How to plan a launch week" in content
    assert "description: A five-part guide to a calm launch" in content
    assert "status: sent" in content
    assert "recipients: 1820" in content
    assert "open rate: 42%" in content
    assert "click rate: 8%" in content
    assert "unsubscribed: 3" in content
    assert "sent: 2024-05-02 10:30 UTC" in content
    assert "created: 2024-04-28 09:12 UTC" in content
    assert "<p>" not in content                            # the HTML body is not copied
    assert meta["untrusted"] is True
    assert "kit" in meta["tags"] and "broadcast" in meta["tags"] and "sent" in meta["tags"]
    assert meta["url"] == "https://app.kit.com/broadcasts/1287415"

    title, content, meta = docs["kit/broadcast/1287416"]
    assert title == "May product notes"
    assert "status: scheduled" in content
    assert "sent:" not in content                          # it was not sent yet
    assert "recipients: 0" in content
    assert "open rate: 0%" in content
    assert meta["untrusted"] is True and "scheduled" in meta["tags"]

    title, content, meta = docs["kit/broadcast/1287417"]
    assert title == "The workshop, replayed"
    assert "status: draft" in content
    assert "description:" not in content                   # it has no description
    assert meta["untrusted"] is True and "draft" in meta["tags"]

    title, content, meta = docs["kit/tag/1053"]
    assert title == "Newsletter"
    assert "Kit tag: Newsletter" in content
    assert "id: 1053" in content
    assert "name: Newsletter" in content
    assert "subscribers: 42" in content
    assert meta["untrusted"] is True
    assert "kit" in meta["tags"] and "tag" in meta["tags"]
    assert meta["url"] == "https://app.kit.com/tags/1053"

    title, content, meta = docs["kit/tag/1054"]
    assert title == "Customers"
    assert "subscribers: 7" in content

    title, content, meta = docs["kit/tag/1055"]
    assert title == "Product updates"
    assert "subscribers: 3" in content

    # Only the broadcasts and the tags were asked for, and nothing was
    # written upstream.
    assert [c["url"] for c in kt["rec"].calls] == [ACCOUNT, BROADCASTS, TAGS]
    assert kt["rec"].writes() == []
    # A second sync reads the same six items again. The tags carry no
    # upstream timestamp, so their mtime is the moment of the sync: they are
    # rewritten, the broadcasts are not.
    assert base.run_sync("kit")["fetched"] == 6
    assert set(_docs(db)) == set(docs)


def test_the_key_never_leaks(kt):
    from ops_dashboard import db
    base.connect("kit", token=TOKEN)
    base.run_sync("kit")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("kit"), ensure_ascii=False)
    assert TOKEN not in str(store.get_account("kit"))
    # Not in a URL either: the key travels in one header and nowhere else.
    for call in kt["rec"].calls:
        assert TOKEN not in call["url"]
        assert TOKEN not in str(call["body"])
        assert call["auth"] is None
        assert call["headers"]["x-kit-api-key"] == TOKEN


def test_kit_is_read_only(kt):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("kit")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]      # no write action at all
    assert base.view("kit")["has_writes"] is False
    base.connect("kit", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("kit", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("kit")["permission"] == "read"


def test_the_connector_is_in_the_catalog(kt):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("kit")
    assert spec is not None
    assert spec.description and spec.description_es            # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#4F46E5"
    assert spec.allowed_hosts == ("api.kit.com",)
    assert "kit" in [c.id for c in base.all_connectors()]

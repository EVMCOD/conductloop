"""Raindrop.io connector (API token): the token lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/rest/v1/user``, the most recent bookmarks become clean untrusted
vault documents, and nothing is ever written to Raindrop.io. The token never
leaks. Recorded responses, no network.
"""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, raindrop  # noqa: E402

# Fake tokens: alphanumeric words, long enough to be a token and short enough
# that no secret scanner mistakes them for one.
TOKEN = "raindropTestTokenNotReal01"
WRONG = "raindropWrongTokenNotReal02"
NO_SCOPE = "raindropNoScopeTokenNotReal03"

USER = "https://api.raindrop.io/rest/v1/user"
BOOKMARKS = "https://api.raindrop.io/rest/v1/raindrops/0?perpage=25"


@pytest.fixture
def rd(tmp_path):
    rec = Recorded.load("raindrop/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(raindrop.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'raindrop'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(rd):
    from ops_dashboard import db
    base.connect("raindrop", token=TOKEN)
    assert store.get_account("raindrop")["status"] == "connected"
    assert store.get_account("raindrop")["account_label"] == "Raindrop.io (Ana Ruiz)"
    assert rd["kc"].items and any(TOKEN in v for v in rd["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert rd["rec"].calls[0]["url"] == USER
    assert rd["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in rd["rec"].calls)


def test_the_user_endpoint_is_the_connection_test(rd):
    base.connect("raindrop", token=TOKEN)
    assert [c["url"] for c in rd["rec"].calls] == [USER]
    assert rd["rec"].calls[0]["method"] == "GET"


def test_a_wrong_token_is_refused_with_a_clear_message(rd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("raindrop", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "raindrop" in str(e.value)
    assert WRONG not in str(e.value)                      # the token is not echoed back
    assert rd["kc"].items == {}                           # a refused token is not stored
    assert store.get_account("raindrop")["status"] != "connected"
    assert store.get_account("raindrop")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(rd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("raindrop", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "raindrop" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert rd["kc"].items == {}
    assert store.get_account("raindrop")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(rd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("raindrop", token="")
    assert e.value.code == "bad_token"
    assert rd["kc"].items == {}
    assert _docs(db) == {}


def test_a_token_with_spaces_is_refused(rd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("raindrop", token="raindrop token with spaces")
    assert e.value.code == "bad_token"
    assert "raindrop token with spaces" not in str(e.value)
    assert rd["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_bookmarks(rd):
    from ops_dashboard import db
    base.connect("raindrop", token=TOKEN)
    assert base.run_sync("raindrop") == {"fetched": 4, "inserted_or_updated": 4, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "raindrop/bookmark/rm_9x6mnroom1",
        "raindrop/bookmark/rm_8k2pnroom2",
        "raindrop/bookmark/rm_7d4lnroom3",
        "raindrop/bookmark/rm_6f8bnroom4",
    }

    title, content, meta = docs["raindrop/bookmark/rm_9x6mnroom1"]
    assert title == "Slow software and long roads"
    assert "Raindrop bookmark: Slow software and long roads" in content
    assert "id: rm_9x6mnroom1" in content
    assert "title: Slow software and long roads" in content
    assert "link: https://example.com/blog/slow-software" in content
    assert "excerpt: Why taking the long way round is the only way that lasts." in content
    assert "domain: example.com" in content
    assert "tags: programming, long-term" in content
    assert "created: 2024-05-02 10:30 UTC" in content
    assert meta["untrusted"] is True
    assert "raindrop" in meta["tags"] and "bookmark" in meta["tags"]
    assert "programming" in meta["tags"] and "long-term" in meta["tags"]
    assert meta["url"] == "https://example.com/blog/slow-software"

    title, content, meta = docs["raindrop/bookmark/rm_8k2pnroom2"]
    assert title == "Quiet systems, loud results"
    assert "domain: news.example.org" in content
    assert "created: 2024-04-28 08:05 UTC" in content
    assert "excerpt:" not in content                       # it has no excerpt
    assert "tags:" not in content                          # and no tags
    assert meta["untrusted"] is True

    title, content, meta = docs["raindrop/bookmark/rm_7d4lnroom3"]
    assert title == "The API docs I keep coming back to"
    assert "tags: reference, api, docs" in content
    assert "created: 2024-03-19 16:45 UTC" in content
    assert "api" in meta["tags"]

    title, content, meta = docs["raindrop/bookmark/rm_6f8bnroom4"]
    assert title == "https://example.net/notes"             # it has no title: the link is it
    assert "Raindrop bookmark: https://example.net/notes" in content
    assert "title:" not in content
    assert "excerpt: A bookmark nobody gave a title to." in content
    assert meta["untrusted"] is True

    # Only the bookmarks were asked for, and nothing was written upstream.
    assert [c["url"] for c in rd["rec"].calls] == [USER, BOOKMARKS]
    assert rd["rec"].writes() == []
    # A second sync reads the same four items again: nothing changed, so
    # nothing is rewritten.
    assert base.run_sync("raindrop")["unchanged"] == 4
    assert set(_docs(db)) == set(docs)


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More bookmarks than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    bookmarks = [dict(_id=f"rm_{i:06d}", title=f"Bookmark {i}", link=f"https://example.com/{i}")
                 for i in range(raindrop.BOOKMARKS_LIMIT + 5)]
    monkeypatch.setattr(raindrop, "_get",
                        lambda _c, _path, _params=None: {"items": bookmarks, "count": 500})
    items = list(raindrop.sync(None, {}))
    assert len([i for i in items if i.kind == "bookmark"]) == raindrop.BOOKMARKS_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_token_never_leaks(rd):
    from ops_dashboard import db
    base.connect("raindrop", token=TOKEN)
    base.run_sync("raindrop")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("raindrop"), ensure_ascii=False)
    assert TOKEN not in str(store.get_account("raindrop"))
    # Not in a URL either: the secret travels in one header and nowhere else.
    for call in rd["rec"].calls:
        assert TOKEN not in call["url"]
        assert TOKEN not in str(call["body"])
        assert call["auth"] == f"Bearer {TOKEN}"


def test_raindrop_is_read_only(rd):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("raindrop")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("raindrop")["has_writes"] is False
    base.connect("raindrop", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("raindrop", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("raindrop")["permission"] == "read"


def test_the_connector_is_in_the_catalog(rd):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("raindrop")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "reading" and spec.brand == "#0B6E4F"
    assert spec.allowed_hosts == ("api.raindrop.io",)
    assert "raindrop" in [c.id for c in base.all_connectors()]

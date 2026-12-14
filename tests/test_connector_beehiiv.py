"""Beehiiv connector (API key): the key lives only in the keychain and travels
in the ``Authorization: Bearer`` header, the connection is tested against
``/v2/publications``, the publications and the recent posts of the top
publications become clean untrusted vault documents, and nothing is ever
written to Beehiiv. The key never leaks. Recorded responses, no network.
"""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, beehiiv  # noqa: E402

# Fake keys: alphanumeric words, long enough to be a key and short enough
# that no secret scanner mistakes them for one.
TOKEN = "beehiivTestApiKeyNotReal01"
WRONG = "beehiivWrongKeyNotReal02"
NO_SCOPE = "beehiivNoScopeKeyNotReal03"

PUBLICATIONS = "https://api.beehiiv.com/v2/publications"
POSTS_ALPHA = "https://api.beehiiv.com/v2/publications/pub_alpha_001/posts?limit=15"
POSTS_BETA = "https://api.beehiiv.com/v2/publications/pub_beta_002/posts?limit=15"
POSTS_GAMMA = "https://api.beehiiv.com/v2/publications/pub_gamma_003/posts?limit=15"


@pytest.fixture
def bh(tmp_path):
    rec = Recorded.load("beehiiv/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(beehiiv.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'beehiiv'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_key_is_kept_in_the_keychain_only(bh):
    from ops_dashboard import db
    base.connect("beehiiv", token=TOKEN)
    assert store.get_account("beehiiv")["status"] == "connected"
    assert store.get_account("beehiiv")["account_label"] == "Beehiiv (3 publications)"
    assert bh["kc"].items and any(TOKEN in v for v in bh["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The key goes in one header and nowhere else.
    assert bh["rec"].calls[0]["url"] == PUBLICATIONS
    assert bh["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in bh["rec"].calls)


def test_the_publications_endpoint_is_the_connection_test(bh):
    base.connect("beehiiv", token=TOKEN)
    assert [c["url"] for c in bh["rec"].calls] == [PUBLICATIONS]
    assert bh["rec"].calls[0]["method"] == "GET"


def test_a_wrong_key_is_refused_with_a_clear_message(bh):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("beehiiv", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "beehiiv" in str(e.value)
    assert WRONG not in str(e.value)                      # the key is not echoed back
    assert bh["kc"].items == {}                           # a refused key is not stored
    assert store.get_account("beehiiv")["status"] != "connected"
    assert store.get_account("beehiiv")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_key_without_permission_is_refused_with_a_clear_message(bh):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("beehiiv", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "beehiiv" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert bh["kc"].items == {}
    assert store.get_account("beehiiv")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_key_is_refused(bh):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("beehiiv", token="")
    assert e.value.code == "bad_token"
    assert bh["kc"].items == {}
    assert _docs(db) == {}


def test_a_key_with_spaces_is_refused(bh):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("beehiiv", token="beehiiv key with spaces")
    assert e.value.code == "bad_token"
    assert "beehiiv key with spaces" not in str(e.value)
    assert bh["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_publications_and_the_posts(bh):
    from ops_dashboard import db
    base.connect("beehiiv", token=TOKEN)
    assert base.run_sync("beehiiv") == {"fetched": 9, "inserted_or_updated": 9, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "beehiiv/publication/pub_alpha_001",
        "beehiiv/publication/pub_beta_002",
        "beehiiv/publication/pub_gamma_003",
        "beehiiv/post/post_alpha_001",
        "beehiiv/post/post_alpha_002",
        "beehiiv/post/post_alpha_003",
        "beehiiv/post/post_beta_001",
        "beehiiv/post/post_beta_002",
        "beehiiv/post/post_gamma_001",
    }

    title, content, meta = docs["beehiiv/publication/pub_alpha_001"]
    assert title == "The Weekly Signal"
    assert "Beehiiv publication: The Weekly Signal" in content
    assert "id: pub_alpha_001" in content
    assert "name: The Weekly Signal" in content
    assert "description: Notes on product, growth and quiet systems" in content
    assert "status: active" in content
    assert "subscribers: 4820" in content
    assert "posts: 210" in content
    assert "created: 2023-02-14 09:00 UTC" in content
    assert "updated: 2024-05-08 11:20 UTC" in content
    assert meta["untrusted"] is True
    assert "beehiiv" in meta["tags"] and "publication" in meta["tags"] and "active" in meta["tags"]
    assert meta["url"] == "https://newsletter.beehiiv.com"

    title, content, meta = docs["beehiiv/publication/pub_beta_002"]
    assert title == "Side Notes"
    assert "subscribers: 910" in content
    assert "posts: 44" in content
    assert meta["untrusted"] is True

    title, content, meta = docs["beehiiv/publication/pub_gamma_003"]
    assert title == "Archive Digest"
    assert "status: inactive" in content
    assert "description:" not in content                    # it has no description
    assert meta["untrusted"] is True and "inactive" in meta["tags"]

    title, content, meta = docs["beehiiv/post/post_alpha_001"]
    assert title == "The quiet compounding of newsletters"
    assert "Beehiiv post: The quiet compounding of newsletters" in content
    assert "id: post_alpha_001" in content
    assert "publication: The Weekly Signal" in content
    assert "title: The quiet compounding of newsletters" in content
    assert "subtitle: Why slow growth wins" in content
    assert "status: confirmed" in content
    assert "audience: public" in content
    assert "published: 2024-05-07 14:00 UTC" in content
    assert "views: 5120" in content
    assert "opens: 2480" in content
    assert "clicks: 310" in content
    assert "<p>" not in content                             # the HTML body is not copied
    assert meta["untrusted"] is True
    assert "beehiiv" in meta["tags"] and "post" in meta["tags"] and "confirmed" in meta["tags"]
    assert meta["url"] == "https://newsletter.beehiiv.com/p/post_alpha_001"

    title, content, meta = docs["beehiiv/post/post_alpha_002"]
    assert title == "May product notes"
    assert "views: 4310" in content
    assert "subtitle:" not in content                        # it has no subtitle

    title, content, meta = docs["beehiiv/post/post_alpha_003"]
    assert title == "A draft that never shipped"
    assert "status: draft" in content
    assert "published:" not in content                      # it was never published
    assert "views: 0" in content
    assert meta["untrusted"] is True and "draft" in meta["tags"]

    title, content, meta = docs["beehiiv/post/post_beta_001"]
    assert title == "Side note: pricing"
    assert "publication: Side Notes" in content
    assert "published: 2024-05-02 09:30 UTC" in content

    title, content, meta = docs["beehiiv/post/post_beta_002"]
    assert title == "Side note: hiring"
    assert "audience: premium" in content
    assert "premium" in meta["tags"]

    title, content, meta = docs["beehiiv/post/post_gamma_001"]
    assert title == "The archive, once more"
    assert "publication: Archive Digest" in content
    assert "published: 2024-01-10 12:00 UTC" in content

    # Only the publications and their posts were asked for, and nothing was
    # written upstream.
    assert [c["url"] for c in bh["rec"].calls] == [
        PUBLICATIONS,
        PUBLICATIONS,
        POSTS_ALPHA,
        POSTS_BETA,
        POSTS_GAMMA,
    ]
    assert bh["rec"].writes() == []
    # A second sync reads the same nine items again: nothing changed, so
    # nothing is rewritten.
    assert base.run_sync("beehiiv")["unchanged"] == 9
    assert set(_docs(db)) == set(docs)


def test_the_posts_of_the_biggest_publications_come_first(bh):
    """The publications with the most subscribers get their posts read."""
    from ops_dashboard import db
    base.connect("beehiiv", token=TOKEN)
    base.run_sync("beehiiv")
    with db.db() as conn:
        paths = [r[0] for r in conn.execute(
            "SELECT path FROM documents WHERE source = 'beehiiv' "
            "AND substr(path, 1, 13) = 'beehiiv/post/' ORDER BY rowid").fetchall()]
    assert paths == ["beehiiv/post/post_alpha_001",
                     "beehiiv/post/post_alpha_002",
                     "beehiiv/post/post_alpha_003",
                     "beehiiv/post/post_beta_001",
                     "beehiiv/post/post_beta_002",
                     "beehiiv/post/post_gamma_001"]


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More publications and posts than the caps allow: the read stops at the
    cap and the sync says it did not finish, so nothing is pruned as if the
    set were complete."""
    publications = [dict(id=f"pub{i:04d}", name=f"Publication {i}", subscribers_count=1000 - i)
                    for i in range(beehiiv.PUBLICATIONS_LIMIT + 1)]
    posts = [dict(id=f"post{i:04d}", title=f"Post {i}") for i in range(beehiiv.POSTS_LIMIT + 1)]

    monkeypatch.setattr(beehiiv, "_publications", lambda _c: (publications, True))
    monkeypatch.setattr(beehiiv, "_posts", lambda _c, _p: (posts, True))
    items = list(beehiiv.sync(None, {}))
    assert len([i for i in items if i.kind == "publication"]) == beehiiv.PUBLICATIONS_LIMIT
    assert len([i for i in items if i.kind == "post"]) == beehiiv.POSTS_LIMIT * beehiiv.TOP_PUBLICATIONS
    assert items[-1] is base.PARTIAL


def test_the_key_never_leaks(bh):
    from ops_dashboard import db
    base.connect("beehiiv", token=TOKEN)
    base.run_sync("beehiiv")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("beehiiv"), ensure_ascii=False)
    assert TOKEN not in str(store.get_account("beehiiv"))
    # Not in a URL either: the secret travels in one header and nowhere else.
    for call in bh["rec"].calls:
        assert TOKEN not in call["url"]
        assert TOKEN not in str(call["body"])
        assert call["auth"] == f"Bearer {TOKEN}"


def test_beehiiv_is_read_only(bh):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("beehiiv")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("beehiiv")["has_writes"] is False
    base.connect("beehiiv", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("beehiiv", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("beehiiv")["permission"] == "read"


def test_the_connector_is_in_the_catalog(bh):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("beehiiv")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#F5A623"
    assert spec.allowed_hosts == ("api.beehiiv.com",)
    assert "beehiiv" in [c.id for c in base.all_connectors()]

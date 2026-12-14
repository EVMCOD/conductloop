"""Ghost connector (site domain + Content API key): the credential lives only
in the keychain and travels in the query of the two reads Ghost asks for, the
connection is tested against ``/ghost/api/content/settings/``, the recent
posts become clean untrusted vault documents, and nothing is ever written to
Ghost. The key never leaks. Recorded responses, no network."""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, ghost  # noqa: E402

DOMAIN = "ghost-demo.example.test"
KEY = "ghostTestKeyNotReal01"
WRONG = "ghostWrongKeyNotReal02"
NO_SCOPE = "ghostNoScopeKeyNotReal03"
CREDENTIAL = DOMAIN + "|" + KEY
SETTINGS_PATH = "/ghost/api/content/settings/"
POSTS_PATH = "/ghost/api/content/posts/"
POST_FIELDS = "id,title,slug,url,excerpt,published_at,updated_at"


@pytest.fixture
def gh(tmp_path):
    rec = Recorded.load("ghost/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(ghost.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'ghost'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def _query(url):
    return dict(parse_qsl(urlsplit(url).query))


def _calls(rec):
    return [(urlsplit(c["url"]).path, _query(c["url"])) for c in rec.calls]


def test_the_credential_is_kept_in_the_keychain_only(gh):
    from ops_dashboard import db
    base.connect("ghost", token=CREDENTIAL)
    assert store.get_account("ghost")["status"] == "connected"
    assert store.get_account("ghost")["account_label"] == "Acme Notes (" + DOMAIN + ")"
    assert gh["kc"].items and any(KEY in v for v in gh["kc"].items.values())
    assert db.list_connections() == []                 # no plaintext copy in the database
    # The key travels in the query, the way the Ghost Content API asks for it,
    # and nowhere else: never in a header, never in a body.
    call = gh["rec"].calls[0]
    assert urlsplit(call["url"]).path == SETTINGS_PATH
    assert _query(call["url"])["key"] == KEY
    assert call["auth"] is None                         # never in Authorization
    assert KEY not in json.dumps(call["headers"])
    assert KEY not in str(call["body"])


def test_a_wrong_key_is_refused_with_a_clear_message(gh):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("ghost", token=DOMAIN + "|" + WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "ghost" in str(e.value)
    assert WRONG not in str(e.value)                   # the key is not echoed back
    assert gh["kc"].items == {}                        # a refused key is not stored
    assert store.get_account("ghost")["status"] != "connected"
    assert store.get_account("ghost")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_key_that_may_not_read_is_refused_with_a_clear_message(gh):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("ghost", token=DOMAIN + "|" + NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "ghost" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert gh["kc"].items == {}
    assert store.get_account("ghost")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_credential_the_connector_cannot_read_is_refused(gh):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("ghost", token=KEY)                # no domain in the paste
    assert e.value.code == "bad_token"
    assert KEY not in str(e.value)
    with pytest.raises(actions.ActionError) as e:
        base.connect("ghost", token="not a domain|" + KEY)
    assert e.value.code == "bad_token"                 # not a domain
    assert KEY not in str(e.value)
    with pytest.raises(actions.ActionError) as e:
        base.connect("ghost", token=DOMAIN + "|short")
    assert e.value.code == "bad_token"                 # not the shape of a key
    assert gh["kc"].items == {}
    assert _docs(db) == {}


def test_the_settings_endpoint_is_the_connection_test(gh):
    base.connect("ghost", token=CREDENTIAL)
    assert len(gh["rec"].calls) == 1
    assert urlsplit(gh["rec"].calls[0]["url"]).path == SETTINGS_PATH
    assert _query(gh["rec"].calls[0]["url"])["key"] == KEY


def test_sync_ingests_the_recent_posts(gh):
    from ops_dashboard import db
    base.connect("ghost", token=CREDENTIAL)
    assert base.run_sync("ghost") == dict(fetched=3, inserted_or_updated=3, unchanged=0)
    docs = _docs(db)
    assert sorted(docs) == [
        "ghost/post/6b0f1a2c3d4e5f60718293a4",
        "ghost/post/7c1e2b3a4d5e6f708192a3b4",
        "ghost/post/8d2f3c4b5a6e7f8092a3b4c5",
    ]

    title, content, meta = docs["ghost/post/6b0f1a2c3d4e5f60718293a4"]
    assert title == "Shipping the quiet update"
    assert "Ghost post Shipping the quiet update" in content
    assert "id: 6b0f1a2c3d4e5f60718293a4" in content
    assert "title: Shipping the quiet update" in content
    assert "slug: shipping-the-quiet-update" in content
    assert "published: 2024-05-07" in content
    assert "updated: 2024-05-08" in content
    # The excerpt arrives as HTML; the document holds readable text.
    assert "excerpt: We shipped the update nobody noticed, and that was the point." in content
    assert "<p>" not in content
    assert meta["untrusted"] is True
    assert "ghost" in meta["tags"] and "post" in meta["tags"]
    assert meta["url"] == "https://" + DOMAIN + "/shipping-the-quiet-update/"

    title, content, meta = docs["ghost/post/7c1e2b3a4d5e6f708192a3b4"]
    assert title == "Notes on the second brain"
    assert "excerpt: What a second brain is for, and what it is not." in content
    assert "<strong>" not in content
    assert meta["untrusted"] is True and "post" in meta["tags"]

    title, content, meta = docs["ghost/post/8d2f3c4b5a6e7f8092a3b4c5"]
    assert title == "A note without an excerpt"
    assert "excerpt:" not in content                    # no excerpt: nothing to show
    assert meta["untrusted"] is True

    # Only the two reads were asked for, and nothing was written upstream.
    calls = _calls(gh["rec"])
    settings = [q for (path, q) in calls if path == SETTINGS_PATH]
    assert settings and settings[0]["key"] == KEY
    posts = [q for (path, q) in calls if path == POSTS_PATH]
    assert posts and posts[0]["limit"] == "25"
    assert posts[0]["fields"] == POST_FIELDS
    assert posts[0]["key"] == KEY
    assert gh["rec"].writes() == []
    assert base.run_sync("ghost")["unchanged"] == 3


def test_the_key_never_leaks(gh):
    from ops_dashboard import db
    base.connect("ghost", token=CREDENTIAL)
    base.run_sync("ghost")
    docs = _docs(db)
    assert KEY not in json.dumps(docs, ensure_ascii=False)
    assert KEY not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert KEY not in json.dumps(base.load_state("ghost"), ensure_ascii=False)
    assert KEY not in json.dumps(store.get_account("ghost"), ensure_ascii=False)
    for call in gh["rec"].calls:
        # The key travels in the query of the Ghost reads and nowhere else.
        assert KEY not in json.dumps(call["headers"])
        assert KEY not in str(call["body"])
        assert call["auth"] is None                     # never in Authorization
        assert urlsplit(call["url"]).hostname == DOMAIN  # only the site the user gave


def test_ghost_is_read_only(gh):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("ghost")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("ghost")["has_writes"] is False
    base.connect("ghost", token=CREDENTIAL)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("ghost", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("ghost")["permission"] == "read"


def test_the_connector_is_in_the_catalog(gh):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("ghost")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#15171A"
    assert "ghost" in [c.id for c in base.all_connectors()]

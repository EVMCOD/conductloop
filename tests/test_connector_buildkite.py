"""Buildkite connector (API access token): the token lives only in the
keychain and travels in the ``Authorization`` header, the connection is
tested against ``/v2/user``, the recent builds become clean untrusted vault
documents, and nothing is ever written to Buildkite. The token never leaks.
Recorded responses, no network.
"""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, buildkite  # noqa: E402

# Fake tokens: alphanumeric words, long enough to be a token and short enough
# that no secret scanner mistakes them for one.
TOKEN = "buildkiteTestTokenNotReal01"
WRONG = "buildkiteWrongTokenNotReal02"
NO_SCOPE = "buildkiteNoScopeTokenNotReal03"

USER = "https://api.buildkite.com/v2/user"
BUILDS = "https://api.buildkite.com/v2/builds?per_page=25"


@pytest.fixture
def bk(tmp_path):
    rec = Recorded.load("buildkite/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(buildkite.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'buildkite'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(bk):
    from ops_dashboard import db
    base.connect("buildkite", token=TOKEN)
    assert store.get_account("buildkite")["status"] == "connected"
    assert store.get_account("buildkite")["account_label"] == "Buildkite (Ana Ruiz - ana@example.com)"
    assert bk["kc"].items and any(TOKEN in v for v in bk["kc"].items.values())
    assert db.list_connections() == []                 # no plaintext copy in the database
    # The token goes in the Authorization header and nowhere else.
    assert bk["rec"].calls[0]["url"] == USER
    assert bk["rec"].calls[0]["auth"] == "Bearer " + TOKEN
    assert all(TOKEN not in c["url"] for c in bk["rec"].calls)


def test_the_user_endpoint_is_the_connection_test(bk):
    base.connect("buildkite", token=TOKEN)
    assert [c["url"] for c in bk["rec"].calls] == [USER]
    assert bk["rec"].calls[0]["method"] == "GET"


def test_a_wrong_token_is_refused_with_a_clear_message(bk):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("buildkite", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "buildkite" in str(e.value)
    assert WRONG not in str(e.value)                   # the token is not echoed back
    assert bk["kc"].items == {}                        # a refused token is not stored
    assert store.get_account("buildkite")["status"] != "connected"
    assert store.get_account("buildkite")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(bk):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("buildkite", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "buildkite" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert bk["kc"].items == {}
    assert store.get_account("buildkite")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(bk):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("buildkite", token="")
    assert e.value.code == "bad_token"
    assert bk["kc"].items == {}
    assert _docs(db) == {}


def test_a_token_with_spaces_is_refused(bk):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("buildkite", token="buildkite token with spaces")
    assert e.value.code == "bad_token"
    assert "buildkite token with spaces" not in str(e.value)
    assert bk["kc"].items == {}
    assert _docs(db) == {}


def test_a_paste_that_is_not_a_token_is_refused(bk):
    """A paste the connector cannot read is refused before anything is
    stored, and the paste is not echoed back."""
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("buildkite", token="short")
    assert e.value.code == "bad_token"
    assert "short" not in str(e.value)
    assert bk["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_recent_builds(bk):
    from ops_dashboard import db
    base.connect("buildkite", token=TOKEN)
    assert base.run_sync("buildkite") == {"fetched": 3, "inserted_or_updated": 3, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "buildkite/build/build-acme-101",
        "buildkite/build/build-acme-102",
        "buildkite/build/build-globex-77",
    }

    title, content, meta = docs["buildkite/build/build-acme-101"]
    assert title == "web #101"
    assert "Buildkite build: web #101" in content
    assert "id: build-acme-101" in content
    assert "number: 101" in content
    assert "pipeline: web" in content
    assert "branch: main" in content
    assert "state: passed" in content
    assert "message: Fix the flaky billing test" in content
    assert "commit: abc123def456" in content
    assert "source: webhook" in content
    assert "creator: Ana Ruiz" in content
    assert "created: 2024-05-02 09:00 UTC" in content
    assert "finished: 2024-05-02 09:14 UTC" in content
    assert meta["untrusted"] is True
    assert "buildkite" in meta["tags"] and "build" in meta["tags"]
    assert "passed" in meta["tags"] and "web" in meta["tags"]
    assert meta["url"] == "https://buildkite.com/acme/web/builds/101"

    title, content, meta = docs["buildkite/build/build-acme-102"]
    assert title == "web #102"
    assert "state: failed" in content
    assert "branch: feature/login" in content
    assert "source: api" in content
    assert "failed" in meta["tags"]
    assert meta["untrusted"] is True

    title, content, meta = docs["buildkite/build/build-globex-77"]
    assert title == "data #77"
    assert "pipeline: data" in content
    assert "state: running" in content
    assert "message: Nightly data refresh" in content
    assert "creator: Leo Martín" in content
    assert "finished:" not in content
    assert meta["untrusted"] is True
    assert meta["url"] == "https://buildkite.com/globex/data/builds/77"

    # Only those reads were made, and nothing was written upstream.
    assert [c["url"] for c in bk["rec"].calls] == [USER, BUILDS]
    assert bk["rec"].writes() == []
    # A second sync reads the same three items again: nothing changed, so
    # nothing is rewritten.
    assert base.run_sync("buildkite")["unchanged"] == 3
    assert set(_docs(db)) == set(docs)


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More builds than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    builds = [{"id": f"build-{i}", "number": i, "pipeline": {"name": "web"},
               "state": "passed"} for i in range(buildkite.LIMIT + 5)]

    monkeypatch.setattr(buildkite, "_get", lambda _c, _path, _params=None: builds)
    items = list(buildkite.sync(None, {}))
    assert len([i for i in items if i.kind == "build"]) == buildkite.LIMIT
    assert items[-1] is base.PARTIAL


def test_the_token_never_leaks(bk):
    from ops_dashboard import db
    base.connect("buildkite", token=TOKEN)
    base.run_sync("buildkite")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("buildkite"), ensure_ascii=False)
    assert TOKEN not in str(store.get_account("buildkite"))
    # Not in a URL either: the secret travels in one header and nowhere else.
    for call in bk["rec"].calls:
        assert TOKEN not in call["url"]
        assert TOKEN not in str(call["body"])
        assert call["auth"] == "Bearer " + TOKEN


def test_buildkite_is_read_only(bk):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("buildkite")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("buildkite")["has_writes"] is False
    base.connect("buildkite", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("buildkite", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("buildkite")["permission"] == "read"


def test_the_connector_is_in_the_catalog(bk):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("buildkite")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#14CC80"
    assert spec.allowed_hosts == ("api.buildkite.com",)
    assert "buildkite" in [c.id for c in base.all_connectors()]

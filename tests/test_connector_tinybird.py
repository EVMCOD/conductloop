"""Tinybird connector (API token): the token lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/datasources``, the datasources and the pipes become clean
untrusted vault documents, and nothing is ever written to Tinybird. The
token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, tinybird  # noqa: E402

TOKEN = "tinybirdDummyTokenForTests01"
WRONG = "tinybirdWrongTokenForTests01"
NO_SCOPE = "tinybirdNoScopeTokenForTests01"
DATASOURCE_TOKEN = "tinybirdDatasourceTokenForTests01"


@pytest.fixture
def db_(tmp_path):
    rec = Recorded.load("tinybird/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(tinybird.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'tinybird'").fetchall()
    return dict((r[0], (r[1], r[2], json.loads(r[3]))) for r in rows)


def test_the_token_is_kept_in_the_keychain_only(db_):
    from ops_dashboard import db
    base.connect("tinybird", token=TOKEN)
    assert store.get_account("tinybird")["status"] == "connected"
    assert store.get_account("tinybird")["account_label"] == "Tinybird (2 datasources)"
    assert db_["kc"].items and any(TOKEN in v for v in db_["kc"].items.values())
    assert db.list_connections() == []                  # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert db_["rec"].calls[0]["url"] == "https://api.tinybird.co/v0/datasources"
    assert db_["rec"].calls[0]["auth"] == "Bearer " + TOKEN
    assert all(TOKEN not in c["url"] for c in db_["rec"].calls)


def test_the_datasources_endpoint_is_the_connection_test(db_):
    base.connect("tinybird", token=TOKEN)
    assert [c["url"] for c in db_["rec"].calls] == [
        "https://api.tinybird.co/v0/datasources"]


def test_a_wrong_token_is_refused_with_a_clear_message(db_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("tinybird", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "tinybird" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert db_["kc"].items == {}                         # a refused token is not stored
    assert store.get_account("tinybird")["status"] != "connected"
    assert store.get_account("tinybird")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(db_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("tinybird", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "tinybird" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert db_["kc"].items == {}
    assert store.get_account("tinybird")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(db_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("tinybird", token="this is not a token")
    assert e.value.code == "bad_token"
    assert "this is not a token" not in str(e.value)
    assert db_["kc"].items == {}
    assert db_["rec"].calls == []                        # no request was even made
    assert _docs(db) == {}


def test_an_empty_token_is_refused(db_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("tinybird", token="")
    assert e.value.code == "bad_token"
    assert db_["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_datasources_and_the_pipes(db_):
    from ops_dashboard import db
    base.connect("tinybird", token=TOKEN)
    expected = dict(fetched=4, inserted_or_updated=4, unchanged=0)
    assert base.run_sync("tinybird") == expected
    docs = _docs(db)
    want = [
        "tinybird/datasource/events",
        "tinybird/datasource/page_views",
        "tinybird/pipe/daily_users",
        "tinybird/pipe/top_paths",
    ]
    assert set(docs) == set(want)

    title, content, meta = docs["tinybird/datasource/events"]
    assert title == "events"
    assert "Tinybird datasource events" in content
    assert "name: events" in content
    assert "columns: timestamp (DateTime), user_id (String)" in content
    assert "rows: 128450" in content
    assert "type: versioned" in content
    assert "active: yes" in content
    assert "created at: 2023-03-08 10:00 UTC" in content
    assert "last update: 2024-06-01 09:30 UTC" in content
    assert meta["untrusted"] is True
    assert "tinybird" in meta["tags"] and "datasource" in meta["tags"]

    title, content, _meta = docs["tinybird/datasource/page_views"]
    assert title == "page_views"
    assert "columns: path (String)" in content
    assert "rows: 5120" in content

    title, content, meta = docs["tinybird/pipe/daily_users"]
    assert title == "daily_users"
    assert "Tinybird pipe daily_users" in content
    assert "name: daily_users" in content
    assert "description: Unique users per day" in content
    assert "datasource: events" in content
    assert "type: endpoint" in content
    assert "active: yes" in content
    assert meta["untrusted"] is True
    assert "tinybird" in meta["tags"] and "pipe" in meta["tags"]

    title, content, _meta = docs["tinybird/pipe/top_paths"]
    assert "datasource: page_views" in content
    assert "active: no" in content

    # The token of a datasource is a secret of the provider: it never
    # reaches the vault.
    assert DATASOURCE_TOKEN not in json.dumps(docs, ensure_ascii=False)

    # Only the two resources were asked for, and nothing was written
    # upstream.
    assert [c["url"] for c in db_["rec"].calls] == [
        "https://api.tinybird.co/v0/datasources",
        "https://api.tinybird.co/v0/datasources",
        "https://api.tinybird.co/v0/pipes",
    ]
    assert db_["rec"].writes() == []
    assert base.run_sync("tinybird")["unchanged"] == 4


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        if path == tinybird.DATASOURCES_PATH:
            return [dict(name="ds" + str(i)) for i in range(30)]
        return [dict(name="pipe" + str(i)) for i in range(30)]

    monkeypatch.setattr(tinybird, "_get", fake_get)
    items = list(tinybird.sync(None, dict()))
    assert len([i for i in items if i.kind == "datasource"]) == tinybird.DATASOURCES_LIMIT
    assert len([i for i in items if i.kind == "pipe"]) == tinybird.PIPES_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(db_):
    from ops_dashboard import db
    base.connect("tinybird", token=TOKEN)
    base.run_sync("tinybird")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("tinybird"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in db_["rec"].calls)
    assert all("token=" not in c["url"] for c in db_["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in db_["rec"].calls)
    assert all(c["auth"] == "Bearer " + TOKEN for c in db_["rec"].calls)


def test_tinybird_is_read_only(db_):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("tinybird")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("tinybird")["has_writes"] is False
    base.connect("tinybird", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("tinybird", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("tinybird")["permission"] == "read"


def test_the_connector_is_in_the_catalog(db_):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("tinybird")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work"
    assert "tinybird" in [c.id for c in base.all_connectors()]

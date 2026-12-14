"""Turso connector (API token): the token lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/organizations``, the organizations, groups and databases become
clean untrusted vault documents, and nothing is ever written to Turso. The
token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, turso  # noqa: E402

TOKEN = "tursoDummyTokenForTests01"
WRONG = "tursoWrongTokenForTests01"
NO_SCOPE = "tursoNoScopeTokenForTests01"


@pytest.fixture
def db_(tmp_path):
    rec = Recorded.load("turso/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(turso.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'turso'").fetchall()
    return dict((r[0], (r[1], r[2], json.loads(r[3]))) for r in rows)


def test_the_token_is_kept_in_the_keychain_only(db_):
    from ops_dashboard import db
    base.connect("turso", token=TOKEN)
    assert store.get_account("turso")["status"] == "connected"
    assert store.get_account("turso")["account_label"] == "Turso (Acme)"
    assert db_["kc"].items and any(TOKEN in v for v in db_["kc"].items.values())
    assert db.list_connections() == []                  # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert db_["rec"].calls[0]["url"] == "https://api.turso.tech/v1/organizations"
    assert db_["rec"].calls[0]["auth"] == "Bearer " + TOKEN
    assert all(TOKEN not in c["url"] for c in db_["rec"].calls)


def test_the_organizations_endpoint_is_the_connection_test(db_):
    base.connect("turso", token=TOKEN)
    assert [c["url"] for c in db_["rec"].calls] == [
        "https://api.turso.tech/v1/organizations"]


def test_a_wrong_token_is_refused_with_a_clear_message(db_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("turso", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "turso" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert db_["kc"].items == {}                         # a refused token is not stored
    assert store.get_account("turso")["status"] != "connected"
    assert store.get_account("turso")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(db_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("turso", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "turso" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert db_["kc"].items == {}
    assert store.get_account("turso")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(db_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("turso", token="this is not a token")
    assert e.value.code == "bad_token"
    assert "this is not a token" not in str(e.value)
    assert db_["kc"].items == {}
    assert db_["rec"].calls == []                        # no request was even made
    assert _docs(db) == {}


def test_an_empty_token_is_refused(db_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("turso", token="")
    assert e.value.code == "bad_token"
    assert db_["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_organizations_the_groups_and_the_databases(db_):
    from ops_dashboard import db
    base.connect("turso", token=TOKEN)
    expected = dict(fetched=5, inserted_or_updated=5, unchanged=0)
    assert base.run_sync("turso") == expected
    docs = _docs(db)
    want = [
        "turso/organization/org-001",
        "turso/group/grp-001",
        "turso/group/grp-002",
        "turso/database/db-001",
        "turso/database/db-002",
    ]
    assert set(docs) == set(want)

    title, content, meta = docs["turso/organization/org-001"]
    assert title == "Acme"
    assert "Turso organization Acme" in content
    assert "id: org-001" in content
    assert "name: Acme" in content
    assert "slug: acme" in content
    assert "created at: 2023-01-10 10:00 UTC" in content
    assert meta["untrusted"] is True
    assert "turso" in meta["tags"] and "organization" in meta["tags"]

    title, content, meta = docs["turso/group/grp-001"]
    assert title == "default"
    assert "Turso group default" in content
    assert "id: grp-001" in content
    assert "organization: acme" in content
    assert "database: acme-main" in content
    assert "created at: 2023-01-10 10:05 UTC" in content
    assert "updated at: 2024-04-02 09:30 UTC" in content
    assert meta["untrusted"] is True
    assert "turso" in meta["tags"] and "group" in meta["tags"]

    title, content, _meta = docs["turso/group/grp-002"]
    assert title == "analytics"
    assert "updated at: 2024-05-11 12:45 UTC" in content

    title, content, meta = docs["turso/database/db-001"]
    assert title == "acme-main"
    assert "Turso database acme-main" in content
    assert "id: db-001" in content
    assert "organization: acme" in content
    assert "group: default" in content
    assert "type: libsql" in content
    assert "location: ams" in content
    assert "version: 0.24.0" in content
    assert meta["untrusted"] is True
    assert "turso" in meta["tags"] and "database" in meta["tags"]

    title, content, _meta = docs["turso/database/db-002"]
    assert title == "acme-analytics"
    assert "location: lhr" in content

    # Only the three resources were asked for, and nothing was written
    # upstream.
    assert [c["url"] for c in db_["rec"].calls] == [
        "https://api.turso.tech/v1/organizations",
        "https://api.turso.tech/v1/organizations",
        "https://api.turso.tech/v1/organizations/acme/groups",
        "https://api.turso.tech/v1/organizations/acme/databases",
    ]
    assert db_["rec"].writes() == []
    assert base.run_sync("turso")["unchanged"] == 5


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        if path == turso.ORGANIZATIONS_PATH:
            return [dict(id="org-" + str(i), name="Acme", slug="acme") for i in range(30)]
        if path.endswith("/groups"):
            return [dict(id="grp-" + str(i), name="g" + str(i)) for i in range(30)]
        return [dict(id="db-" + str(i), name="d" + str(i)) for i in range(30)]

    monkeypatch.setattr(turso, "_get", fake_get)
    items = list(turso.sync(None, dict()))
    assert len([i for i in items if i.kind == "organization"]) == turso.ORGANIZATIONS_LIMIT
    # The groups and the databases are capped per organization.
    assert len([i for i in items if i.kind == "group"]) == (
        turso.ORGANIZATIONS_LIMIT * turso.GROUPS_LIMIT)
    assert len([i for i in items if i.kind == "database"]) == (
        turso.ORGANIZATIONS_LIMIT * turso.DATABASES_LIMIT)
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(db_):
    from ops_dashboard import db
    base.connect("turso", token=TOKEN)
    base.run_sync("turso")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("turso"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in db_["rec"].calls)
    assert all("token=" not in c["url"] for c in db_["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in db_["rec"].calls)
    assert all(c["auth"] == "Bearer " + TOKEN for c in db_["rec"].calls)


def test_turso_is_read_only(db_):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("turso")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("turso")["has_writes"] is False
    base.connect("turso", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("turso", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("turso")["permission"] == "read"


def test_the_connector_is_in_the_catalog(db_):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("turso")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work"
    assert "turso" in [c.id for c in base.all_connectors()]

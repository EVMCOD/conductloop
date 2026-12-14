"""Neon connector (API key): the key lives only in the keychain and travels
in the ``Authorization: Bearer`` header, the connection is tested against
``/projects``, the projects and their branches become clean untrusted vault
documents, and nothing is ever written to Neon. The key never leaks.
Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, neon  # noqa: E402

TOKEN = "neonDummyTokenForTests01"
WRONG = "neonWrongTokenForTests01"
NO_SCOPE = "neonNoScopeTokenForTests01"


@pytest.fixture
def db_(tmp_path):
    rec = Recorded.load("neon/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(neon.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'neon'").fetchall()
    return dict((r[0], (r[1], r[2], json.loads(r[3]))) for r in rows)


def test_the_key_is_kept_in_the_keychain_only(db_):
    from ops_dashboard import db
    base.connect("neon", token=TOKEN)
    assert store.get_account("neon")["status"] == "connected"
    assert store.get_account("neon")["account_label"] == "Neon (2 projects)"
    assert db_["kc"].items and any(TOKEN in v for v in db_["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The key goes in one header and nowhere else.
    assert db_["rec"].calls[0]["url"] == "https://console.neon.tech/api/v2/projects"
    assert db_["rec"].calls[0]["auth"] == "Bearer " + TOKEN
    assert all(TOKEN not in c["url"] for c in db_["rec"].calls)


def test_the_projects_endpoint_is_the_connection_test(db_):
    base.connect("neon", token=TOKEN)
    assert [c["url"] for c in db_["rec"].calls] == [
        "https://console.neon.tech/api/v2/projects"]


def test_a_wrong_key_is_refused_with_a_clear_message(db_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("neon", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "neon" in str(e.value)
    assert WRONG not in str(e.value)                      # the key is not echoed back
    assert db_["kc"].items == {}                          # a refused key is not stored
    assert store.get_account("neon")["status"] != "connected"
    assert store.get_account("neon")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_key_without_permission_is_refused_with_a_clear_message(db_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("neon", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "neon" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert db_["kc"].items == {}
    assert store.get_account("neon")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(db_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("neon", token="this is not a key")
    assert e.value.code == "bad_token"
    assert "this is not a key" not in str(e.value)
    assert db_["kc"].items == {}
    assert db_["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_key_is_refused(db_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("neon", token="")
    assert e.value.code == "bad_token"
    assert db_["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_projects_and_their_branches(db_):
    from ops_dashboard import db
    base.connect("neon", token=TOKEN)
    expected = dict(fetched=5, inserted_or_updated=5, unchanged=0)
    assert base.run_sync("neon") == expected
    docs = _docs(db)
    want = [
        "neon/project/prj-001",
        "neon/project/prj-002",
        "neon/branch/br-001",
        "neon/branch/br-002",
        "neon/branch/br-003",
    ]
    assert set(docs) == set(want)

    title, content, meta = docs["neon/project/prj-001"]
    assert title == "Storefront"
    assert "Neon project Storefront" in content
    assert "id: prj-001" in content
    assert "name: Storefront" in content
    assert "plan: pro" in content
    assert "region: aws-us-east-1" in content
    assert "postgres version: 16" in content
    assert "created at: 2023-06-14 09:00 UTC" in content
    assert meta["untrusted"] is True
    assert "neon" in meta["tags"] and "project" in meta["tags"]

    title, content, _meta = docs["neon/project/prj-002"]
    assert title == "Analytics"
    assert "plan: free" in content
    assert "region: aws-eu-west-1" in content

    title, content, meta = docs["neon/branch/br-001"]
    assert title == "main"
    assert "Neon branch main" in content
    assert "id: br-001" in content
    assert "project: prj-001" in content
    assert "state: active" in content
    assert "active: yes" in content
    assert "default branch: yes" in content
    assert "created at: 2023-06-14 09:00 UTC" in content
    assert "last active at: 2024-06-01 07:45 UTC" in content
    assert meta["untrusted"] is True
    assert "neon" in meta["tags"] and "branch" in meta["tags"]

    title, content, _meta = docs["neon/branch/br-002"]
    assert title == "staging"
    assert "active: no" in content
    assert "default branch: no" in content
    assert "last active at: 2024-05-28 18:10 UTC" in content

    title, content, _meta = docs["neon/branch/br-003"]
    assert "project: prj-002" in content

    # Only the projects and their branches were asked for, and nothing was
    # written upstream.
    assert [c["url"] for c in db_["rec"].calls] == [
        "https://console.neon.tech/api/v2/projects",
        "https://console.neon.tech/api/v2/projects",
        "https://console.neon.tech/api/v2/projects/prj-001/branches",
        "https://console.neon.tech/api/v2/projects/prj-002/branches",
    ]
    assert db_["rec"].writes() == []
    assert base.run_sync("neon")["unchanged"] == 5


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        if path == neon.PROJECTS_PATH:
            return [dict(id="prj-" + str(i), name="p" + str(i)) for i in range(30)]
        return [dict(id="br-" + str(i), name="b" + str(i)) for i in range(30)]

    monkeypatch.setattr(neon, "_get", fake_get)
    items = list(neon.sync(None, dict()))
    assert len([i for i in items if i.kind == "project"]) == neon.PROJECTS_LIMIT
    # The branches are capped per project.
    assert len([i for i in items if i.kind == "branch"]) == (
        neon.PROJECTS_LIMIT * neon.BRANCHES_LIMIT)
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(db_):
    from ops_dashboard import db
    base.connect("neon", token=TOKEN)
    base.run_sync("neon")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("neon"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in db_["rec"].calls)
    assert all("token=" not in c["url"] for c in db_["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in db_["rec"].calls)
    assert all(c["auth"] == "Bearer " + TOKEN for c in db_["rec"].calls)


def test_neon_is_read_only(db_):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("neon")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("neon")["has_writes"] is False
    base.connect("neon", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("neon", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("neon")["permission"] == "read"


def test_the_connector_is_in_the_catalog(db_):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("neon")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work"
    assert "neon" in [c.id for c in base.all_connectors()]

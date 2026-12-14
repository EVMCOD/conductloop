"""Attio connector (API token): the token lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/self``, the workspace, its objects and its lists become clean
untrusted vault documents, and nothing is ever written to Attio. The token
never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import attio, base  # noqa: E402

TOKEN = "attioDummyTokenForTests01"
WRONG = "attioWrongTokenForTests01"
NO_SCOPE = "attioNoScopeTokenForTests01"


@pytest.fixture
def at(tmp_path):
    rec = Recorded.load("attio/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(attio.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'attio'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(at):
    from ops_dashboard import db
    base.connect("attio", token=TOKEN)
    assert store.get_account("attio")["status"] == "connected"
    assert store.get_account("attio")["account_label"] == "Attio (Acme CRM)"
    assert at["kc"].items and any(TOKEN in v for v in at["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert at["rec"].calls[0]["url"] == "https://api.attio.com/v2/self"
    assert at["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in at["rec"].calls)


def test_the_workspace_endpoint_is_the_connection_test(at):
    base.connect("attio", token=TOKEN)
    assert [c["url"] for c in at["rec"].calls] == [
        "https://api.attio.com/v2/self"]


def test_a_wrong_token_is_refused_with_a_clear_message(at):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("attio", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "attio" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert at["kc"].items == {}                          # a refused token is not stored
    assert store.get_account("attio")["status"] != "connected"
    assert store.get_account("attio")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(at):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("attio", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "attio" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert at["kc"].items == {}
    assert store.get_account("attio")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(at):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("attio", token="this is not a token")
    assert e.value.code == "bad_token"
    assert "this is not a token" not in str(e.value)
    assert at["kc"].items == {}
    assert at["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_token_is_refused(at):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("attio", token="")
    assert e.value.code == "bad_token"
    assert at["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_workspace_the_objects_and_the_lists(at):
    from ops_dashboard import db
    base.connect("attio", token=TOKEN)
    expected = dict(fetched=5, inserted_or_updated=5, unchanged=0)
    assert base.run_sync("attio") == expected
    docs = _docs(db)
    want = [
        "attio/workspace/ws-001",
        "attio/object/obj-001",
        "attio/object/obj-002",
        "attio/list/list-001",
        "attio/list/list-002",
    ]
    assert set(docs) == set(want)

    title, content, meta = docs["attio/workspace/ws-001"]
    assert title == "Acme CRM"
    assert "Attio workspace Acme CRM" in content
    assert "id: ws-001" in content
    assert "created at: 2023-09-01 08:00 UTC" in content
    assert meta["untrusted"] is True
    assert "attio" in meta["tags"] and "workspace" in meta["tags"]

    title, content, meta = docs["attio/object/obj-001"]
    assert title == "Company"
    assert "Attio object Company" in content
    assert "id: obj-001" in content
    assert "plural: Companies" in content
    assert "api slug: companies" in content
    assert "description: The companies you sell to" in content
    assert "created at: 2023-09-02 10:00 UTC" in content
    assert "updated at: 2024-01-15 09:00 UTC" in content
    assert meta["untrusted"] is True
    assert "attio" in meta["tags"] and "object" in meta["tags"]

    title, content, _meta = docs["attio/object/obj-002"]
    assert title == "Person"
    assert "plural: People" in content
    assert "updated at: 2024-01-16 09:00 UTC" in content

    title, content, meta = docs["attio/list/list-001"]
    assert title == "Enterprise pipeline"
    assert "Attio list Enterprise pipeline" in content
    assert "id: list-001" in content
    assert "parent object: companies" in content
    assert "workspace: ws-001" in content
    assert "created at: 2023-10-01 09:00 UTC" in content
    assert "updated at: 2024-02-05 12:00 UTC" in content
    assert meta["untrusted"] is True
    assert "attio" in meta["tags"] and "list" in meta["tags"]

    title, content, _meta = docs["attio/list/list-002"]
    assert title == "Renewals"
    assert "updated at: 2024-02-06 12:00 UTC" in content

    # Only the three resources were asked for, and nothing was written
    # upstream.
    assert [c["url"] for c in at["rec"].calls] == [
        "https://api.attio.com/v2/self",
        "https://api.attio.com/v2/self",
        "https://api.attio.com/v2/objects",
        "https://api.attio.com/v2/lists",
    ]
    assert at["rec"].writes() == []
    assert base.run_sync("attio")["unchanged"] == 5


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        if path == "/objects":
            return [dict(id=f"o{i}", name=f"Object {i}") for i in range(30)]
        return [dict(id=f"l{i}", name=f"List {i}") for i in range(30)]

    monkeypatch.setattr(attio, "_get", fake_get)
    items = list(attio.sync(None, {}))
    assert len([i for i in items if i.kind == "object"]) == attio.OBJECTS_LIMIT
    assert len([i for i in items if i.kind == "list"]) == attio.LISTS_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(at):
    from ops_dashboard import db
    base.connect("attio", token=TOKEN)
    base.run_sync("attio")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("attio"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in at["rec"].calls)
    assert all("token=" not in c["url"] for c in at["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in at["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in at["rec"].calls)


def test_attio_is_read_only(at):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("attio")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("attio")["has_writes"] is False
    base.connect("attio", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("attio", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("attio")["permission"] == "read"


def test_the_connector_is_in_the_catalog(at):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("attio")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#1E1B4B"
    assert "attio" in [c.id for c in base.all_connectors()]

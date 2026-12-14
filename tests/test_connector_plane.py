"""Plane connector (API key): the key lives only in the keychain and travels
in the ``X-API-Key`` header, the connection is tested against ``/users/me/``,
the profile and the projects of the workspaces become clean untrusted vault
documents, and nothing is ever written to Plane. The key never leaks.
Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, plane  # noqa: E402

TOKEN = "planeDummyTokenForTests01"
WRONG = "planeWrongTokenForTests01"
NO_SCOPE = "planeNoScopeTokenForTests01"


@pytest.fixture
def pl(tmp_path):
    rec = Recorded.load("plane/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(plane.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'plane'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_key_is_kept_in_the_keychain_only(pl):
    from ops_dashboard import db
    base.connect("plane", token=TOKEN)
    assert store.get_account("plane")["status"] == "connected"
    assert store.get_account("plane")["account_label"] == "Plane (Ana Ruiz)"
    assert pl["kc"].items and any(TOKEN in v for v in pl["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The key goes in one header of its own and nowhere else.
    assert pl["rec"].calls[0]["url"] == "https://api.plane.so/api/v1/users/me/"
    assert pl["rec"].calls[0]["headers"]["x-api-key"] == TOKEN
    assert pl["rec"].calls[0]["auth"] is None            # Plane does not want it there
    assert all(TOKEN not in c["url"] for c in pl["rec"].calls)


def test_the_profile_endpoint_is_the_connection_test(pl):
    base.connect("plane", token=TOKEN)
    assert [c["url"] for c in pl["rec"].calls] == [
        "https://api.plane.so/api/v1/users/me/"]


def test_a_wrong_key_is_refused_with_a_clear_message(pl):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("plane", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "plane" in str(e.value)
    assert WRONG not in str(e.value)                     # the key is not echoed back
    assert pl["kc"].items == {}                          # a refused key is not stored
    assert store.get_account("plane")["status"] != "connected"
    assert store.get_account("plane")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_key_without_permission_is_refused_with_a_clear_message(pl):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("plane", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "plane" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert pl["kc"].items == {}
    assert store.get_account("plane")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(pl):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("plane", token="this is not a key")
    assert e.value.code == "bad_token"
    assert "this is not a key" not in str(e.value)
    assert pl["kc"].items == {}
    assert pl["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_key_is_refused(pl):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("plane", token="")
    assert e.value.code == "bad_token"
    assert pl["kc"].items == {}
    assert _docs(db) == {}


def test_the_credential_is_read_by_the_connector_itself():
    """Plane wants the key in a header of its own: the connector parses its
    own paste and never puts the key in an Authorization header."""
    parts = plane.credential(TOKEN)
    assert parts["api_key"] == TOKEN
    with pytest.raises(ValueError):
        plane.credential("")
    with pytest.raises(ValueError):
        plane.credential("a key with spaces")


def test_sync_ingests_the_profile_and_the_projects(pl):
    from ops_dashboard import db
    base.connect("plane", token=TOKEN)
    expected = dict(fetched=3, inserted_or_updated=3, unchanged=0)
    assert base.run_sync("plane") == expected
    docs = _docs(db)
    want = [
        "plane/user/usr-001",
        "plane/project/prj-001",
        "plane/project/prj-002",
    ]
    assert set(docs) == set(want)

    title, content, meta = docs["plane/user/usr-001"]
    assert title == "Ana Ruiz"
    assert "Plane user Ana Ruiz" in content
    assert "id: usr-001" in content
    assert "email: ana@acme.test" in content
    assert "created at: 2023-05-04 09:00 UTC" in content
    assert meta["untrusted"] is True
    assert "plane" in meta["tags"] and "user" in meta["tags"]

    title, content, meta = docs["plane/project/prj-001"]
    assert title == "Website Redesign"
    assert "Plane project Website Redesign" in content
    assert "id: prj-001" in content
    assert "description: The new public site" in content
    assert "state: in-progress" in content
    assert "workspace: Acme Product" in content
    assert "lead: Ana Ruiz" in content
    assert "created at: 2024-01-05 09:00 UTC" in content
    assert "updated at: 2024-02-11 16:20 UTC" in content
    assert meta["untrusted"] is True
    assert "plane" in meta["tags"] and "project" in meta["tags"]

    title, content, _meta = docs["plane/project/prj-002"]
    assert title == "Mobile app v2"
    assert "state: backlog" in content
    assert "updated at: 2024-02-20 08:45 UTC" in content

    # Only the three resources were asked for, and nothing was written
    # upstream.
    assert [c["url"] for c in pl["rec"].calls] == [
        "https://api.plane.so/api/v1/users/me/",
        "https://api.plane.so/api/v1/users/me/",
        "https://api.plane.so/api/v1/workspaces/",
        "https://api.plane.so/api/v1/workspaces/acme/projects/",
    ]
    assert pl["rec"].writes() == []
    assert base.run_sync("plane")["unchanged"] == 3


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        if path == plane.ME_PATH:
            return dict(id="usr-001", display_name="Ana Ruiz")
        if path == plane.WORKSPACES_PATH:
            return [dict(id="ws-001", name="Acme Product", slug="acme")]
        return [dict(id=f"p{i}", name=f"Project {i}") for i in range(30)]

    monkeypatch.setattr(plane, "_get", fake_get)
    items = list(plane.sync(None, {}))
    assert len([i for i in items if i.kind == "user"]) == 1
    assert len([i for i in items if i.kind == "project"]) == plane.PROJECTS_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(pl):
    from ops_dashboard import db
    base.connect("plane", token=TOKEN)
    base.run_sync("plane")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("plane"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in pl["rec"].calls)
    assert all("token=" not in c["url"] for c in pl["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in pl["rec"].calls)
    assert all(c["auth"] is None for c in pl["rec"].calls)
    assert all(c["headers"]["x-api-key"] == TOKEN for c in pl["rec"].calls)


def test_plane_is_read_only(pl):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("plane")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("plane")["has_writes"] is False
    base.connect("plane", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("plane", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("plane")["permission"] == "read"


def test_the_connector_is_in_the_catalog(pl):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("plane")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#3F76FF"
    assert "plane" in [c.id for c in base.all_connectors()]

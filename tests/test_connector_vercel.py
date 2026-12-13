"""Vercel connector (API token): the token lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/v2/user``, the projects and their recent deployments become clean
untrusted vault documents, and nothing is ever written to Vercel. The token
never leaks. Recorded responses, no network."""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, vercel  # noqa: E402

TOKEN = "vercel_TEST_token_not_real"
WRONG = "vercel_WRONG_token_test"
NO_SCOPE = "vercel_NOSCOPE_token_test"


@pytest.fixture
def vc(tmp_path):
    rec = Recorded.load("vercel/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(vercel.CONNECTOR)
        yield env


def _split(url):
    return urlsplit(url)


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'vercel'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(vc):
    from ops_dashboard import db
    base.connect("vercel", token=TOKEN)
    assert store.get_account("vercel")["status"] == "connected"
    assert store.get_account("vercel")["account_label"] == "ana (ana@example.test)"
    assert vc["kc"].items and any(TOKEN in v for v in vc["kc"].items.values())
    assert db.list_connections() == []                      # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert vc["rec"].calls[0]["url"] == "https://api.vercel.com/v2/user"
    assert vc["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in vc["rec"].calls)


def test_the_user_endpoint_is_the_connection_test(vc):
    base.connect("vercel", token=TOKEN)
    assert [c["url"] for c in vc["rec"].calls] == ["https://api.vercel.com/v2/user"]


def test_a_wrong_token_is_refused_with_a_clear_message(vc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("vercel", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "vercel" in str(e.value)
    assert WRONG not in str(e.value)                        # the token is not echoed back
    assert vc["kc"].items == {}                             # a refused token is not stored
    assert store.get_account("vercel")["status"] != "connected"
    assert store.get_account("vercel")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(vc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("vercel", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "vercel" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert vc["kc"].items == {}
    assert store.get_account("vercel")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(vc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("vercel", token="")
    assert e.value.code == "bad_token"
    assert vc["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_projects_and_the_deployments(vc):
    from ops_dashboard import db
    base.connect("vercel", token=TOKEN)
    assert base.run_sync("vercel") == {"fetched": 4, "inserted_or_updated": 4, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "vercel/project/prj_9001",
        "vercel/project/prj_9002",
        "vercel/deployment/dpl_7001",
        "vercel/deployment/dpl_7002",
    }

    title, content, meta = docs["vercel/project/prj_9001"]
    assert title == "acme-dashboard"
    assert "Vercel project prj_9001" in content
    assert "name: acme-dashboard" in content
    assert "framework: nextjs" in content
    assert "created: 2024-05-02 09:15 UTC" in content
    assert meta["untrusted"] is True
    assert "vercel" in meta["tags"] and "project" in meta["tags"]
    assert "nextjs" in meta["tags"]

    title, content, meta = docs["vercel/project/prj_9002"]
    assert title == "docs-site"
    assert "name: docs-site" in content
    assert "framework:" not in content                        # the project has no framework
    assert "created: 2024-04-28 16:45 UTC" in content
    assert meta["untrusted"] is True

    title, content, meta = docs["vercel/deployment/dpl_7001"]
    assert title == "acme-dashboard-4x2k · READY"
    assert "Vercel deployment dpl_7001" in content
    assert "deployment: acme-dashboard-4x2k" in content
    assert "project: acme-dashboard" in content               # the name of the project, not its id
    assert "url: https://acme-dashboard-4x2k.vercel.app" in content
    assert "state: READY" in content
    assert "target: production" in content
    assert "created: 2024-05-02 09:15 UTC" in content
    assert meta["untrusted"] is True
    assert meta["url"] == "https://acme-dashboard-4x2k.vercel.app"
    assert "deployment" in meta["tags"] and "ready" in meta["tags"]

    title, content, meta = docs["vercel/deployment/dpl_7002"]
    assert title == "docs-site-9p3q · ERROR"
    assert "state: ERROR" in content
    assert "target: preview" in content
    assert meta["untrusted"] is True
    assert meta["url"] == "https://docs-site-9p3q.vercel.app"

    # Only the projects and the deployments were asked for, and nothing was
    # written upstream.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in vc["rec"].calls]
    projects = [q for (u, q) in calls if u.path == "/v9/projects"]
    deployments = [q for (u, q) in calls if u.path == "/v6/deployments"]
    assert projects and projects[0]["limit"] == "25"
    assert deployments and deployments[0]["limit"] == "25"
    assert vc["rec"].writes() == []
    assert base.run_sync("vercel")["unchanged"] == 4


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More projects than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    projects = [{"id": f"prj_{i}", "name": f"Project {i}"} for i in range(vercel.LIMIT + 1)]

    def fake_projects(_c):
        return projects, True

    def fake_deployments(_c):
        return [], False

    monkeypatch.setattr(vercel, "_projects", fake_projects)
    monkeypatch.setattr(vercel, "_deployments", fake_deployments)
    items = list(vercel.sync(None, {}))
    assert len([i for i in items if i.kind == "project"]) == vercel.LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(vc):
    from ops_dashboard import db
    base.connect("vercel", token=TOKEN)
    base.run_sync("vercel")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("vercel"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in vc["rec"].calls)
    assert all("token=" not in c["url"] for c in vc["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in vc["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in vc["rec"].calls)


def test_vercel_is_read_only(vc):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("vercel")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("vercel")["has_writes"] is False
    base.connect("vercel", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("vercel", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("vercel")["permission"] == "read"


def test_the_connector_is_in_the_catalog(vc):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("vercel")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#000000"
    assert "vercel" in [c.id for c in base.all_connectors()]

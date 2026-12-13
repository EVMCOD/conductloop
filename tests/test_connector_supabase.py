"""Supabase connector (Management API personal access token): the token lives
only in the keychain and travels in the ``Authorization: Bearer`` header, the
connection is tested against ``/v1/projects``, the projects become clean
untrusted vault documents, and nothing is ever written to Supabase. The token
never leaks. Recorded responses, no network."""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, supabase  # noqa: E402

TOKEN = "sbp_TEST_token_not_real"
WRONG = "sbp_WRONG_token_test"
NO_SCOPE = "sbp_NOSCOPE_token_test"


@pytest.fixture
def sb(tmp_path):
    rec = Recorded.load("supabase/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(supabase.CONNECTOR)
        yield env


def _split(url):
    return urlsplit(url)


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'supabase'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(sb):
    from ops_dashboard import db
    base.connect("supabase", token=TOKEN)
    assert store.get_account("supabase")["status"] == "connected"
    assert store.get_account("supabase")["account_label"] == "Supabase (2 projects)"
    assert sb["kc"].items and any(TOKEN in v for v in sb["kc"].items.values())
    assert db.list_connections() == []                      # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert sb["rec"].calls[0]["url"] == "https://api.supabase.com/v1/projects"
    assert sb["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in sb["rec"].calls)


def test_the_projects_endpoint_is_the_connection_test(sb):
    base.connect("supabase", token=TOKEN)
    assert [c["url"] for c in sb["rec"].calls] == ["https://api.supabase.com/v1/projects"]


def test_a_wrong_token_is_refused_with_a_clear_message(sb):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("supabase", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "supabase" in str(e.value)
    assert WRONG not in str(e.value)                        # the token is not echoed back
    assert sb["kc"].items == {}                             # a refused token is not stored
    assert store.get_account("supabase")["status"] != "connected"
    assert store.get_account("supabase")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(sb):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("supabase", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "supabase" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert sb["kc"].items == {}
    assert store.get_account("supabase")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(sb):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("supabase", token="")
    assert e.value.code == "bad_token"
    assert sb["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_projects(sb):
    from ops_dashboard import db
    base.connect("supabase", token=TOKEN)
    assert base.run_sync("supabase") == {"fetched": 2, "inserted_or_updated": 2, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "supabase/project/pnxbtmnzojbczoapijyi",
        "supabase/project/qrcmbtmnzojbczoapijk",
    }

    title, content, meta = docs["supabase/project/pnxbtmnzojbczoapijyi"]
    assert title == "Acme Dashboard"
    assert "Supabase project pnxbtmnzojbczoapijyi" in content
    assert "project id: pnxbtmnzojbczoapijyi" in content
    assert "name: Acme Dashboard" in content
    assert "organization: org_abcd1234efgh" in content
    assert "region: us-east-1" in content
    assert "status: ACTIVE_HEALTHY" in content
    assert "database host: db.pnxbtmnzojbczoapijyi.supabase.co" in content
    assert "database version: 15.1.1.117" in content
    assert "created: 2024-01-15 12:00 UTC" in content
    assert meta["untrusted"] is True
    assert "supabase" in meta["tags"] and "project" in meta["tags"]
    assert "active-healthy" in meta["tags"]
    assert "us-east-1" in meta["tags"]

    title, content, meta = docs["supabase/project/qrcmbtmnzojbczoapijk"]
    assert title == "Marketing Site"
    assert "region: eu-central-1" in content
    assert "status: ACTIVE_UNHEALTHY" in content
    assert "database version: 15.2.0.123" in content
    assert "created: 2024-03-02 08:30 UTC" in content
    assert meta["untrusted"] is True

    # Only the projects were asked for, and nothing was written upstream.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in sb["rec"].calls]
    assert [u.path for (u, _q) in calls] == ["/v1/projects", "/v1/projects"]
    assert sb["rec"].writes() == []
    assert base.run_sync("supabase")["unchanged"] == 2


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More projects than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    projects = [{"id": f"prj_{i}", "name": f"Project {i}"} for i in range(supabase.LIMIT + 1)]

    def fake_projects(_c):
        return projects, True

    monkeypatch.setattr(supabase, "_projects_page", fake_projects)
    items = list(supabase.sync(None, {}))
    assert len([i for i in items if i.kind == "project"]) == supabase.LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(sb):
    from ops_dashboard import db
    base.connect("supabase", token=TOKEN)
    base.run_sync("supabase")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("supabase"), ensure_ascii=False)
    assert TOKEN not in str(store.get_account("supabase"))
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in sb["rec"].calls)
    assert all("token=" not in c["url"] for c in sb["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in sb["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in sb["rec"].calls)


def test_supabase_is_read_only(sb):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("supabase")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("supabase")["has_writes"] is False
    base.connect("supabase", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("supabase", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("supabase")["permission"] == "read"


def test_the_connector_is_in_the_catalog(sb):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("supabase")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#3ECF8E"
    assert "supabase" in [c.id for c in base.all_connectors()]

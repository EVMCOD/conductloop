"""Railway connector (API token): the token lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested with
the ``me`` query, the projects and their services become clean untrusted vault
documents, and nothing is ever written to Railway. The token never leaks.
Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, railway  # noqa: E402

TOKEN = "railwayTestTokenNotReal01"
WRONG = "railwayWrongTokenNotReal02"
NO_SCOPE = "railwayNoScopeTokenNotReal03"
GQL_ERROR = "railwayGqlErrorTokenNotReal04"

API_URL = "https://backboard.railway.app/graphql/v2"


@pytest.fixture
def rw(tmp_path):
    rec = Recorded.load("railway/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(railway.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'railway'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(rw):
    from ops_dashboard import db
    base.connect("railway", token=TOKEN)
    assert store.get_account("railway")["status"] == "connected"
    assert store.get_account("railway")["account_label"] == "Ana Example (ana@example.test)"
    assert rw["kc"].items and any(TOKEN in v for v in rw["kc"].items.values())
    assert db.list_connections() == []                      # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert rw["rec"].calls[0]["url"] == API_URL
    assert rw["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in rw["rec"].calls)


def test_the_me_query_is_the_connection_test(rw):
    base.connect("railway", token=TOKEN)
    assert [c["url"] for c in rw["rec"].calls] == [API_URL]
    body = rw["rec"].calls[0]["body"]
    assert body["operationName"] == "Me"
    assert "me { id name email }" in body["query"]
    assert "mutation" not in body["query"].lower()


def test_a_wrong_token_is_refused_with_a_clear_message(rw):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("railway", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "railway" in str(e.value)
    assert WRONG not in str(e.value)                        # the token is not echoed back
    assert rw["kc"].items == {}                             # a refused token is not stored
    assert store.get_account("railway")["status"] != "connected"
    assert store.get_account("railway")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(rw):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("railway", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "railway" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert rw["kc"].items == {}
    assert store.get_account("railway")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_graphql_auth_error_is_refused_with_a_clear_message(rw):
    """Railway may answer 200 with a GraphQL error instead of a 401: the
    credential is still refused, and the token is still not echoed back."""
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("railway", token=GQL_ERROR)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "railway" in str(e.value)
    assert GQL_ERROR not in str(e.value)
    assert rw["kc"].items == {}
    assert _docs(db) == {}


def test_an_empty_token_is_refused(rw):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("railway", token="")
    assert e.value.code == "bad_token"
    assert rw["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_projects_and_the_services(rw):
    from ops_dashboard import db
    base.connect("railway", token=TOKEN)
    assert base.run_sync("railway") == {"fetched": 6, "inserted_or_updated": 6, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "railway/project/prj-8f3k2m1p",
        "railway/project/prj-2d4n6q8r",
        "railway/project/prj-3c5d7e9f",
        "railway/service/svc-9w7x5v3t",
        "railway/service/svc-2d4n6q8r",
        "railway/service/svc-5t6y7u8i",
    }

    title, content, meta = docs["railway/project/prj-8f3k2m1p"]
    assert title == "storefront"
    assert "Railway project: storefront" in content
    assert "id: prj-8f3k2m1p" in content
    assert "name: storefront" in content
    assert "description: The shop and its API" in content
    assert "services: 2" in content
    assert "updated: 2024-05-02 09:15 UTC" in content
    assert meta["untrusted"] is True
    assert "railway" in meta["tags"] and "project" in meta["tags"]

    title, content, meta = docs["railway/service/svc-9w7x5v3t"]
    assert title == "web"
    assert "Railway service: web" in content
    assert "id: svc-9w7x5v3t" in content
    assert "name: web" in content
    assert "project: storefront (prj-8f3k2m1p)" in content
    assert meta["untrusted"] is True
    assert "railway" in meta["tags"] and "service" in meta["tags"]

    title, content, meta = docs["railway/project/prj-2d4n6q8r"]
    assert title == "docs-site"
    assert "services: 1" in content
    assert "description:" not in content          # an empty description is not a line

    title, content, meta = docs["railway/project/prj-3c5d7e9f"]
    assert "services: 0" in content

    # Only the projects were asked for, and nothing was written upstream.
    assert [c["url"] for c in rw["rec"].calls] == [API_URL] * 2
    assert rw["rec"].writes() == []
    assert base.run_sync("railway")["unchanged"] == 6


def test_the_sync_sends_only_queries(rw):
    """Read-only means read-only: not a single mutation leaves this
    connector, not even one the provider would refuse."""
    base.connect("railway", token=TOKEN)
    base.run_sync("railway")
    queries = [c["body"]["query"] for c in rw["rec"].calls]
    assert all("mutation" not in q.lower() for q in queries)
    assert any("projects" in q and "services" in q for q in queries)
    assert rw["rec"].writes() == []


def test_the_credential_never_leaks(rw):
    from ops_dashboard import db
    base.connect("railway", token=TOKEN)
    base.run_sync("railway")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("railway"), ensure_ascii=False)
    assert TOKEN not in str(store.get_account("railway"))
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in rw["rec"].calls)
    assert all("token=" not in c["url"] for c in rw["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in rw["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in rw["rec"].calls)


def test_railway_is_read_only(rw):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("railway")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("railway")["has_writes"] is False
    base.connect("railway", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("railway", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("railway")["permission"] == "read"


def test_the_connector_is_in_the_catalog(rw):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("railway")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#0F0F0F"
    assert "railway" in [c.id for c in base.all_connectors()]

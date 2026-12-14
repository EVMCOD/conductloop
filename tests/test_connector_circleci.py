"""CircleCI connector (personal API token): the token lives only in the
keychain and travels in CircleCI's own ``Circle-Token`` header, the connection
is tested against ``/api/v2/me``, the collaborations and the recent pipelines
become clean untrusted vault documents, and nothing is ever written to
CircleCI. The token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, circleci  # noqa: E402

# Fake tokens: alphanumeric words, long enough to be a token and short enough
# that no secret scanner mistakes them for one.
TOKEN = "circleciTestTokenNotReal01"
WRONG = "circleciWrongTokenNotReal02"
NO_SCOPE = "circleciNoScopeTokenNotReal03"

ME = "https://circleci.com/api/v2/me"
COLLABORATIONS = "https://circleci.com/api/v2/me/collaborations"
PIPELINE_ACME = "https://circleci.com/api/v2/pipeline?org-slug=acme"
PIPELINE_GLOBEX = "https://circleci.com/api/v2/pipeline?org-slug=globex"


@pytest.fixture
def cc(tmp_path):
    rec = Recorded.load("circleci/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(circleci.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'circleci'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(cc):
    from ops_dashboard import db
    base.connect("circleci", token=TOKEN)
    assert store.get_account("circleci")["status"] == "connected"
    assert store.get_account("circleci")["account_label"] == "CircleCI (Ana Ruiz)"
    assert cc["kc"].items and any(TOKEN in v for v in cc["kc"].items.values())
    assert db.list_connections() == []                 # no plaintext copy in the database
    # The token goes in CircleCI's own header and nowhere else.
    assert cc["rec"].calls[0]["url"] == ME
    assert cc["rec"].calls[0]["auth"] is None          # never in Authorization
    assert cc["rec"].calls[0]["headers"]["circle-token"] == TOKEN
    assert all(TOKEN not in c["url"] for c in cc["rec"].calls)


def test_the_me_endpoint_is_the_connection_test(cc):
    base.connect("circleci", token=TOKEN)
    assert [c["url"] for c in cc["rec"].calls] == [ME]
    assert cc["rec"].calls[0]["method"] == "GET"


def test_a_wrong_token_is_refused_with_a_clear_message(cc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("circleci", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "circleci" in str(e.value)
    assert WRONG not in str(e.value)                    # the token is not echoed back
    assert cc["kc"].items == {}                         # a refused token is not stored
    assert store.get_account("circleci")["status"] != "connected"
    assert store.get_account("circleci")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(cc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("circleci", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "circleci" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert cc["kc"].items == {}
    assert store.get_account("circleci")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(cc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("circleci", token="")
    assert e.value.code == "bad_token"
    assert cc["kc"].items == {}
    assert _docs(db) == {}


def test_a_token_with_spaces_is_refused(cc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("circleci", token="circleci token with spaces")
    assert e.value.code == "bad_token"
    assert "circleci token with spaces" not in str(e.value)
    assert cc["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_collaborations_and_the_pipelines(cc):
    from ops_dashboard import db
    base.connect("circleci", token=TOKEN)
    assert base.run_sync("circleci") == {"fetched": 5, "inserted_or_updated": 5, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "circleci/collaboration/collab-acme-1",
        "circleci/collaboration/collab-globex-2",
        "circleci/pipeline/pipe-acme-101",
        "circleci/pipeline/pipe-acme-102",
        "circleci/pipeline/pipe-globex-77",
    }

    title, content, meta = docs["circleci/collaboration/collab-acme-1"]
    assert title == "Acme Corp"
    assert "CircleCI collaboration: Acme Corp" in content
    assert "id: collab-acme-1" in content
    assert "name: Acme Corp" in content
    assert "org: acme" in content
    assert "vcs: github" in content
    assert meta["untrusted"] is True
    assert "circleci" in meta["tags"] and "collaboration" in meta["tags"]
    assert "acme" in meta["tags"]

    title, content, meta = docs["circleci/collaboration/collab-globex-2"]
    assert title == "Globex"
    assert "org: globex" in content
    assert meta["untrusted"] is True

    title, content, meta = docs["circleci/pipeline/pipe-acme-101"]
    assert title == "acme/web #101"
    assert "CircleCI pipeline: acme/web #101" in content
    assert "id: pipe-acme-101" in content
    assert "org: acme" in content
    assert "project: acme/web" in content
    assert "number: 101" in content
    assert "state: success" in content
    assert "branch: main" in content
    assert "trigger: webhook" in content
    assert "vcs: github" in content
    assert "created: 2024-05-02 09:00 UTC" in content
    assert "updated: 2024-05-02 09:14 UTC" in content
    assert meta["untrusted"] is True
    assert "circleci" in meta["tags"] and "pipeline" in meta["tags"]
    assert "success" in meta["tags"]
    assert meta["url"] == "https://app.circleci.com/pipelines/acme/web/101"

    title, content, meta = docs["circleci/pipeline/pipe-acme-102"]
    assert title == "acme/web #102"
    assert "state: failed" in content
    assert "branch: feature/login" in content
    assert "trigger: api" in content
    assert "failed" in meta["tags"]

    title, content, meta = docs["circleci/pipeline/pipe-globex-77"]
    assert title == "globex/data #77"
    assert "org: globex" in content
    assert "state: running" in content
    assert "trigger: schedule" in content
    assert meta["untrusted"] is True

    # Only those reads were made, and nothing was written upstream.
    assert [c["url"] for c in cc["rec"].calls] == [ME, COLLABORATIONS, PIPELINE_ACME, PIPELINE_GLOBEX]
    assert cc["rec"].writes() == []
    # A second sync reads the same five items again: nothing changed, so
    # nothing is rewritten.
    assert base.run_sync("circleci")["unchanged"] == 5
    assert set(_docs(db)) == set(docs)


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More collaborations and more pipelines than the caps allow: the read
    stops at the cap and the sync says it did not finish, so nothing is
    pruned as if the set were complete."""
    collaborations = [{"id": f"collab-{i}", "name": f"Org {i}", "org-slug": f"org-{i}"}
                      for i in range(circleci.COLLABORATIONS_LIMIT + 5)]
    pipelines = [{"id": f"pipe-{i}", "number": str(i), "project_slug": "org-0/web",
                  "state": "success"} for i in range(circleci.PIPELINES_LIMIT + 5)]

    def fake_get(_c, path, _params=None):
        if path == "/me/collaborations":
            return {"items": collaborations}
        return {"items": pipelines, "next_page_token": "more"}

    monkeypatch.setattr(circleci, "_get", fake_get)
    items = list(circleci.sync(None, {}))
    assert len([i for i in items if i.kind == "collaboration"]) == circleci.COLLABORATIONS_LIMIT
    assert len([i for i in items if i.kind == "pipeline"]) == circleci.TOP_ORGS * circleci.PIPELINES_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_token_never_leaks(cc):
    from ops_dashboard import db
    base.connect("circleci", token=TOKEN)
    base.run_sync("circleci")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("circleci"), ensure_ascii=False)
    assert TOKEN not in str(store.get_account("circleci"))
    # Not in a URL either: the secret travels in one header and nowhere else.
    for call in cc["rec"].calls:
        assert TOKEN not in call["url"]
        assert TOKEN not in str(call["body"])
        assert call["auth"] is None
        assert call["headers"]["circle-token"] == TOKEN


def test_circleci_is_read_only(cc):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("circleci")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("circleci")["has_writes"] is False
    base.connect("circleci", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("circleci", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("circleci")["permission"] == "read"


def test_the_connector_is_in_the_catalog(cc):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("circleci")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#343434"
    assert spec.allowed_hosts == ("circleci.com",)
    assert "circleci" in [c.id for c in base.all_connectors()]


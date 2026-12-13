"""GitLab connector (personal access token): the token lives only in the
keychain and travels in GitLab's own ``PRIVATE-TOKEN`` header, the connection
is tested against ``/api/v4/user``, the open issues and merge requests become
clean untrusted vault documents, and nothing is ever written to GitLab. The
token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, gitlab  # noqa: E402

TOKEN = "glpat-TEST_gitlab_not_real"
WRONG = "glpat-WRONG_gitlab_test"
NO_SCOPE = "glpat-NOSCOPE_gitlab_test"


@pytest.fixture
def gl(tmp_path):
    rec = Recorded.load("gitlab/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(gitlab.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'gitlab'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def _split(url):
    return urlsplit(url)


def test_the_token_is_kept_in_the_keychain_only(gl):
    from ops_dashboard import db
    base.connect("gitlab", token=TOKEN)
    assert store.get_account("gitlab")["status"] == "connected"
    assert store.get_account("gitlab")["account_label"] == "Ana Example (@anaexample)"
    assert gl["kc"].items and any(TOKEN in v for v in gl["kc"].items.values())
    assert db.list_connections() == []                     # no plaintext copy in the database
    # The token goes in GitLab's own header and nowhere else.
    assert gl["rec"].calls[0]["url"] == "https://gitlab.com/api/v4/user"
    assert gl["rec"].calls[0]["auth"] is None              # never in Authorization
    assert gl["rec"].calls[0]["headers"]["private-token"] == TOKEN
    assert all(TOKEN not in c["url"] for c in gl["rec"].calls)


def test_a_wrong_token_is_refused_with_a_clear_message(gl):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("gitlab", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "gitlab" in str(e.value)
    assert WRONG not in str(e.value)                        # the token is not echoed back
    assert gl["kc"].items == {}                             # a refused token is not stored
    assert store.get_account("gitlab")["status"] != "connected"
    assert store.get_account("gitlab")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(gl):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("gitlab", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "gitlab" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert gl["kc"].items == {}
    assert store.get_account("gitlab")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(gl):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("gitlab", token="")
    assert e.value.code == "bad_token"
    assert gl["kc"].items == {}
    assert _docs(db) == {}


def test_the_user_endpoint_is_the_connection_test(gl):
    base.connect("gitlab", token=TOKEN)
    assert [c["url"] for c in gl["rec"].calls] == [
        "https://gitlab.com/api/v4/user"]


def test_sync_ingests_the_open_issues_and_merge_requests(gl):
    from ops_dashboard import db
    base.connect("gitlab", token=TOKEN)
    assert base.run_sync("gitlab") == {"fetched": 5, "inserted_or_updated": 5, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "gitlab/issue/512001",
        "gitlab/issue/512002",
        "gitlab/merge_request/613001",
        "gitlab/merge_request/613002",
        "gitlab/merge_request/613003",
    }

    title, content, meta = docs["gitlab/issue/512001"]
    assert title == "acme/web#12 · Login fails on Safari"
    assert "GitLab issue acme/web#12: Login fails on Safari" in content
    assert "project: acme/web" in content
    assert "state: opened" in content
    assert "author: Ana Example (@anaexample)" in content
    assert "labels: bug, frontend" in content
    assert "updated: 2024-05-02" in content
    assert ("description: The password form does not submit on Safari 17. "
            "Steps to reproduce are in the ticket.") in content
    assert meta["untrusted"] is True
    assert "gitlab" in meta["tags"] and "issue" in meta["tags"] and "acme-web" in meta["tags"]
    assert meta["url"] == "https://gitlab.com/acme/web/-/issues/12"

    title, content, meta = docs["gitlab/issue/512002"]
    assert title == "acme/ops#34 · Renovación del contrato — Example SL"
    assert "project: acme/ops" in content
    assert "labels:" not in content                          # the issue has no labels
    assert meta["untrusted"] is True

    title, content, meta = docs["gitlab/merge_request/613001"]
    assert title == "acme/web!34 · Ship the new onboarding"
    assert "GitLab merge request acme/web!34: Ship the new onboarding" in content
    assert "project: acme/web" in content
    assert "state: opened" in content
    assert "branches: feat/onboarding → main" in content
    assert "labels: design" in content
    assert meta["untrusted"] is True
    assert "gitlab" in meta["tags"] and "merge-request" in meta["tags"]
    assert meta["url"] == "https://gitlab.com/acme/web/-/merge_requests/34"

    title, content, meta = docs["gitlab/merge_request/613002"]
    assert "project: acme/ops" in content
    assert "branches: fix/checkout-timeouts → main" in content
    assert "labels: incident, urgent" in content
    assert meta["untrusted"] is True

    title, content, meta = docs["gitlab/merge_request/613003"]
    assert "description:" not in content                     # the merge request has no description
    assert meta["untrusted"] is True

    # Only the open issues and merge requests were asked for, and nothing
    # was written upstream.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in gl["rec"].calls]
    issues = [q for (u, q) in calls if u.path == "/api/v4/issues"]
    assert issues and issues[0]["scope"] == "all" and issues[0]["state"] == "opened"
    assert issues[0]["per_page"] == "25"
    merge_requests = [q for (u, q) in calls if u.path == "/api/v4/merge_requests"]
    assert merge_requests and merge_requests[0]["scope"] == "all"
    assert merge_requests[0]["state"] == "opened" and merge_requests[0]["per_page"] == "25"
    assert gl["rec"].writes() == []
    assert base.run_sync("gitlab")["unchanged"] == 5


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More issues than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    issues = [{"id": f"i{i}", "iid": i, "title": f"Issue {i}"}
              for i in range(gitlab.MAX_ISSUES + 1)]
    merge_requests = [{"id": f"m{i}", "iid": i, "title": f"MR {i}"}
                      for i in range(gitlab.MAX_MERGE_REQUESTS + 1)]

    def fake_get(_c, path, params=None):
        return issues if path == "/issues" else merge_requests

    monkeypatch.setattr(gitlab, "_get", fake_get)
    items = list(gitlab.sync(None, {}))
    assert len([i for i in items if i.kind == "issue"]) == gitlab.MAX_ISSUES
    assert len([i for i in items if i.kind == "merge_request"]) == gitlab.MAX_MERGE_REQUESTS
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(gl):
    from ops_dashboard import db
    base.connect("gitlab", token=TOKEN)
    base.run_sync("gitlab")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("gitlab"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in gl["rec"].calls)
    assert all("private_token" not in c["url"] and "token=" not in c["url"]
               for c in gl["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in gl["rec"].calls)
    assert all(c["auth"] is None for c in gl["rec"].calls)
    assert all(c["headers"]["private-token"] == TOKEN for c in gl["rec"].calls)


def test_gitlab_is_read_only(gl):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("gitlab")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("gitlab")["has_writes"] is False
    base.connect("gitlab", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("gitlab", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("gitlab")["permission"] == "read"


def test_the_connector_is_in_the_catalog(gl):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("gitlab")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#FC6D26"
    assert "gitlab" in [c.id for c in base.all_connectors()]

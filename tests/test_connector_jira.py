"""Jira connector (site + email + API token): the credential lives only in
the keychain, the connection is tested against ``/rest/api/3/myself``, the
recent issues become clean untrusted vault documents, and nothing is ever
written to Jira. The credential never leaks. Recorded responses, no network."""
from __future__ import annotations

import base64
import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, jira  # noqa: E402

SITE = "acme.atlassian.net"
EMAIL = "ana@example.test"
TOKEN = "atlassian-token-not-real"
WRONG = "atlassian-token-wrong"
NO_SCOPE = "atlassian-token-no-scope"
CREDENTIAL = f"{SITE}|{EMAIL}:{TOKEN}"
WRONG_CREDENTIAL = f"{SITE}|{EMAIL}:{WRONG}"
NO_SCOPE_CREDENTIAL = f"{SITE}|{EMAIL}:{NO_SCOPE}"
HEADER = "Basic " + base64.b64encode(f"{EMAIL}:{TOKEN}".encode()).decode()


@pytest.fixture
def jr(tmp_path):
    rec = Recorded.load("jira/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(jira.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'jira'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def _split(url):
    return urlsplit(url)


def test_the_credential_is_kept_in_the_keychain_only(jr):
    from ops_dashboard import db
    base.connect("jira", token=CREDENTIAL)
    assert store.get_account("jira")["status"] == "connected"
    assert store.get_account("jira")["account_label"] == "Ana Example (acme.atlassian.net)"
    assert jr["kc"].items and any(CREDENTIAL in v for v in jr["kc"].items.values())
    assert db.list_connections() == []                      # no plaintext copy in the database
    # The credential goes in the Authorization header and nowhere else.
    assert jr["rec"].calls[0]["url"] == "https://acme.atlassian.net/rest/api/3/myself"
    assert jr["rec"].calls[0]["auth"] == HEADER
    assert all(CREDENTIAL not in c["url"] for c in jr["rec"].calls)


def test_a_wrong_credential_is_refused_with_a_clear_message(jr):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("jira", token=WRONG_CREDENTIAL)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "jira" in str(e.value)
    assert WRONG not in str(e.value)                         # the token is not echoed back
    assert jr["kc"].items == {}                              # a refused credential is not stored
    assert store.get_account("jira")["status"] != "connected"
    assert store.get_account("jira")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_account_without_permission_is_refused_with_a_clear_message(jr):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("jira", token=NO_SCOPE_CREDENTIAL)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "jira" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert jr["kc"].items == {}
    assert store.get_account("jira")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_credential_without_a_site_is_refused(jr):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("jira", token=f"{EMAIL}:{TOKEN}")
    assert e.value.code == "bad_token"
    assert TOKEN not in str(e.value)                         # the token is not echoed back
    assert jr["kc"].items == {}
    assert _docs(db) == {}


def test_a_site_that_is_not_jira_cloud_is_refused(jr):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("jira", token=f"notes.example.test|{EMAIL}:{TOKEN}")
    assert e.value.code == "bad_token"
    assert jr["kc"].items == {}
    assert _docs(db) == {}


def test_the_myself_endpoint_is_the_connection_test(jr):
    base.connect("jira", token=CREDENTIAL)
    assert [c["url"] for c in jr["rec"].calls] == [
        "https://acme.atlassian.net/rest/api/3/myself"]


def test_sync_ingests_the_recent_issues(jr):
    from ops_dashboard import db
    base.connect("jira", token=CREDENTIAL)
    assert base.run_sync("jira") == {"fetched": 2, "inserted_or_updated": 2, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {"jira/issue/PROJ-1", "jira/issue/PROJ-2"}

    title, content, meta = docs["jira/issue/PROJ-1"]
    assert title == "PROJ-1 · Login is broken on mobile"
    assert "Jira issue PROJ-1" in content
    assert "summary: Login is broken on mobile" in content
    assert "status: In Progress" in content and "priority: High" in content
    assert "assignee: Ana Example" in content and "updated: 2024-05-01" in content
    assert meta["untrusted"] is True
    assert "jira" in meta["tags"] and "in progress" in meta["tags"] and "high" in meta["tags"]
    assert "bug" in meta["tags"]
    assert meta["url"] == "https://acme.atlassian.net/browse/PROJ-1"

    title, content, meta = docs["jira/issue/PROJ-2"]
    assert title == "PROJ-2 · Renovación del contrato — Example SL"
    assert "status: To Do" in content and "priority: Medium" in content
    assert "updated: 2024-04-28" in content
    assert "assignee:" not in content                         # nobody is assigned to it
    assert meta["untrusted"] is True

    # Only the issues were asked for, and nothing was written upstream.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in jr["rec"].calls]
    searches = [q for (u, q) in calls if u.path == "/rest/api/3/search/jql"]
    assert searches and searches[0]["jql"] == "ORDER BY updated DESC"
    assert searches[0]["maxResults"] == "25"
    assert searches[0]["fields"] == "summary,status,priority,assignee,updated,issuetype"
    assert jr["rec"].writes() == []
    assert base.run_sync("jira")["unchanged"] == 2


def test_the_credential_never_leaks(jr):
    from ops_dashboard import db
    base.connect("jira", token=CREDENTIAL)
    base.run_sync("jira")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert CREDENTIAL not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("jira"), ensure_ascii=False)
    assert all(TOKEN not in c["url"] and TOKEN not in str(c["body"]) for c in jr["rec"].calls)


def test_jira_is_read_only(jr):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("jira")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("jira")["has_writes"] is False
    base.connect("jira", token=CREDENTIAL)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("jira", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("jira")["permission"] == "read"


def test_the_connector_is_in_the_catalog(jr):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("jira")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#1868DB"
    assert "jira" in [c.id for c in base.all_connectors()]

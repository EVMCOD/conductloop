"""Sentry connector (auth token): the token lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/api/0/organizations/``, the unresolved issues become clean
untrusted vault documents, and nothing is ever written to Sentry. The token
never leaks. Recorded responses, no network."""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, sentry  # noqa: E402

TOKEN = "sntrcy_TEST_sentry_not_real"
WRONG = "sntrcy_WRONG_sentry_test"
NO_SCOPE = "sntrcy_NOSCOPE_sentry_test"


@pytest.fixture
def sn(tmp_path):
    rec = Recorded.load("sentry/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(sentry.CONNECTOR)
        yield env


def _split(url):
    return urlsplit(url)


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'sentry'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(sn):
    from ops_dashboard import db
    base.connect("sentry", token=TOKEN)
    assert store.get_account("sentry")["status"] == "connected"
    assert store.get_account("sentry")["account_label"] == "2 organizations (Acme Inc, Example Corp)"
    assert sn["kc"].items and any(TOKEN in v for v in sn["kc"].items.values())
    assert db.list_connections() == []                     # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert sn["rec"].calls[0]["url"] == "https://sentry.io/api/0/organizations/"
    assert sn["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in sn["rec"].calls)


def test_the_organizations_endpoint_is_the_connection_test(sn):
    base.connect("sentry", token=TOKEN)
    assert [c["url"] for c in sn["rec"].calls] == [
        "https://sentry.io/api/0/organizations/"]


def test_a_wrong_token_is_refused_with_a_clear_message(sn):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("sentry", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "sentry" in str(e.value)
    assert WRONG not in str(e.value)                        # the token is not echoed back
    assert sn["kc"].items == {}                             # a refused token is not stored
    assert store.get_account("sentry")["status"] != "connected"
    assert store.get_account("sentry")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(sn):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("sentry", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "sentry" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert sn["kc"].items == {}
    assert store.get_account("sentry")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(sn):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("sentry", token="")
    assert e.value.code == "bad_token"
    assert sn["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_unresolved_issues_of_every_organization(sn):
    from ops_dashboard import db
    base.connect("sentry", token=TOKEN)
    assert base.run_sync("sentry") == {"fetched": 4, "inserted_or_updated": 4, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "sentry/issue/4501",
        "sentry/issue/4502",
        "sentry/issue/7801",
        "sentry/issue/7802",
    }

    title, content, meta = docs["sentry/issue/4501"]
    assert title == "TypeError: undefined is not a function"
    assert "Sentry issue: TypeError: undefined is not a function" in content
    assert "organization: Acme Inc" in content
    assert "project: Web" in content
    assert "culprit: app.js in handleClick" in content
    assert "level: error" in content
    assert "count: 42" in content
    assert "last seen: 2024-05-02 09:15 UTC" in content
    assert "link: https://acme.sentry.io/issues/4501/" in content
    assert meta["untrusted"] is True
    assert "sentry" in meta["tags"] and "issue" in meta["tags"] and "acme" in meta["tags"]
    assert meta["url"] == "https://acme.sentry.io/issues/4501/"

    title, content, meta = docs["sentry/issue/4502"]
    assert title == "ValueError: cannot read property 'id' of undefined"
    assert "organization: Acme Inc" in content
    assert "level: warning" in content
    assert "count: 7" in content                            # the count arrives as a number too
    assert meta["untrusted"] is True

    title, content, meta = docs["sentry/issue/7801"]
    assert "organization: Example Corp" in content
    assert "project: Backend" in content
    assert "culprit: api.py in fetch" in content
    assert meta["untrusted"] is True
    assert meta["url"] == "https://example.sentry.io/issues/7801/"

    title, content, meta = docs["sentry/issue/7802"]
    assert "culprit:" not in content                         # the issue has no culprit
    assert "level: info" in content
    assert meta["untrusted"] is True

    # Only the unresolved issues were asked for, and nothing was written upstream.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in sn["rec"].calls]
    issues = [q for (u, q) in calls if u.path.endswith("/issues/")]
    assert len(issues) == 2
    assert all(q["query"] == "is:unresolved" and q["limit"] == "25" for q in issues)
    assert {u.path for (u, q) in calls if u.path.endswith("/issues/")} == {
        "/api/0/organizations/acme/issues/",
        "/api/0/organizations/example/issues/"}
    assert sn["rec"].writes() == []
    assert base.run_sync("sentry")["unchanged"] == 4


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More issues than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    issues = [{"id": str(i), "title": f"Issue {i}"} for i in range(sentry.LIMIT + 1)]

    def fake_orgs(_c):
        return [{"slug": "acme", "name": "Acme Inc"}], False

    def fake_issues(_c, slug):
        return issues, True

    monkeypatch.setattr(sentry, "_organizations", fake_orgs)
    monkeypatch.setattr(sentry, "_issues", fake_issues)
    items = list(sentry.sync(None, {}))
    assert len([i for i in items if i.kind == "issue"]) == sentry.LIMIT
    assert items[-1] is base.PARTIAL


def test_the_total_read_is_capped(monkeypatch):
    """Many organizations: the walk stops at the total cap and says so."""
    orgs = [{"slug": f"org{i}", "name": f"Org {i}"} for i in range(10)]

    def fake_orgs(_c):
        return orgs, False

    def fake_issues(_c, slug):
        return [{"id": f"{slug}-{i}", "title": f"Issue {i}"} for i in range(sentry.LIMIT)], True

    monkeypatch.setattr(sentry, "_organizations", fake_orgs)
    monkeypatch.setattr(sentry, "_issues", fake_issues)
    items = list(sentry.sync(None, {}))
    assert len([i for i in items if i.kind == "issue"]) == sentry.MAX_ISSUES
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(sn):
    from ops_dashboard import db
    base.connect("sentry", token=TOKEN)
    base.run_sync("sentry")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("sentry"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in sn["rec"].calls)
    assert all("token=" not in c["url"] for c in sn["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in sn["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in sn["rec"].calls)


def test_sentry_is_read_only(sn):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("sentry")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("sentry")["has_writes"] is False
    base.connect("sentry", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("sentry", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("sentry")["permission"] == "read"


def test_the_connector_is_in_the_catalog(sn):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("sentry")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#362D59"
    assert "sentry" in [c.id for c in base.all_connectors()]


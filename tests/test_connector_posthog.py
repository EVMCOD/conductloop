"""PostHog connector (personal API key): the key lives only in the keychain
and travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/api/projects/``, the projects and their insights become clean
untrusted vault documents, and nothing is ever written to PostHog. The key
never leaks. Recorded responses, no network."""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, posthog  # noqa: E402

TOKEN = "phx_TEST_posthog_not_real"
WRONG = "phx_WRONG_posthog_test"
NO_SCOPE = "phx_NOSCOPE_posthog_test"


@pytest.fixture
def ph(tmp_path):
    rec = Recorded.load("posthog/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(posthog.CONNECTOR)
        yield env


def _split(url):
    return urlsplit(url)


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'posthog'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_key_is_kept_in_the_keychain_only(ph):
    from ops_dashboard import db
    base.connect("posthog", token=TOKEN)
    assert store.get_account("posthog")["status"] == "connected"
    assert store.get_account("posthog")["account_label"] == "2 projects (Acme Web, Marketing Site)"
    assert ph["kc"].items and any(TOKEN in v for v in ph["kc"].items.values())
    assert db.list_connections() == []                     # no plaintext copy in the database
    # The key goes in one header and nowhere else.
    assert ph["rec"].calls[0]["url"] == "https://us.posthog.com/api/projects/"
    assert ph["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in ph["rec"].calls)


def test_the_projects_endpoint_is_the_connection_test(ph):
    base.connect("posthog", token=TOKEN)
    assert [c["url"] for c in ph["rec"].calls] == [
        "https://us.posthog.com/api/projects/"]


def test_a_wrong_key_is_refused_with_a_clear_message(ph):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("posthog", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "posthog" in str(e.value)
    assert WRONG not in str(e.value)                        # the key is not echoed back
    assert ph["kc"].items == {}                             # a refused key is not stored
    assert store.get_account("posthog")["status"] != "connected"
    assert store.get_account("posthog")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_key_without_permission_is_refused_with_a_clear_message(ph):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("posthog", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "posthog" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert ph["kc"].items == {}
    assert store.get_account("posthog")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_key_is_refused(ph):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("posthog", token="")
    assert e.value.code == "bad_token"
    assert ph["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_projects_and_their_insights(ph):
    from ops_dashboard import db
    base.connect("posthog", token=TOKEN)
    assert base.run_sync("posthog") == {"fetched": 5, "inserted_or_updated": 5, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "posthog/project/1",
        "posthog/project/2",
        "posthog/insight/101",
        "posthog/insight/102",
        "posthog/insight/201",
    }

    title, content, meta = docs["posthog/project/1"]
    assert title == "Acme Web"
    assert "PostHog project: Acme Web" in content
    assert "organization: Acme Inc" in content
    assert "description: The main web app" in content
    assert "created: 2023-01-04 10:00 UTC" in content
    assert meta["untrusted"] is True
    assert "posthog" in meta["tags"] and "project" in meta["tags"] and "acme-inc" in meta["tags"]

    title, content, meta = docs["posthog/project/2"]
    assert title == "Marketing Site"
    assert "description:" not in content                     # the project has no description
    assert meta["untrusted"] is True

    title, content, meta = docs["posthog/insight/101"]
    assert title == "Weekly active users"
    assert "PostHog insight: Weekly active users" in content
    assert "project: Acme Web" in content
    assert "description: Unique users per week" in content
    assert "last modified: 2024-05-02 09:15 UTC" in content
    assert meta["untrusted"] is True
    assert "posthog" in meta["tags"] and "insight" in meta["tags"] and "acme-web" in meta["tags"]

    title, content, meta = docs["posthog/insight/102"]
    assert title == "Signup funnel"
    assert "description:" not in content                     # the insight has no description
    assert "last modified: 2024-04-30 11:05 UTC" in content
    assert meta["untrusted"] is True

    title, content, meta = docs["posthog/insight/201"]
    assert title == "Pricing page views"
    assert "project: Marketing Site" in content
    assert "description: Views of the pricing page" in content
    assert "last modified: 2024-05-01 18:42 UTC" in content
    assert meta["untrusted"] is True

    # Only the projects and their insights were asked for, and nothing was
    # written upstream.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in ph["rec"].calls]
    insights = [q for (u, q) in calls if u.path.endswith("/insights/")]
    assert len(insights) == 2
    assert all(q["limit"] == "25" for q in insights)
    assert {u.path for (u, q) in calls if u.path.endswith("/insights/")} == {
        "/api/projects/1/insights/", "/api/projects/2/insights/"}
    assert ph["rec"].writes() == []
    assert base.run_sync("posthog")["unchanged"] == 5


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More insights than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    insights = [{"id": str(i), "name": f"Insight {i}"} for i in range(posthog.LIMIT + 1)]

    def fake_projects(_c):
        return [{"id": "1", "name": "Acme Web"}], False

    def fake_insights(_c, project_id):
        return insights, True

    monkeypatch.setattr(posthog, "_projects", fake_projects)
    monkeypatch.setattr(posthog, "_insights", fake_insights)
    items = list(posthog.sync(None, {}))
    assert len([i for i in items if i.kind == "insight"]) == posthog.LIMIT
    assert items[-1] is base.PARTIAL


def test_the_total_read_is_capped(monkeypatch):
    """Many projects: the walk stops at the total cap and says so."""
    projects = [{"id": str(i), "name": f"Project {i}"} for i in range(10)]

    def fake_projects(_c):
        return projects, False

    def fake_insights(_c, project_id):
        return [{"id": f"{project_id}-{i}", "name": f"Insight {i}"}
                for i in range(posthog.LIMIT)], True

    monkeypatch.setattr(posthog, "_projects", fake_projects)
    monkeypatch.setattr(posthog, "_insights", fake_insights)
    items = list(posthog.sync(None, {}))
    assert len([i for i in items if i.kind == "insight"]) == posthog.MAX_INSIGHTS
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(ph):
    from ops_dashboard import db
    base.connect("posthog", token=TOKEN)
    base.run_sync("posthog")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("posthog"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in ph["rec"].calls)
    assert all("token=" not in c["url"] for c in ph["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in ph["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in ph["rec"].calls)


def test_posthog_is_read_only(ph):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("posthog")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("posthog")["has_writes"] is False
    base.connect("posthog", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("posthog", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("posthog")["permission"] == "read"


def test_the_connector_is_in_the_catalog(ph):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("posthog")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#F54E00"
    assert "posthog" in [c.id for c in base.all_connectors()]


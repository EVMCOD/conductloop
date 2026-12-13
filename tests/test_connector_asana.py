"""Asana connector (personal access token): the token lives only in the
keychain and travels in the ``Authorization: Bearer`` header, the connection
is tested against ``/api/1.0/users/me``, the projects and their open tasks
become clean untrusted vault documents, and nothing is ever written to Asana.
The token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import asana, base  # noqa: E402

TOKEN = "asn_TEST_asana_not_real"
WRONG = "asn_WRONG_asana_test"
NO_SCOPE = "asn_NOSCOPE_asana_test"


@pytest.fixture
def as_(tmp_path):
    rec = Recorded.load("asana/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(asana.CONNECTOR)
        yield env


def _split(url):
    return urlsplit(url)


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'asana'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(as_):
    from ops_dashboard import db
    base.connect("asana", token=TOKEN)
    assert store.get_account("asana")["status"] == "connected"
    assert store.get_account("asana")["account_label"] == "Ana Ruiz (ana@acme.test)"
    assert as_["kc"].items and any(TOKEN in v for v in as_["kc"].items.values())
    assert db.list_connections() == []                     # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert as_["rec"].calls[0]["url"] == "https://app.asana.com/api/1.0/users/me"
    assert as_["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in as_["rec"].calls)


def test_the_users_me_endpoint_is_the_connection_test(as_):
    base.connect("asana", token=TOKEN)
    assert [c["url"] for c in as_["rec"].calls] == [
        "https://app.asana.com/api/1.0/users/me"]


def test_a_wrong_token_is_refused_with_a_clear_message(as_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("asana", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "asana" in str(e.value)
    assert WRONG not in str(e.value)                        # the token is not echoed back
    assert as_["kc"].items == {}                            # a refused token is not stored
    assert store.get_account("asana")["status"] != "connected"
    assert store.get_account("asana")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(as_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("asana", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "asana" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert as_["kc"].items == {}
    assert store.get_account("asana")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(as_):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("asana", token="")
    assert e.value.code == "bad_token"
    assert as_["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_projects_and_their_open_tasks(as_):
    from ops_dashboard import db
    base.connect("asana", token=TOKEN)
    assert base.run_sync("asana") == {"fetched": 5, "inserted_or_updated": 5, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "asana/project/1201",
        "asana/project/1202",
        "asana/task/3001",
        "asana/task/3002",
        "asana/task/3004",
    }

    title, content, meta = docs["asana/project/1201"]
    assert title == "Acme Web"
    assert "Asana project: Acme Web" in content
    assert "workspace: Acme Inc" in content
    assert "due: 2024-05-20" in content
    assert "notes: The main web app" in content
    assert "created: 2023-01-04 10:00 UTC" in content
    assert meta["untrusted"] is True
    assert "asana" in meta["tags"] and "project" in meta["tags"] and "acme-inc" in meta["tags"]

    title, content, meta = docs["asana/project/1202"]
    assert title == "Marketing Site"
    assert "notes:" not in content                      # the project has no notes
    assert "due:" not in content                       # the project has no due date
    assert meta["untrusted"] is True

    title, content, meta = docs["asana/task/3001"]
    assert title == "Fix the login page"
    assert "Asana task: Fix the login page" in content
    assert "project: Acme Web" in content
    assert "due: 2024-05-20" in content
    assert "assignee: Ana Ruiz" in content
    assert "notes: The session expires too soon" in content
    assert meta["untrusted"] is True
    assert "asana" in meta["tags"] and "task" in meta["tags"] and "acme-web" in meta["tags"]

    title, content, meta = docs["asana/task/3002"]
    assert title == "Write the launch post"
    assert "assignee:" not in content                  # the task has no assignee
    assert "notes:" not in content                     # the task has no notes
    assert "due:" not in content                       # the task has no due date
    assert meta["untrusted"] is True

    title, content, meta = docs["asana/task/3004"]
    assert title == "Pricing page copy"
    assert "project: Marketing Site" in content
    assert "due: 2024-06-01" in content
    assert "notes: Rewrite the plan table" in content
    assert meta["untrusted"] is True

    # The task that is already done is not ingested: only open tasks are.
    assert "asana/task/3003" not in docs

    # Only the projects and their tasks were asked for, and nothing was
    # written upstream.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in as_["rec"].calls]
    tasks = [q for (u, q) in calls if u.path.endswith("/tasks")]
    assert len(tasks) == 2
    assert all(q["limit"] == "25" for q in tasks)
    assert all(q["opt_fields"] == "name,completed,due_on,notes,assignee.name" for q in tasks)
    assert {u.path for (u, q) in calls if u.path.endswith("/tasks")} == {
        "/api/1.0/projects/1201/tasks", "/api/1.0/projects/1202/tasks"}
    projects = [q for (u, q) in calls if u.path.endswith("/projects")]
    assert len(projects) == 1 and projects[0]["limit"] == "25"
    assert as_["rec"].writes() == []
    assert base.run_sync("asana")["unchanged"] == 5


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More tasks than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    tasks = [{"gid": str(i), "name": f"Task {i}"} for i in range(asana.LIMIT + 1)]

    def fake_projects(_c):
        return [{"gid": "1201", "name": "Acme Web"}], False

    def fake_tasks(_c, project_gid):
        return tasks, True

    monkeypatch.setattr(asana, "_projects", fake_projects)
    monkeypatch.setattr(asana, "_tasks", fake_tasks)
    items = list(asana.sync(None, {}))
    assert len([i for i in items if i.kind == "task"]) == asana.LIMIT
    assert items[-1] is base.PARTIAL


def test_the_total_read_is_capped(monkeypatch):
    """Many projects: the walk stops at the total cap and says so."""
    projects = [{"gid": str(i), "name": f"Project {i}"} for i in range(10)]

    def fake_projects(_c):
        return projects, False

    def fake_tasks(_c, project_gid):
        return [{"gid": f"{project_gid}-{i}", "name": f"Task {i}"}
                for i in range(asana.LIMIT)], True

    monkeypatch.setattr(asana, "_projects", fake_projects)
    monkeypatch.setattr(asana, "_tasks", fake_tasks)
    items = list(asana.sync(None, {}))
    assert len([i for i in items if i.kind == "task"]) == asana.MAX_TASKS
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(as_):
    from ops_dashboard import db
    base.connect("asana", token=TOKEN)
    base.run_sync("asana")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("asana"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in as_["rec"].calls)
    assert all("token=" not in c["url"] for c in as_["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in as_["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in as_["rec"].calls)


def test_asana_is_read_only(as_):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("asana")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("asana")["has_writes"] is False
    base.connect("asana", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("asana", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("asana")["permission"] == "read"


def test_the_connector_is_in_the_catalog(as_):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("asana")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#F06A6A"
    assert "asana" in [c.id for c in base.all_connectors()]

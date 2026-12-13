"""ClickUp connector (personal API token): the token lives only in the
keychain and travels in the ``Authorization`` header (without the word
Bearer, which is how ClickUp wants it), the connection is tested against
``/api/v2/user``, the workspaces and their open tasks become clean untrusted
vault documents, and nothing is ever written to ClickUp. The token never
leaks. Recorded responses, no network."""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, clickup  # noqa: E402

TOKEN = "pk_10000000_TEST_clickup_not_real"
WRONG = "pk_10000000_WRONG_clickup_test"
NO_SCOPE = "pk_10000000_NOSCOPE_clickup_test"


@pytest.fixture
def cu(tmp_path):
    rec = Recorded.load("clickup/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(clickup.CONNECTOR)
        yield env


def _split(url):
    return urlsplit(url)


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'clickup'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(cu):
    from ops_dashboard import db
    base.connect("clickup", token=TOKEN)
    assert store.get_account("clickup")["status"] == "connected"
    assert store.get_account("clickup")["account_label"] == "ana (ana@acme.test)"
    assert cu["kc"].items and any(TOKEN in v for v in cu["kc"].items.values())
    assert db.list_connections() == []                     # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert cu["rec"].calls[0]["url"] == "https://api.clickup.com/api/v2/user"
    assert cu["rec"].calls[0]["auth"] == TOKEN             # ClickUp wants no "Bearer"
    assert all(TOKEN not in c["url"] for c in cu["rec"].calls)


def test_the_user_endpoint_is_the_connection_test(cu):
    base.connect("clickup", token=TOKEN)
    assert [c["url"] for c in cu["rec"].calls] == [
        "https://api.clickup.com/api/v2/user"]


def test_a_wrong_token_is_refused_with_a_clear_message(cu):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("clickup", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "clickup" in str(e.value)
    assert WRONG not in str(e.value)                        # the token is not echoed back
    assert cu["kc"].items == {}                             # a refused token is not stored
    assert store.get_account("clickup")["status"] != "connected"
    assert store.get_account("clickup")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(cu):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("clickup", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "clickup" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert cu["kc"].items == {}
    assert store.get_account("clickup")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(cu):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("clickup", token="")
    assert e.value.code == "bad_token"
    assert cu["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_workspaces_and_their_open_tasks(cu):
    from ops_dashboard import db
    base.connect("clickup", token=TOKEN)
    assert base.run_sync("clickup") == {"fetched": 5, "inserted_or_updated": 5, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "clickup/workspace/901",
        "clickup/workspace/902",
        "clickup/task/t501",
        "clickup/task/t502",
        "clickup/task/t601",
    }

    title, content, meta = docs["clickup/workspace/901"]
    assert title == "Acme Inc"
    assert "ClickUp workspace: Acme Inc" in content
    assert meta["untrusted"] is True
    assert "clickup" in meta["tags"] and "workspace" in meta["tags"]

    title, content, meta = docs["clickup/task/t501"]
    assert title == "Ship the landing page"
    assert "ClickUp task: Ship the landing page" in content
    assert "workspace: Acme Inc" in content
    assert "status: in progress" in content
    assert "priority: high" in content
    assert "due: 2024-05-02 10:40 UTC" in content
    assert "link: https://app.clickup.com/t/t501" in content
    assert meta["untrusted"] is True
    assert "clickup" in meta["tags"] and "task" in meta["tags"] and "acme-inc" in meta["tags"]

    title, content, meta = docs["clickup/task/t502"]
    assert title == "Write the release notes"
    assert "status: open" in content
    assert "priority: normal" in content
    assert "due:" not in content                            # the task has no due date
    assert meta["untrusted"] is True

    title, content, meta = docs["clickup/task/t601"]
    assert title == "Plan the campaign"
    assert "workspace: Marketing Site" in content
    assert "priority: low" in content
    assert "due: 2024-06-01 13:20 UTC" in content
    assert meta["untrusted"] is True

    # The closed task is history, not something to work on: it is not read.
    assert "clickup/task/t503" not in docs

    # Only the workspaces and their tasks were asked for, and nothing was
    # written upstream.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in cu["rec"].calls]
    tasks = [q for (u, q) in calls if u.path.endswith("/task")]
    assert len(tasks) == 2
    assert all(q["page"] == "0" for q in tasks)
    assert {u.path for (u, q) in calls if u.path.endswith("/task")} == {
        "/api/v2/team/901/task", "/api/v2/team/902/task"}
    assert cu["rec"].writes() == []
    assert base.run_sync("clickup")["unchanged"] == 5


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More tasks than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    tasks = [{"id": str(i), "name": f"Task {i}",
              "status": {"status": "open", "type": "open"},
              "priority": {"priority": "high"},
              "due_date": None, "url": "https://app.clickup.com/t/x"}
             for i in range(clickup.LIMIT + 1)]

    def fake_workspaces(_c):
        return [{"id": "901", "name": "Acme Inc"}], False

    def fake_tasks(_c, team_id):
        return tasks, True

    monkeypatch.setattr(clickup, "_workspaces", fake_workspaces)
    monkeypatch.setattr(clickup, "_open_tasks", fake_tasks)
    items = list(clickup.sync(None, {}))
    assert len([i for i in items if i.kind == "task"]) == clickup.LIMIT
    assert items[-1] is base.PARTIAL


def test_the_total_read_is_capped(monkeypatch):
    """Many workspaces: the walk stops at the total cap and says so."""
    workspaces = [{"id": str(i), "name": f"Workspace {i}"} for i in range(10)]

    def fake_workspaces(_c):
        return workspaces, False

    def fake_tasks(_c, team_id):
        return [{"id": f"{team_id}-{i}", "name": f"Task {i}",
                 "status": {"status": "open", "type": "open"},
                 "priority": None, "due_date": None,
                 "url": "https://app.clickup.com/t/x"} for i in range(clickup.LIMIT)], True

    monkeypatch.setattr(clickup, "_workspaces", fake_workspaces)
    monkeypatch.setattr(clickup, "_open_tasks", fake_tasks)
    items = list(clickup.sync(None, {}))
    assert len([i for i in items if i.kind == "task"]) == clickup.MAX_TASKS
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(cu):
    from ops_dashboard import db
    base.connect("clickup", token=TOKEN)
    base.run_sync("clickup")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("clickup"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in cu["rec"].calls)
    assert all("token=" not in c["url"] for c in cu["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in cu["rec"].calls)
    assert all(c["auth"] == TOKEN for c in cu["rec"].calls)


def test_clickup_is_read_only(cu):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("clickup")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("clickup")["has_writes"] is False
    base.connect("clickup", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("clickup", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("clickup")["permission"] == "read"


def test_the_connector_is_in_the_catalog(cu):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("clickup")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#7B68EE"
    assert "clickup" in [c.id for c in base.all_connectors()]


"""LaunchDarkly connector (personal access token): the token lives only in
the keychain and travels alone in the ``Authorization`` header, the
connection is tested against ``/api/v2/projects``, the projects and their
feature flags become clean untrusted vault documents, and nothing is ever
written to LaunchDarkly. The token never leaks. Recorded responses, no
network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, launchdarkly  # noqa: E402

TOKEN = "launchdarklyDummyTokenForTests01"
WRONG = "launchdarklyWrongTokenForTests01"
NO_SCOPE = "launchdarklyNoScopeTokenForTests01"


@pytest.fixture
def ld(tmp_path):
    rec = Recorded.load("launchdarkly/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(launchdarkly.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'launchdarkly'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(ld):
    from ops_dashboard import db
    base.connect("launchdarkly", token=TOKEN)
    assert store.get_account("launchdarkly")["status"] == "connected"
    assert store.get_account("launchdarkly")["account_label"] == "LaunchDarkly (2 projects)"
    assert ld["kc"].items and any(TOKEN in v for v in ld["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The token goes in one header and nowhere else, and LaunchDarkly wants
    # it alone: no "Bearer" in front of it.
    assert ld["rec"].calls[0]["url"] == "https://app.launchdarkly.com/api/v2/projects"
    assert ld["rec"].calls[0]["auth"] == TOKEN
    assert all(TOKEN not in c["url"] for c in ld["rec"].calls)


def test_the_projects_endpoint_is_the_connection_test(ld):
    base.connect("launchdarkly", token=TOKEN)
    assert [c["url"] for c in ld["rec"].calls] == [
        "https://app.launchdarkly.com/api/v2/projects"]


def test_a_wrong_token_is_refused_with_a_clear_message(ld):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("launchdarkly", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "launchdarkly" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert ld["kc"].items == {}                          # a refused token is not stored
    assert store.get_account("launchdarkly")["status"] != "connected"
    assert store.get_account("launchdarkly")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(ld):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("launchdarkly", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "launchdarkly" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert ld["kc"].items == {}
    assert store.get_account("launchdarkly")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(ld):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("launchdarkly", token="this is not a token")
    assert e.value.code == "bad_token"
    assert "this is not a token" not in str(e.value)
    assert ld["kc"].items == {}
    assert ld["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_token_is_refused(ld):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("launchdarkly", token="")
    assert e.value.code == "bad_token"
    assert ld["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_projects_and_their_feature_flags(ld):
    from ops_dashboard import db
    base.connect("launchdarkly", token=TOKEN)
    assert base.run_sync("launchdarkly") == {"fetched": 5, "inserted_or_updated": 5, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "launchdarkly/project/default",
        "launchdarkly/project/marketing",
        "launchdarkly/flag/default_new-checkout",
        "launchdarkly/flag/default_dark-mode",
        "launchdarkly/flag/marketing_marketing-banner",
    }

    title, content, meta = docs["launchdarkly/project/default"]
    assert title == "Default project"
    assert "LaunchDarkly project default" in content
    assert "key: default" in content
    assert "name: Default project" in content
    assert meta["untrusted"] is True
    assert "launchdarkly" in meta["tags"] and "project" in meta["tags"]

    _title, content, _meta = docs["launchdarkly/project/marketing"]
    assert "key: marketing" in content
    assert "name: Marketing site" in content

    title, content, meta = docs["launchdarkly/flag/default_new-checkout"]
    assert title == "New checkout"
    assert "LaunchDarkly flag new-checkout" in content
    assert "key: new-checkout" in content
    assert "name: New checkout" in content
    assert "project: default" in content
    assert "kind: boolean" in content
    assert "description: The new checkout flow" in content
    assert "tags: checkout" in content
    assert "archived: no" in content
    assert "created at: 2021-09-14 12:20 UTC" in content
    assert "last modified at: 2024-02-04 09:20 UTC" in content
    assert meta["untrusted"] is True
    assert "launchdarkly" in meta["tags"] and "flag" in meta["tags"]

    _title, content, _meta = docs["launchdarkly/flag/default_dark-mode"]
    assert "kind: multivariate" in content
    assert "archived: yes" in content

    _title, content, _meta = docs["launchdarkly/flag/marketing_marketing-banner"]
    assert "project: marketing" in content
    assert "description: The banner of the home page" in content

    # Only the projects and their flags were asked for, and nothing was
    # written upstream.
    assert [c["url"] for c in ld["rec"].calls] == [
        "https://app.launchdarkly.com/api/v2/projects",
        "https://app.launchdarkly.com/api/v2/projects",
        "https://app.launchdarkly.com/api/v2/flags/default",
        "https://app.launchdarkly.com/api/v2/flags/marketing",
    ]
    assert ld["rec"].writes() == []
    assert base.run_sync("launchdarkly")["unchanged"] == 5


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        if path == "/projects":
            return {"items": [{"key": str(i), "name": f"Project {i}"} for i in range(30)]}
        return {"items": [{"key": f"flag{i}", "name": f"Flag {i}"} for i in range(30)]}

    monkeypatch.setattr(launchdarkly, "_get", fake_get)
    items = list(launchdarkly.sync(None, {}))
    assert len([i for i in items if i.kind == "project"]) == launchdarkly.PROJECTS_LIMIT
    assert len([i for i in items if i.kind == "flag"]) == launchdarkly.FLAGS_LIMIT ** 2
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(ld):
    from ops_dashboard import db
    base.connect("launchdarkly", token=TOKEN)
    base.run_sync("launchdarkly")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("launchdarkly"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in ld["rec"].calls)
    assert all("token=" not in c["url"] for c in ld["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in ld["rec"].calls)
    assert all(c["auth"] == TOKEN for c in ld["rec"].calls)


def test_launchdarkly_is_read_only(ld):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("launchdarkly")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("launchdarkly")["has_writes"] is False
    base.connect("launchdarkly", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("launchdarkly", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("launchdarkly")["permission"] == "read"


def test_the_connector_is_in_the_catalog(ld):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("launchdarkly")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#3D3D3D"
    assert "launchdarkly" in [c.id for c in base.all_connectors()]

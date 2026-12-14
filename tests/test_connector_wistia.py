"""Wistia connector (API token): the token lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/account.json``, the account, its projects and its videos become
clean untrusted vault documents, and nothing is ever written to Wistia. The
token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, wistia  # noqa: E402

TOKEN = "wistiaDummyTokenForTests01"
WRONG = "wistiaWrongTokenForTests01"
NO_SCOPE = "wistiaNoScopeTokenForTests01"


@pytest.fixture
def wi(tmp_path):
    rec = Recorded.load("wistia/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(wistia.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'wistia'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(wi):
    from ops_dashboard import db
    base.connect("wistia", token=TOKEN)
    assert store.get_account("wistia")["status"] == "connected"
    assert store.get_account("wistia")["account_label"] == "Wistia (Acme Media)"
    assert wi["kc"].items and any(TOKEN in v for v in wi["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert wi["rec"].calls[0]["url"] == "https://api.wistia.com/v1/account.json"
    assert wi["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in wi["rec"].calls)


def test_the_account_endpoint_is_the_connection_test(wi):
    base.connect("wistia", token=TOKEN)
    assert [c["url"] for c in wi["rec"].calls] == [
        "https://api.wistia.com/v1/account.json"]


def test_a_wrong_token_is_refused_with_a_clear_message(wi):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("wistia", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "wistia" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert wi["kc"].items == {}                          # a refused token is not stored
    assert store.get_account("wistia")["status"] != "connected"
    assert store.get_account("wistia")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(wi):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("wistia", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "wistia" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert wi["kc"].items == {}
    assert store.get_account("wistia")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(wi):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("wistia", token="this is not a token")
    assert e.value.code == "bad_token"
    assert "this is not a token" not in str(e.value)
    assert wi["kc"].items == {}
    assert wi["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_token_is_refused(wi):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("wistia", token="")
    assert e.value.code == "bad_token"
    assert wi["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_account_the_projects_and_the_medias(wi):
    from ops_dashboard import db
    base.connect("wistia", token=TOKEN)
    expected = dict(fetched=6, inserted_or_updated=6, unchanged=0)
    assert base.run_sync("wistia") == expected
    docs = _docs(db)
    want = [
        "wistia/account/acct-001",
        "wistia/project/proj-001",
        "wistia/project/proj-002",
        "wistia/media/med-001",
        "wistia/media/med-002",
        "wistia/media/med-003",
    ]
    assert set(docs) == set(want)

    title, content, meta = docs["wistia/account/acct-001"]
    assert title == "Acme Media"
    assert "Wistia account Acme Media" in content
    assert "id: acct-001" in content
    assert "name: Acme Media" in content
    assert "plan: Business" in content
    assert "created at: 2023-01-10 09:00 UTC" in content
    assert meta["untrusted"] is True
    assert "wistia" in meta["tags"] and "account" in meta["tags"]

    title, content, _meta = docs["wistia/project/proj-001"]
    assert title == "Product launch"
    assert "Wistia project Product launch" in content
    assert "id: proj-001" in content
    assert "description: The videos of the 2024 launch" in content
    assert "videos: 2" in content
    assert "created at: 2023-11-02 10:00 UTC" in content
    assert "updated at: 2024-01-15 09:30 UTC" in content

    title, content, _meta = docs["wistia/project/proj-002"]
    assert title == "Customer stories"
    assert "videos: 1" in content

    title, content, meta = docs["wistia/media/med-001"]
    assert title == "Launch teaser"
    assert "Wistia media Launch teaser" in content
    assert "id: med-001" in content
    assert "project: Product launch" in content
    assert "duration: 2:22" in content
    assert "created at: 2024-01-10 09:00 UTC" in content
    assert "updated at: 2024-01-12 16:45 UTC" in content
    assert meta["untrusted"] is True
    assert "wistia" in meta["tags"] and "media" in meta["tags"]
    assert meta["url"] == "https://fast.wistia.net/embed/iframe/med-001"

    _title, content, _meta = docs["wistia/media/med-002"]
    assert "duration: 61:15" in content
    assert "project: Product launch" in content

    _title, content, _meta = docs["wistia/media/med-003"]
    assert "project: Customer stories" in content
    assert "duration: 15:40" in content

    # Only the three resources were asked for, and nothing was written
    # upstream.
    assert [c["url"] for c in wi["rec"].calls] == [
        "https://api.wistia.com/v1/account.json",
        "https://api.wistia.com/v1/account.json",
        "https://api.wistia.com/v1/projects.json",
        "https://api.wistia.com/v1/medias.json",
    ]
    assert wi["rec"].writes() == []
    assert base.run_sync("wistia")["unchanged"] == 6


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        if path == "/projects.json":
            return [dict(id=f"p{i}", name=f"Project {i}") for i in range(30)]
        if path == "/medias.json":
            return [dict(id=f"m{i}", title=f"Media {i}") for i in range(30)]
        return dict(account=dict(id="acct-001", name="Acme Media"))

    monkeypatch.setattr(wistia, "_get", fake_get)
    items = list(wistia.sync(None, {}))
    assert len([i for i in items if i.kind == "account"]) == 1
    assert len([i for i in items if i.kind == "project"]) == wistia.PROJECTS_LIMIT
    assert len([i for i in items if i.kind == "media"]) == wistia.MEDIAS_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(wi):
    from ops_dashboard import db
    base.connect("wistia", token=TOKEN)
    base.run_sync("wistia")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("wistia"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in wi["rec"].calls)
    assert all("token=" not in c["url"] for c in wi["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in wi["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in wi["rec"].calls)


def test_wistia_is_read_only(wi):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("wistia")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("wistia")["has_writes"] is False
    base.connect("wistia", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("wistia", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("wistia")["permission"] == "read"


def test_the_connector_is_in_the_catalog(wi):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("wistia")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#4A90D9"
    assert "wistia" in [c.id for c in base.all_connectors()]

"""Vimeo connector (personal access token): the token lives only in the
keychain and travels in the ``Authorization: Bearer`` header, the connection
is tested against ``/me``, the videos, the folders and the projects become
clean untrusted vault documents, and nothing is ever written to Vimeo. The
token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import httpx
import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, vimeo  # noqa: E402

TOKEN = "vimeoDummyTokenForTests01"
WRONG = "vimeoWrongTokenForTests01"
NO_SCOPE = "vimeoNoScopeTokenForTests01"


@pytest.fixture
def vi(tmp_path):
    rec = Recorded.load("vimeo/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(vimeo.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'vimeo'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(vi):
    from ops_dashboard import db
    base.connect("vimeo", token=TOKEN)
    assert store.get_account("vimeo")["status"] == "connected"
    assert store.get_account("vimeo")["account_label"] == "Vimeo (Ana Ruiz)"
    assert vi["kc"].items and any(TOKEN in v for v in vi["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert vi["rec"].calls[0]["url"] == "https://api.vimeo.com/me"
    assert vi["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in vi["rec"].calls)


def test_the_account_endpoint_is_the_connection_test(vi):
    base.connect("vimeo", token=TOKEN)
    assert [c["url"] for c in vi["rec"].calls] == [
        "https://api.vimeo.com/me"]


def test_a_wrong_token_is_refused_with_a_clear_message(vi):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("vimeo", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "vimeo" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert vi["kc"].items == {}                          # a refused token is not stored
    assert store.get_account("vimeo")["status"] != "connected"
    assert store.get_account("vimeo")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(vi):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("vimeo", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "vimeo" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert vi["kc"].items == {}
    assert store.get_account("vimeo")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(vi):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("vimeo", token="this is not a token")
    assert e.value.code == "bad_token"
    assert "this is not a token" not in str(e.value)
    assert vi["kc"].items == {}
    assert vi["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_token_is_refused(vi):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("vimeo", token="")
    assert e.value.code == "bad_token"
    assert vi["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_videos_the_folders_and_the_projects(vi):
    from ops_dashboard import db
    base.connect("vimeo", token=TOKEN)
    assert base.run_sync("vimeo") == {"fetched": 4, "inserted_or_updated": 4, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "vimeo/video/987654321",
        "vimeo/video/987654322",
        "vimeo/folder/111222",
        "vimeo/project/333444",
    }

    title, content, meta = docs["vimeo/video/987654321"]
    assert title == "Product tour 2024"
    assert "Vimeo video 987654321" in content
    assert "name: Product tour 2024" in content
    assert "length: 2:23" in content
    assert "plays: 1204" in content
    assert "likes: 87" in content
    assert "visibility: anybody" in content
    assert "created at: 2024-01-20 10:00 UTC" in content
    assert "link: https://vimeo.com/987654321" in content
    assert meta["untrusted"] is True
    assert "vimeo" in meta["tags"] and "video" in meta["tags"]
    assert meta["url"] == "https://vimeo.com/987654321"

    _title, content, _meta = docs["vimeo/video/987654322"]
    assert "length: 1h 02m 05s" in content
    assert "visibility: team" in content
    assert "created at: 2024-02-02 15:30 UTC" in content

    title, content, _meta = docs["vimeo/folder/111222"]
    assert title == "Client work"
    assert "Vimeo folder 111222" in content
    assert "name: Client work" in content
    assert "visibility: team" in content
    assert "created at: 2023-11-05 09:00 UTC" in content

    title, content, _meta = docs["vimeo/project/333444"]
    assert title == "Marketing 2024"
    assert "Vimeo project 333444" in content
    assert "created at: 2023-12-01 09:00 UTC" in content

    # Only the account and its resources were asked for, and nothing was
    # written upstream.
    assert [c["url"] for c in vi["rec"].calls] == [
        "https://api.vimeo.com/me",
        "https://api.vimeo.com/me",
        "https://api.vimeo.com/users/12345/videos",
        "https://api.vimeo.com/users/12345/folders",
        "https://api.vimeo.com/users/12345/projects",
    ]
    assert vi["rec"].writes() == []
    assert base.run_sync("vimeo")["unchanged"] == 4


def test_the_projects_that_cannot_be_seen_do_not_stop_the_sync():
    """A token that may not read the projects is not a broken token: the
    rest of the sync still has something to read."""
    class _Forbidden:
        def request(self, method, url, **kw):
            return httpx.Response(403, json={"error": "forbidden"})

    assert vimeo._projects(_Forbidden(), "12345") == []


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None, allow_forbidden=False):
        if path == "/me":
            return {"uri": "/users/12345", "name": "Ana Ruiz"}
        rows = [{"uri": f"/videos/{i}", "name": f"Video {i}",
                 "link": f"https://vimeo.com/{i}"} for i in range(30)]
        return {"data": rows, "paging": {"next": "the-next-page"}}

    monkeypatch.setattr(vimeo, "_get", fake_get)
    items = list(vimeo.sync(None, {}))
    assert len([i for i in items if i.kind == "video"]) == vimeo.VIDEOS_LIMIT
    assert len([i for i in items if i.kind == "folder"]) == vimeo.FOLDERS_LIMIT
    assert len([i for i in items if i.kind == "project"]) == vimeo.PROJECTS_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(vi):
    from ops_dashboard import db
    base.connect("vimeo", token=TOKEN)
    base.run_sync("vimeo")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("vimeo"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in vi["rec"].calls)
    assert all("token=" not in c["url"] for c in vi["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in vi["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in vi["rec"].calls)


def test_vimeo_is_read_only(vi):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("vimeo")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("vimeo")["has_writes"] is False
    base.connect("vimeo", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("vimeo", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("vimeo")["permission"] == "read"


def test_the_connector_is_in_the_catalog(vi):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("vimeo")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#1AB7EA"
    assert "vimeo" in [c.id for c in base.all_connectors()]

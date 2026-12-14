"""Dropbox connector (access token): the token lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/2/users/get_current_account``, the files and the folders become
clean untrusted vault documents, and nothing is ever written to Dropbox (a
Dropbox read is a POST, but it does not change anything upstream). The token
never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, dropbox  # noqa: E402

TOKEN = "dbx_TEST_access_token_not_real_0123456789"
WRONG = "dbx_WRONG_access_token_not_real"
NO_SCOPE = "dbx_NOSCOPE_access_token_not_real"

FOLDER_A = "id:AAA111"
FILE_A = "id:BBB222"
FILE_B = "id:CCC333"
FOLDER_B = "id:DDD444"

ACCOUNT = "https://api.dropboxapi.com/2/users/get_current_account"
FOLDER = "https://api.dropboxapi.com/2/files/list_folder"


@pytest.fixture
def dbx(tmp_path):
    rec = Recorded.load("dropbox/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(dropbox.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'dropbox'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(dbx):
    from ops_dashboard import db
    base.connect("dropbox", token=TOKEN)
    assert store.get_account("dropbox")["status"] == "connected"
    assert store.get_account("dropbox")["account_label"] == "Dropbox (Ana García)"
    assert dbx["kc"].items and any(TOKEN in v for v in dbx["kc"].items.values())
    assert db.list_connections() == []                     # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert dbx["rec"].calls[0]["url"] == ACCOUNT
    assert dbx["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in dbx["rec"].calls)


def test_the_account_endpoint_is_the_connection_test(dbx):
    base.connect("dropbox", token=TOKEN)
    assert [c["url"] for c in dbx["rec"].calls] == [ACCOUNT]


def test_a_wrong_token_is_refused_with_a_clear_message(dbx):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("dropbox", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "dropbox" in str(e.value)
    assert WRONG not in str(e.value)                        # the token is not echoed back
    assert dbx["kc"].items == {}                            # a refused token is not stored
    assert store.get_account("dropbox")["status"] != "connected"
    assert store.get_account("dropbox")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(dbx):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("dropbox", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "dropbox" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert dbx["kc"].items == {}
    assert store.get_account("dropbox")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(dbx):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("dropbox", token="")
    assert e.value.code == "bad_token"
    assert dbx["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_files_and_the_folders(dbx):
    from ops_dashboard import db
    base.connect("dropbox", token=TOKEN)
    assert base.run_sync("dropbox") == {"fetched": 4, "inserted_or_updated": 4, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        f"dropbox/folder/{FOLDER_A}",
        f"dropbox/file/{FILE_A}",
        f"dropbox/file/{FILE_B}",
        f"dropbox/folder/{FOLDER_B}",
    }

    title, content, meta = docs[f"dropbox/folder/{FOLDER_A}"]
    assert title == "Marketing"
    assert "Dropbox folder: Marketing" in content
    assert "name: Marketing" in content
    assert "path: /Marketing" in content
    assert "type: folder" in content
    assert "size:" not in content                            # a folder has no size
    assert meta["untrusted"] is True
    assert "dropbox" in meta["tags"] and "folder" in meta["tags"]

    title, content, meta = docs[f"dropbox/file/{FILE_A}"]
    assert title == "Q3 Plan.docx"
    assert "Dropbox file: Q3 Plan.docx" in content
    assert "name: Q3 Plan.docx" in content
    assert "path: /Marketing/Q3 Plan.docx" in content
    assert "type: file" in content
    assert "size: 20481 bytes" in content
    assert "last modified: 2024-05-20 11:30 UTC" in content
    assert meta["untrusted"] is True
    assert "dropbox" in meta["tags"] and "file" in meta["tags"]

    title, content, _meta = docs[f"dropbox/file/{FILE_B}"]
    assert title == "Brand Assets.zip"
    assert "path: /Marketing/Brand Assets.zip" in content
    assert "size: 1048576 bytes" in content
    assert "last modified: 2024-04-03 07:45 UTC" in content

    title, content, _meta = docs[f"dropbox/folder/{FOLDER_B}"]
    assert title == "Clients"
    assert "path: /Clients" in content

    # Only the account and the folder listing were asked for, and nothing was
    # written upstream (a Dropbox read is a POST, but it writes nothing).
    assert [c["url"] for c in dbx["rec"].calls] == [ACCOUNT, FOLDER]
    assert dbx["rec"].writes() == []
    assert base.run_sync("dropbox")["unchanged"] == 4


def test_the_read_asks_for_the_root_and_stops_at_the_cap(dbx):
    """The listing is the root of the account, not recursive, and capped."""
    base.connect("dropbox", token=TOKEN)
    base.run_sync("dropbox")
    body = dbx["rec"].calls[1]["body"]
    assert body == {"path": "", "recursive": False, "limit": 25}


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More entries than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    entries = [{".tag": "file", "name": f"F{i}.docx", "path_display": f"/F{i}.docx",
                "id": f"id:X{i:04d}", "size": 1,
                "server_modified": "2024-05-20T11:30:00Z"}
               for i in range(dropbox.FILES_LIMIT + 1)]
    monkeypatch.setattr(dropbox, "_post",
                        lambda _c, _path, _body=None: {"entries": entries, "has_more": True})
    items = list(dropbox.sync(None, {}))
    assert len([i for i in items if i.kind == "file"]) == dropbox.FILES_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(dbx):
    from ops_dashboard import db
    base.connect("dropbox", token=TOKEN)
    base.run_sync("dropbox")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("dropbox"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in dbx["rec"].calls)
    assert all("token=" not in c["url"] for c in dbx["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in dbx["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in dbx["rec"].calls)


def test_dropbox_is_read_only(dbx):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("dropbox")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("dropbox")["has_writes"] is False
    base.connect("dropbox", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("dropbox", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("dropbox")["permission"] == "read"


def test_the_connector_is_in_the_catalog(dbx):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("dropbox")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#0061FF"
    assert "dropbox" in [c.id for c in base.all_connectors()]


"""Miro connector (access token): the token lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/v2/boards``, the boards and their metadata become clean untrusted
vault documents, and nothing is ever written to Miro. The token never
leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, miro  # noqa: E402

TOKEN = "miroDummyTokenForTests01"
WRONG = "miroWrongTokenForTests01"
NO_SCOPE = "miroNoScopeTokenForTests01"


@pytest.fixture
def mi(tmp_path):
    rec = Recorded.load("miro/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(miro.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'miro'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(mi):
    from ops_dashboard import db
    base.connect("miro", token=TOKEN)
    assert store.get_account("miro")["status"] == "connected"
    assert store.get_account("miro")["account_label"] == "Miro (2 boards)"
    assert mi["kc"].items and any(TOKEN in v for v in mi["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert mi["rec"].calls[0]["url"] == "https://api.miro.com/v2/boards"
    assert mi["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in mi["rec"].calls)


def test_the_boards_endpoint_is_the_connection_test(mi):
    base.connect("miro", token=TOKEN)
    assert [c["url"] for c in mi["rec"].calls] == [
        "https://api.miro.com/v2/boards"]


def test_a_wrong_token_is_refused_with_a_clear_message(mi):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("miro", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "miro" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert mi["kc"].items == {}                          # a refused token is not stored
    assert store.get_account("miro")["status"] != "connected"
    assert store.get_account("miro")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(mi):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("miro", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "miro" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert mi["kc"].items == {}
    assert store.get_account("miro")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(mi):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("miro", token="this is not a token")
    assert e.value.code == "bad_token"
    assert "this is not a token" not in str(e.value)
    assert mi["kc"].items == {}
    assert mi["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_token_is_refused(mi):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("miro", token="")
    assert e.value.code == "bad_token"
    assert mi["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_boards_and_their_metadata(mi):
    from ops_dashboard import db
    base.connect("miro", token=TOKEN)
    assert base.run_sync("miro") == {"fetched": 2, "inserted_or_updated": 2, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "miro/board/uXjVExampleBoardId",
        "miro/board/uXjVOtherBoardId",
    }

    title, content, meta = docs["miro/board/uXjVExampleBoardId"]
    assert title == "Q3 planning"
    assert "Miro board uXjVExampleBoardId" in content
    assert "name: Q3 planning" in content
    assert "description: Roadmap for the third quarter" in content
    assert "owner: Ana Ruiz" in content
    assert "team: Design" in content
    assert "tags: planning, roadmap" in content
    assert "view link: https://miro.com/app/board/uXjVExampleBoardId/" in content
    assert "created at: 2024-01-10 09:00 UTC" in content
    assert "modified at: 2024-02-05 12:30 UTC" in content
    assert meta["untrusted"] is True
    assert "miro" in meta["tags"] and "board" in meta["tags"]
    assert meta["url"] == "https://miro.com/app/board/uXjVExampleBoardId/"

    _title, content, _meta = docs["miro/board/uXjVOtherBoardId"]
    assert "name: Customer interviews" in content
    assert "owner: Bruno Diaz" in content
    assert "team: Research" in content
    assert "tags: research" in content
    assert "modified at: 2024-02-06 10:15 UTC" in content

    # The list and the metadata of every board were asked for, and nothing
    # was written upstream.
    assert [c["url"] for c in mi["rec"].calls] == [
        "https://api.miro.com/v2/boards",
        "https://api.miro.com/v2/boards",
        "https://api.miro.com/v2/boards/uXjVExampleBoardId",
        "https://api.miro.com/v2/boards/uXjVOtherBoardId",
    ]
    assert mi["rec"].writes() == []
    assert base.run_sync("miro")["unchanged"] == 2


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More boards than the caps allow: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        rows = [{"id": str(i), "name": f"Board {i}",
                 "createdBy": {"name": "Ana Ruiz"}} for i in range(30)]
        return {"data": rows, "cursor": "the-next-page"}

    monkeypatch.setattr(miro, "_get", fake_get)
    items = list(miro.sync(None, {}))
    assert len([i for i in items if i.kind == "board"]) == miro.BOARDS_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(mi):
    from ops_dashboard import db
    base.connect("miro", token=TOKEN)
    base.run_sync("miro")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("miro"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in mi["rec"].calls)
    assert all("token=" not in c["url"] for c in mi["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in mi["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in mi["rec"].calls)


def test_miro_is_read_only(mi):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("miro")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("miro")["has_writes"] is False
    base.connect("miro", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("miro", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("miro")["permission"] == "read"


def test_the_connector_is_in_the_catalog(mi):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("miro")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#FFD02F"
    assert "miro" in [c.id for c in base.all_connectors()]

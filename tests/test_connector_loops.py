"""Loops connector (API key): the token lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/api-key``, the mailing lists and the transactional templates
become clean untrusted vault documents, and nothing is ever written to
Loops. The token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, loops  # noqa: E402

TOKEN = "loopsDummyTokenForTests01"
WRONG = "loopsWrongTokenForTests01"
NO_SCOPE = "loopsNoScopeTokenForTests01"


@pytest.fixture
def lp(tmp_path):
    rec = Recorded.load("loops/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(loops.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'loops'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(lp):
    from ops_dashboard import db
    base.connect("loops", token=TOKEN)
    assert store.get_account("loops")["status"] == "connected"
    assert store.get_account("loops")["account_label"] == "Loops"
    assert lp["kc"].items and any(TOKEN in v for v in lp["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert lp["rec"].calls[0]["url"] == "https://app.loops.so/api/v1/api-key"
    assert lp["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in lp["rec"].calls)


def test_the_api_key_endpoint_is_the_connection_test(lp):
    base.connect("loops", token=TOKEN)
    assert [c["url"] for c in lp["rec"].calls] == [
        "https://app.loops.so/api/v1/api-key"]


def test_a_wrong_token_is_refused_with_a_clear_message(lp):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("loops", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "loops" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert lp["kc"].items == {}                          # a refused token is not stored
    assert store.get_account("loops")["status"] != "connected"
    assert store.get_account("loops")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(lp):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("loops", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "loops" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert lp["kc"].items == {}
    assert store.get_account("loops")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(lp):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("loops", token="this is not a token")
    assert e.value.code == "bad_token"
    assert "this is not a token" not in str(e.value)
    assert lp["kc"].items == {}
    assert lp["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_token_is_refused(lp):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("loops", token="")
    assert e.value.code == "bad_token"
    assert lp["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_lists_and_the_transactional_templates(lp):
    from ops_dashboard import db
    base.connect("loops", token=TOKEN)
    expected = dict(fetched=4, inserted_or_updated=4, unchanged=0)
    assert base.run_sync("loops") == expected
    docs = _docs(db)
    want = [
        "loops/list/list-001",
        "loops/list/list-002",
        "loops/template/tpl-001",
        "loops/template/tpl-002",
    ]
    assert set(docs) == set(want)

    title, content, meta = docs["loops/list/list-001"]
    assert title == "Newsletter subscribers"
    assert "Loops mailing list Newsletter subscribers" in content
    assert "id: list-001" in content
    assert "created at: 2023-04-02 10:00 UTC" in content
    assert "updated at: 2024-03-01 09:30 UTC" in content
    assert meta["untrusted"] is True
    assert "loops" in meta["tags"] and "list" in meta["tags"]

    title, content, _meta = docs["loops/list/list-002"]
    assert title == "Product updates"
    assert "updated at: 2024-02-14 15:45 UTC" in content

    title, content, meta = docs["loops/template/tpl-001"]
    assert title == "Welcome email"
    assert "Loops transactional template Welcome email" in content
    assert "id: tpl-001" in content
    assert "subject: Welcome to Acme" in content
    assert "from email: hello@acme.test" in content
    assert "created at: 2023-07-19 08:00 UTC" in content
    assert "updated at: 2024-01-08 10:20 UTC" in content
    assert meta["untrusted"] is True
    assert "loops" in meta["tags"] and "template" in meta["tags"]

    title, content, _meta = docs["loops/template/tpl-002"]
    assert title == "Receipt"
    assert "subject: Your receipt" in content
    assert "from email: billing@acme.test" in content

    # Only the two resources were asked for, and nothing was written
    # upstream.
    assert [c["url"] for c in lp["rec"].calls] == [
        "https://app.loops.so/api/v1/api-key",
        "https://app.loops.so/api/v1/lists",
        "https://app.loops.so/api/v1/transactional",
    ]
    assert lp["rec"].writes() == []
    assert base.run_sync("loops")["unchanged"] == 4


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        if path == loops.LISTS_PATH:
            return [dict(id=f"l{i}", name=f"List {i}") for i in range(30)]
        return [dict(id=f"t{i}", name=f"Template {i}") for i in range(30)]

    monkeypatch.setattr(loops, "_get", fake_get)
    items = list(loops.sync(None, {}))
    assert len([i for i in items if i.kind == "list"]) == loops.LISTS_LIMIT
    assert len([i for i in items if i.kind == "template"]) == loops.TEMPLATES_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(lp):
    from ops_dashboard import db
    base.connect("loops", token=TOKEN)
    base.run_sync("loops")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("loops"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in lp["rec"].calls)
    assert all("token=" not in c["url"] for c in lp["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in lp["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in lp["rec"].calls)


def test_loops_is_read_only(lp):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("loops")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("loops")["has_writes"] is False
    base.connect("loops", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("loops", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("loops")["permission"] == "read"


def test_the_connector_is_in_the_catalog(lp):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("loops")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "marketing" and spec.brand == "#F26B5B"
    assert "loops" in [c.id for c in base.all_connectors()]

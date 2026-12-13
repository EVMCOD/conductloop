"""Coda connector (API token): the token lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/whoami``, the docs and their pages become clean untrusted vault
documents, and nothing is ever written to Coda. The token never leaks.
Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, coda  # noqa: E402

TOKEN = "co_TEST_api_token_not_real_0123456789"
WRONG = "co_WRONG_api_token_not_real"
NO_SCOPE = "co_NOSCOPE_api_token_not_real"

DOC_A = "AbCdEf12345"
DOC_B = "ZyXwVu98765"


@pytest.fixture
def cd(tmp_path):
    rec = Recorded.load("coda/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(coda.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'coda'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(cd):
    from ops_dashboard import db
    base.connect("coda", token=TOKEN)
    assert store.get_account("coda")["status"] == "connected"
    assert store.get_account("coda")["account_label"] == "Coda (Ana García)"
    assert cd["kc"].items and any(TOKEN in v for v in cd["kc"].items.values())
    assert db.list_connections() == []                     # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert cd["rec"].calls[0]["url"] == "https://coda.io/apis/v1/whoami"
    assert cd["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in cd["rec"].calls)


def test_the_whoami_endpoint_is_the_connection_test(cd):
    base.connect("coda", token=TOKEN)
    assert [c["url"] for c in cd["rec"].calls] == [
        "https://coda.io/apis/v1/whoami"]


def test_a_wrong_token_is_refused_with_a_clear_message(cd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("coda", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "coda" in str(e.value)
    assert WRONG not in str(e.value)                        # the token is not echoed back
    assert cd["kc"].items == {}                            # a refused token is not stored
    assert store.get_account("coda")["status"] != "connected"
    assert store.get_account("coda")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(cd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("coda", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "coda" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert cd["kc"].items == {}
    assert store.get_account("coda")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(cd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("coda", token="")
    assert e.value.code == "bad_token"
    assert cd["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_docs_and_the_pages(cd):
    from ops_dashboard import db
    base.connect("coda", token=TOKEN)
    assert base.run_sync("coda") == {"fetched": 5, "inserted_or_updated": 5, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        f"coda/doc/{DOC_A}",
        f"coda/doc/{DOC_B}",
        f"coda/page/{DOC_A}:Grid1",
        f"coda/page/{DOC_A}:Grid2",
        f"coda/page/{DOC_B}:Grid3",
    }

    title, content, meta = docs[f"coda/doc/{DOC_A}"]
    assert title == "Q3 Launch Plan"
    assert "Coda doc: Q3 Launch Plan" in content
    assert "doc: Q3 Launch Plan" in content
    assert f"doc id: {DOC_A}" in content
    assert "owner: Ana García" in content
    assert "folder: Team" in content
    assert "created: 2024-01-15 09:00 UTC" in content
    assert "last modified: 2024-05-20 11:30 UTC" in content
    assert meta["untrusted"] is True
    assert "coda" in meta["tags"] and "doc" in meta["tags"]

    title, content, meta = docs[f"coda/doc/{DOC_B}"]
    assert title == "Customer Log"
    assert "last modified: 2024-04-11 16:00 UTC" in content
    assert meta["untrusted"] is True

    title, content, meta = docs[f"coda/page/{DOC_A}:Grid1"]
    assert title == "Roadmap"
    assert "Coda page: Roadmap (Q3 Launch Plan)" in content
    assert "doc: Q3 Launch Plan" in content
    assert f"doc id: {DOC_A}" in content
    assert "page: Roadmap" in content
    assert "page id: Grid1" in content
    assert "content type: canvas" in content
    assert "created: 2024-01-15 09:05 UTC" in content
    assert "last modified: 2024-05-19 12:00 UTC" in content
    assert meta["untrusted"] is True
    assert "coda" in meta["tags"] and "page" in meta["tags"]

    title, content, _meta = docs[f"coda/page/{DOC_A}:Grid2"]
    assert title == "Budget"
    assert "content type: table" in content

    title, content, _meta = docs[f"coda/page/{DOC_B}:Grid3"]
    assert title == "Tickets"
    assert "Coda page: Tickets (Customer Log)" in content

    # Only the docs and their pages were asked for, and nothing was written
    # upstream.
    assert [c["url"] for c in cd["rec"].calls] == [
        "https://coda.io/apis/v1/whoami",
        "https://coda.io/apis/v1/docs?limit=25",
        f"https://coda.io/apis/v1/docs/{DOC_A}/pages?limit=15",
        f"https://coda.io/apis/v1/docs/{DOC_B}/pages?limit=15",
    ]
    assert cd["rec"].writes() == []
    assert base.run_sync("coda")["unchanged"] == 5


def test_a_doc_without_pages_is_not_a_failure(cd):
    """A doc with no pages answers 404: the sync goes on with the rest."""
    from ops_dashboard import db
    rec = cd["rec"]
    rec.entries.insert(0, {"method": "GET",
                           "url": f"https://coda.io/apis/v1/docs/{DOC_B}/pages?limit=15",
                           "match_auth": f"Bearer {TOKEN}", "status": 404,
                           "json": {"message": "Doc not found"}})
    base.connect("coda", token=TOKEN)
    base.run_sync("coda")
    docs = _docs(db)
    assert f"coda/page/{DOC_B}:Grid3" not in docs
    assert f"coda/doc/{DOC_B}" in docs
    assert f"coda/page/{DOC_A}:Grid1" in docs


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More docs and pages than the caps allow: the read stops at the cap
    and the sync says it did not finish, so nothing is pruned as if the set
    were complete."""
    docs = [dict(id=f"d{i:04d}", title=f"Doc {i}") for i in range(coda.DOCS_LIMIT + 1)]
    pages = [dict(id=f"g{i:04d}", name=f"Page {i}")
             for i in range(coda.PAGES_LIMIT + 1)]

    monkeypatch.setattr(coda, "_docs", lambda _c: (docs, True))
    monkeypatch.setattr(coda, "_pages", lambda _c, _did: (pages, True))
    items = list(coda.sync(None, {}))
    assert len([i for i in items if i.kind == "doc"]) == coda.DOCS_LIMIT
    assert len([i for i in items if i.kind == "page"]) == (
        coda.TOP_DOCS_LIMIT * coda.PAGES_LIMIT)
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(cd):
    from ops_dashboard import db
    base.connect("coda", token=TOKEN)
    base.run_sync("coda")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("coda"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in cd["rec"].calls)
    assert all("token=" not in c["url"] for c in cd["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in cd["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in cd["rec"].calls)


def test_coda_is_read_only(cd):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("coda")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("coda")["has_writes"] is False
    base.connect("coda", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("coda", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("coda")["permission"] == "read"


def test_the_connector_is_in_the_catalog(cd):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("coda")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#f4b400"
    assert "coda" in [c.id for c in base.all_connectors()]

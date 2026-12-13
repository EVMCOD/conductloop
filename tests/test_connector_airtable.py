"""Airtable connector (personal access token): the token lives only in the
keychain, the connection is tested against /meta/whoami, the bases and the
schema of their tables become clean untrusted vault documents, and nothing is
ever written to Airtable. The token never leaks. Recorded responses, no
network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import airtable, base  # noqa: E402

TOKEN = "patTEST_airtable_not_real"
WRONG = "patWRONG_airtable_token"
NO_SCOPE = "patNOSCOPE_airtable_test"


@pytest.fixture
def at(tmp_path):
    rec = Recorded.load("airtable/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(airtable.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        return {r[0]: (r[1], r[2], json.loads(r[3])) for r in conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'airtable'")}


def test_the_token_is_kept_in_the_keychain_only(at):
    from ops_dashboard import db
    base.connect("airtable", token=TOKEN)
    assert store.get_account("airtable")["status"] == "connected"
    assert store.get_account("airtable")["account_label"] == "ana@example.test"
    assert at["kc"].items and any(TOKEN in v for v in at["kc"].items.values())
    assert db.list_connections() == []                      # no plaintext copy in the database
    # The token goes in the Authorization header and nowhere else.
    assert at["rec"].calls[0]["url"].endswith("/v0/meta/whoami")
    assert at["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in at["rec"].calls)


def test_a_wrong_token_is_refused_with_a_clear_message(at):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("airtable", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "airtable" in str(e.value)
    assert WRONG not in str(e.value)                         # the token is not echoed back
    assert at["kc"].items == {}                              # a refused token is not stored
    assert store.get_account("airtable")["status"] != "connected"
    assert store.get_account("airtable")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_the_schema_scope_is_refused(at):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("airtable", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "schema" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert at["kc"].items == {}
    assert _docs(db) == {}


def test_the_connection_test_asks_whoami(at):
    base.connect("airtable", token=TOKEN)
    assert [c["url"].split("?")[0] for c in at["rec"].calls][:1] == [
        "https://api.airtable.com/v0/meta/whoami"]


def test_sync_ingests_bases_and_tables(at):
    from ops_dashboard import db
    base.connect("airtable", token=TOKEN)
    assert base.run_sync("airtable") == {"fetched": 5, "inserted_or_updated": 5, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "airtable/base/appCRM00000001",
        "airtable/table/appCRM00000001_tblTasks00001",
        "airtable/table/appCRM00000001_tblDeals00001",
        "airtable/base/appOPS00000002",
        "airtable/table/appOPS00000002_tblIncidents1",
    }

    title, content, meta = docs["airtable/base/appCRM00000001"]
    assert title == "CRM"
    assert "Airtable base CRM (appCRM00000001)" in content
    assert "permission: create" in content and "tables: 2" in content
    assert meta["untrusted"] is True and "airtable" in meta["tags"]
    assert meta["url"] == "https://api.airtable.com/v0/meta/bases/appCRM00000001"

    title, content, meta = docs["airtable/table/appCRM00000001_tblTasks00001"]
    assert title == "CRM · Tasks"
    assert "Airtable table Tasks (tblTasks00001) in base CRM (appCRM00000001)" in content
    assert "primary field: fldName00001" in content
    assert "  - Task · singleLineText" in content
    assert "  - Status · singleSelect" in content
    assert "  - Due date · date" in content
    assert "views: Grid view" in content
    assert meta["untrusted"] is True and "airtable" in meta["tags"]
    assert meta["url"] == "https://api.airtable.com/v0/meta/bases/appCRM00000001/tables/tblTasks00001"

    # Only the schema was asked for, and nothing was written upstream.
    urls = [c["url"].split("?")[0] for c in at["rec"].calls]
    assert "https://api.airtable.com/v0/meta/bases" in urls
    assert "https://api.airtable.com/v0/meta/bases/appCRM00000001/tables" in urls
    assert "https://api.airtable.com/v0/meta/bases/appOPS00000002/tables" in urls
    assert at["rec"].writes() == []
    assert base.run_sync("airtable")["unchanged"] == 5


def test_more_tables_than_the_cap_are_cut_cleanly(tmp_path):
    """The cap is a clean cut: the tables that fit are ingested, the rest are
    left out, and nothing pretends the set was complete."""
    from ops_dashboard import db
    tables = [{"id": f"tblT{i:04d}", "name": f"Table {i}",
               "fields": [{"id": "fldName00001", "name": "Name", "type": "singleLineText"}]}
              for i in range(30)]
    rec = Recorded([
        {"method": "GET", "url": "https://api.airtable.com/v0/meta/whoami",
         "match_auth": f"Bearer {TOKEN}", "json": {"id": "usrAna0000001", "email": "ana@example.test"}},
        {"method": "GET", "url": "https://api.airtable.com/v0/meta/bases",
         "match_auth": f"Bearer {TOKEN}",
         "json": {"bases": [{"id": "appCRM00000001", "name": "CRM", "permissionLevel": "create"}]}},
        {"method": "GET", "url": "https://api.airtable.com/v0/meta/bases/appCRM00000001/tables",
         "match_auth": f"Bearer {TOKEN}", "json": {"tables": tables}},
    ])
    with token_env(tmp_path, rec):
        base.register_connector(airtable.CONNECTOR)
        base.connect("airtable", token=TOKEN)
        res = base.run_sync("airtable")
        assert res["fetched"] == 26                     # 1 base + 25 tables (the cap)
        docs = _docs(db)
        assert len(docs) == 26
        assert "airtable/table/appCRM00000001_tblT0000" in docs
        assert "airtable/table/appCRM00000001_tblT0025" not in docs
        assert rec.writes() == []


def test_the_token_never_leaks(at):
    from ops_dashboard import db
    base.connect("airtable", token=TOKEN)
    base.run_sync("airtable")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("airtable"), ensure_ascii=False)
    assert all(TOKEN not in c["url"] and TOKEN not in str(c["body"]) for c in at["rec"].calls)


def test_airtable_is_read_only(at):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("airtable")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("airtable")["has_writes"] is False
    base.connect("airtable", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("airtable", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("airtable")["permission"] == "read"


def test_the_connector_is_in_the_catalog(at):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("airtable")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#FCB400"
    assert spec.allowed_hosts == ("api.airtable.com",)
    assert "airtable" in [c.id for c in base.all_connectors()]

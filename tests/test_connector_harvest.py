"""Harvest connector (account id + personal access token): the credential
lives only in the keychain and travels in the ``Authorization`` and the
``Harvest-Account-Id`` headers, the connection is tested against
``/v2/users/me``, the recent invoices and time entries become clean untrusted
vault documents, and nothing is ever written to Harvest. The credential never
leaks. Recorded responses, no network.
"""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, harvest  # noqa: E402

# Fake credentials: alphanumeric words, long enough to be a token and short
# enough that no secret scanner mistakes them for one.
ACCOUNT_ID = "123456789"
TOKEN = "harvestTestTokenNotReal01"
CREDENTIAL = ACCOUNT_ID + ":" + TOKEN
WRONG = ACCOUNT_ID + ":harvestWrongTokenNotReal02"
NO_SCOPE = ACCOUNT_ID + ":harvestNoScopeTokenNotReal03"

ME = "https://api.harvestapp.com/v2/users/me"
INVOICES = "https://api.harvestapp.com/v2/invoices?per_page=25"
TIME_ENTRIES = "https://api.harvestapp.com/v2/time_entries?per_page=25"


@pytest.fixture
def hv(tmp_path):
    rec = Recorded.load("harvest/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(harvest.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'harvest'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_credential_is_kept_in_the_keychain_only(hv):
    from ops_dashboard import db
    base.connect("harvest", token=CREDENTIAL)
    assert store.get_account("harvest")["status"] == "connected"
    assert store.get_account("harvest")["account_label"] == "Harvest (Ana Ruiz)"
    assert hv["kc"].items and any(CREDENTIAL in v for v in hv["kc"].items.values())
    assert db.list_connections() == []                 # no plaintext copy in the database
    # The credential goes in the two headers Harvest asks for and nowhere else.
    assert hv["rec"].calls[0]["url"] == ME
    assert hv["rec"].calls[0]["auth"] == "Bearer " + TOKEN
    assert hv["rec"].calls[0]["headers"]["harvest-account-id"] == ACCOUNT_ID
    assert all(CREDENTIAL not in c["url"] for c in hv["rec"].calls)


def test_the_me_endpoint_is_the_connection_test(hv):
    base.connect("harvest", token=CREDENTIAL)
    assert [c["url"] for c in hv["rec"].calls] == [ME]
    assert hv["rec"].calls[0]["method"] == "GET"


def test_a_wrong_credential_is_refused_with_a_clear_message(hv):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("harvest", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "harvest" in str(e.value)
    assert WRONG not in str(e.value)                   # the credential is not echoed back
    assert TOKEN not in str(e.value) and "harvestWrongTokenNotReal02" not in str(e.value)
    assert hv["kc"].items == {}                        # a refused credential is not stored
    assert store.get_account("harvest")["status"] != "connected"
    assert store.get_account("harvest")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_credential_without_permission_is_refused_with_a_clear_message(hv):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("harvest", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "harvest" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert "harvestNoScopeTokenNotReal03" not in str(e.value)
    assert hv["kc"].items == {}
    assert store.get_account("harvest")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_credential_is_refused(hv):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("harvest", token="")
    assert e.value.code == "bad_token"
    assert hv["kc"].items == {}
    assert _docs(db) == {}


def test_a_credential_that_is_not_an_account_id_and_a_token_is_refused(hv):
    """A paste the connector cannot read is refused before anything is
    stored, and the paste is not echoed back."""
    from ops_dashboard import db
    for paste in ("onlyOnePartNotReal", "123456789:short", "notAnId:harvestTestTokenNotReal01",
                  "123456789:one:two"):
        with pytest.raises(actions.ActionError) as e:
            base.connect("harvest", token=paste)
        assert e.value.code == "bad_token", paste
        assert paste not in str(e.value)
        assert hv["kc"].items == {}
        assert _docs(db) == {}


def test_sync_ingests_the_invoices_and_the_time_entries(hv):
    from ops_dashboard import db
    base.connect("harvest", token=CREDENTIAL)
    assert base.run_sync("harvest") == {"fetched": 5, "inserted_or_updated": 5, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "harvest/invoice/40001",
        "harvest/invoice/40002",
        "harvest/time-entry/70001",
        "harvest/time-entry/70002",
        "harvest/time-entry/70003",
    }

    title, content, meta = docs["harvest/invoice/40001"]
    assert title == "INV-0001 - Acme Corp"
    assert "Harvest invoice: INV-0001 - Acme Corp" in content
    assert "id: 40001" in content
    assert "invoice_number: INV-0001" in content
    assert "client: Acme Corp" in content
    assert "project: Website redesign" in content
    assert "invoice_date: 2024-05-01" in content
    assert "currency: EUR" in content
    assert "subtotal: 1000.00" in content
    assert "tax: 200.50" in content
    assert "total: 1200.50" in content
    assert "status: open" in content
    assert meta["untrusted"] is True
    assert "harvest" in meta["tags"] and "invoice" in meta["tags"]
    assert "open" in meta["tags"] and "acme-corp" in meta["tags"]

    title, content, meta = docs["harvest/invoice/40002"]
    assert title == "INV-0002 - Globex"
    assert "status: draft" in content
    assert "sent_date:" not in content
    assert meta["untrusted"] is True
    assert "draft" in meta["tags"]

    title, content, meta = docs["harvest/time-entry/70001"]
    assert title == "Built the billing page"
    assert "Harvest time entry: Built the billing page" in content
    assert "id: 70001" in content
    assert "notes: Built the billing page" in content
    assert "project: Website redesign" in content
    assert "date: 2024-05-02" in content
    assert "hours: 3.5" in content
    assert "billable: yes" in content
    assert "running: no" in content
    assert meta["untrusted"] is True
    assert "harvest" in meta["tags"] and "time-entry" in meta["tags"]
    assert "billable" in meta["tags"]

    title, content, meta = docs["harvest/time-entry/70002"]
    assert title == "Design review"
    assert "hours: 2" in content
    assert "billable: no" in content
    assert meta["untrusted"] is True

    title, content, meta = docs["harvest/time-entry/70003"]
    assert title == "Writing the quarterly report"
    assert "running: yes" in content
    assert meta["untrusted"] is True

    # Only those reads were made, and nothing was written upstream.
    assert [c["url"] for c in hv["rec"].calls] == [ME, INVOICES, TIME_ENTRIES]
    assert hv["rec"].writes() == []
    # A second sync reads the same five documents again: nothing changed, so
    # nothing is rewritten.
    assert base.run_sync("harvest")["unchanged"] == 5
    assert set(_docs(db)) == set(docs)


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the cap allows: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    invoices = [{"id": f"4000{i:02d}", "invoice_number": f"INV-{i:04d}",
                 "client_name": "Acme Corp"} for i in range(harvest.LIMIT + 5)]

    def fake_get(_c, path, _params=None):
        if path == "/invoices":
            return {"invoices": invoices}
        return {"time_entries": []}

    monkeypatch.setattr(harvest, "_get", fake_get)
    items = list(harvest.sync(None, {}))
    assert len([i for i in items if i.kind == "invoice"]) == harvest.LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(hv):
    from ops_dashboard import db
    base.connect("harvest", token=CREDENTIAL)
    base.run_sync("harvest")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert CREDENTIAL not in json.dumps(docs, ensure_ascii=False)
    assert CREDENTIAL not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert CREDENTIAL not in json.dumps(base.load_state("harvest"), ensure_ascii=False)
    assert TOKEN not in str(store.get_account("harvest"))
    # Not in a URL either: the secret travels in one header and nowhere else.
    for call in hv["rec"].calls:
        assert TOKEN not in call["url"]
        assert TOKEN not in str(call["body"])
        assert call["auth"] == "Bearer " + TOKEN
        assert call["headers"]["harvest-account-id"] == ACCOUNT_ID


def test_harvest_is_read_only(hv):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("harvest")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("harvest")["has_writes"] is False
    base.connect("harvest", token=CREDENTIAL)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("harvest", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("harvest")["permission"] == "read"


def test_the_connector_is_in_the_catalog(hv):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("harvest")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#F36C00"
    assert spec.allowed_hosts == ("api.harvestapp.com",)
    assert "harvest" in [c.id for c in base.all_connectors()]


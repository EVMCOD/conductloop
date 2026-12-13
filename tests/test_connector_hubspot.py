"""HubSpot connector (Private App access token): the token lives only in the
keychain, the connection is tested against the CRM, the recent contacts and
deals become clean untrusted vault documents, and nothing is ever written to
HubSpot. The token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, hubspot  # noqa: E402

TOKEN = "pat-hubspot-not-real"
WRONG = "pat-hubspot-wrong-token"
NO_SCOPE = "pat-hubspot-no-scope"


@pytest.fixture
def hs(tmp_path):
    rec = Recorded.load("hubspot/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(hubspot.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        return {r[0]: (r[1], r[2], json.loads(r[3])) for r in conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'hubspot'")}


def _split(url):
    return urlsplit(url)


def test_the_token_is_kept_in_the_keychain_only(hs):
    from ops_dashboard import db
    base.connect("hubspot", token=TOKEN)
    assert store.get_account("hubspot")["status"] == "connected"
    assert store.get_account("hubspot")["account_label"] == "HubSpot"
    assert hs["kc"].items and any(TOKEN in v for v in hs["kc"].items.values())
    assert db.list_connections() == []                      # no plaintext copy in the database
    # The token goes in the Authorization header and nowhere else.
    assert hs["rec"].calls[0]["url"].endswith("/crm/v3/objects/contacts?limit=1")
    assert hs["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in hs["rec"].calls)


def test_a_wrong_token_is_refused_with_a_clear_message(hs):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("hubspot", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "hubspot" in str(e.value)
    assert WRONG not in str(e.value)                         # the token is not echoed back
    assert hs["kc"].items == {}                              # a refused token is not stored
    assert store.get_account("hubspot")["status"] != "connected"
    assert store.get_account("hubspot")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_app_without_the_scopes_is_refused_with_a_clear_message(hs):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("hubspot", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "hubspot" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert hs["kc"].items == {}
    assert store.get_account("hubspot")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_the_contacts_endpoint_is_the_connection_test(hs):
    base.connect("hubspot", token=TOKEN)
    assert [c["url"] for c in hs["rec"].calls] == [
        "https://api.hubapi.com/crm/v3/objects/contacts?limit=1"]


def test_sync_ingests_contacts_and_deals(hs):
    from ops_dashboard import db
    base.connect("hubspot", token=TOKEN)
    assert base.run_sync("hubspot") == {"fetched": 4, "inserted_or_updated": 4, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {"hubspot/contact/101", "hubspot/contact/102",
                          "hubspot/deal/201", "hubspot/deal/202"}

    title, content, meta = docs["hubspot/contact/101"]
    assert title == "Ana Example · Acme Example"
    assert "HubSpot contact 101" in content
    assert "name: Ana Example" in content and "email: ana@example.test" in content
    assert "company: Acme Example" in content and "lifecycle stage: customer" in content
    assert "created: 2024-01-15" in content and "updated: 2024-02-01" in content
    assert meta["untrusted"] is True and "hubspot" in meta["tags"] and "customer" in meta["tags"]
    assert meta["url"] == "https://api.hubapi.com/crm/v3/objects/contacts/101"

    title, content, meta = docs["hubspot/contact/102"]
    assert title == "Luis Caso · Example SL"
    assert "lifecycle stage: lead" in content

    title, content, meta = docs["hubspot/deal/201"]
    assert title == "Acme — Plan Pro · 1500.00 · closedwon"
    assert "HubSpot deal 201" in content
    assert "name: Acme — Plan Pro" in content and "amount: 1500.00" in content
    assert "stage: closedwon" in content and "close date: 2024-03-01" in content
    assert meta["untrusted"] is True and "closedwon" in meta["tags"]
    assert meta["url"] == "https://api.hubapi.com/crm/v3/objects/deals/201"

    title, content, meta = docs["hubspot/deal/202"]
    assert title == "Example — Renovación · 450.00 · appointmentscheduled"
    assert "amount: 450.00" in content and "close date:" not in content

    # Only the two lists were asked for, and nothing was written upstream.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in hs["rec"].calls]
    contacts = [q for (u, q) in calls if u.path == "/crm/v3/objects/contacts" and q.get("limit") == "25"]
    assert contacts and contacts[0]["properties"] == "firstname,lastname,email,company,lifecyclestage"
    deals = [q for (u, q) in calls if u.path == "/crm/v3/objects/deals"]
    assert deals and deals[0]["limit"] == "25"
    assert deals[0]["properties"] == "dealname,amount,dealstage,closedate"
    assert hs["rec"].writes() == []
    assert base.run_sync("hubspot")["unchanged"] == 4


def test_the_token_never_leaks(hs):
    from ops_dashboard import db
    base.connect("hubspot", token=TOKEN)
    base.run_sync("hubspot")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("hubspot"), ensure_ascii=False)
    assert all(TOKEN not in c["url"] and TOKEN not in str(c["body"]) for c in hs["rec"].calls)


def test_hubspot_is_read_only(hs):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("hubspot")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("hubspot")["has_writes"] is False
    base.connect("hubspot", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("hubspot", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("hubspot")["permission"] == "read"


def test_the_connector_is_in_the_catalog(hs):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("hubspot")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#FF7A59"
    assert spec.allowed_hosts == ("api.hubapi.com",)
    assert "hubspot" in [c.id for c in base.all_connectors()]

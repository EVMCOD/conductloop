"""Pipedrive connector (personal API token): the token lives only in the
keychain, the connection is tested against the CRM, the open deals and the
recent persons become clean untrusted vault documents, and nothing is ever
written to Pipedrive. The token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, pipedrive  # noqa: E402

TOKEN = "pd_10000000_TEST_pipedrive_not_real"
WRONG = "pd_10000000_WRONG_pipedrive_test"
NO_SCOPE = "pd_10000000_NOSCOPE_pipedrive_test"


@pytest.fixture
def pd(tmp_path):
    rec = Recorded.load("pipedrive/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(pipedrive.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        return {r[0]: (r[1], r[2], json.loads(r[3])) for r in conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'pipedrive'")}


def _split(url):
    return urlsplit(url)


def test_the_token_is_kept_in_the_keychain_only(pd):
    from ops_dashboard import db
    base.connect("pipedrive", token=TOKEN)
    assert store.get_account("pipedrive")["status"] == "connected"
    assert store.get_account("pipedrive")["account_label"] == "Ana Example (ana@acme.test)"
    assert pd["kc"].items and any(TOKEN in v for v in pd["kc"].items.values())
    assert db.list_connections() == []                      # no plaintext copy in the database
    # The token goes in the Authorization header and nowhere else.
    assert pd["rec"].calls[0]["url"] == "https://api.pipedrive.com/v1/users/me"
    assert pd["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in pd["rec"].calls)


def test_a_wrong_token_is_refused_with_a_clear_message(pd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("pipedrive", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "pipedrive" in str(e.value)
    assert WRONG not in str(e.value)                         # the token is not echoed back
    assert pd["kc"].items == {}                              # a refused token is not stored
    assert store.get_account("pipedrive")["status"] != "connected"
    assert store.get_account("pipedrive")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(pd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("pipedrive", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "pipedrive" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert pd["kc"].items == {}
    assert store.get_account("pipedrive")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_the_users_endpoint_is_the_connection_test(pd):
    base.connect("pipedrive", token=TOKEN)
    assert [c["url"] for c in pd["rec"].calls] == [
        "https://api.pipedrive.com/v1/users/me"]


def test_sync_ingests_open_deals_and_persons(pd):
    from ops_dashboard import db
    base.connect("pipedrive", token=TOKEN)
    assert base.run_sync("pipedrive") == {"fetched": 4, "inserted_or_updated": 4, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {"pipedrive/deal/501", "pipedrive/deal/502",
                          "pipedrive/person/701", "pipedrive/person/702"}

    title, content, meta = docs["pipedrive/deal/501"]
    assert title == "Acme — Plan Pro · 1500 EUR · open"
    assert "Pipedrive deal 501" in content
    assert "name: Acme — Plan Pro" in content
    assert "value: 1500 EUR" in content
    assert "status: open" in content
    assert "expected close date: 2024-03-01" in content
    assert "organization: Acme Inc" in content
    assert "owner: Ana Example" in content
    assert "notes: Renewal in June" in content
    assert meta["untrusted"] is True
    assert "pipedrive" in meta["tags"] and "deal" in meta["tags"] and "open" in meta["tags"]
    assert meta["url"] == "https://app.pipedrive.com/deal/501"

    title, content, meta = docs["pipedrive/deal/502"]
    assert title == "Example — Renovación · 450 EUR · open"
    assert "value: 450 EUR" in content
    assert "expected close date:" not in content
    assert "notes:" not in content

    title, content, meta = docs["pipedrive/person/701"]
    assert title == "Ana Example · ana@example.test"
    assert "Pipedrive person 701" in content
    assert "name: Ana Example" in content
    assert "email: ana@example.test" in content
    assert "phone: +34 600 000 001" in content
    assert "organization: Acme Inc" in content
    assert meta["untrusted"] is True and "person" in meta["tags"]
    assert meta["url"] == "https://app.pipedrive.com/person/701"

    title, content, meta = docs["pipedrive/person/702"]
    assert title == "Luis Caso · luis@example.test"
    assert "email: luis@example.test" in content
    assert "phone:" not in content

    # Only the two lists were asked for, and nothing was written upstream.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in pd["rec"].calls]
    deals = [q for (u, q) in calls if u.path == "/v1/deals"]
    assert deals and deals[0]["status"] == "open" and deals[0]["limit"] == "25"
    persons = [q for (u, q) in calls if u.path == "/v1/persons"]
    assert persons and persons[0]["limit"] == "25"
    assert pd["rec"].writes() == []
    assert base.run_sync("pipedrive")["unchanged"] == 4


def test_the_token_never_leaks(pd):
    from ops_dashboard import db
    base.connect("pipedrive", token=TOKEN)
    base.run_sync("pipedrive")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("pipedrive"), ensure_ascii=False)
    assert all(TOKEN not in c["url"] and TOKEN not in str(c["body"]) for c in pd["rec"].calls)


def test_pipedrive_is_read_only(pd):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("pipedrive")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("pipedrive")["has_writes"] is False
    base.connect("pipedrive", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("pipedrive", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("pipedrive")["permission"] == "read"


def test_the_connector_is_in_the_catalog(pd):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("pipedrive")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#017737"
    assert spec.allowed_hosts == ("api.pipedrive.com",)
    assert "pipedrive" in [c.id for c in base.all_connectors()]

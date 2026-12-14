"""Customer.io connector (API token): the token lives only in the keychain
and travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/campaigns``, the campaigns and the broadcasts become clean
untrusted vault documents, and nothing is ever written to Customer.io. The
token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, customerio  # noqa: E402

TOKEN = "customerioDummyTokenForTests01"
WRONG = "customerioWrongTokenForTests01"
NO_SCOPE = "customerioNoScopeTokenForTests01"


@pytest.fixture
def ci(tmp_path):
    rec = Recorded.load("customerio/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(customerio.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'customerio'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(ci):
    from ops_dashboard import db
    base.connect("customerio", token=TOKEN)
    assert store.get_account("customerio")["status"] == "connected"
    assert store.get_account("customerio")["account_label"] == "Customer.io (2 campaigns)"
    assert ci["kc"].items and any(TOKEN in v for v in ci["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert ci["rec"].calls[0]["url"] == "https://api.customer.io/v1/campaigns"
    assert ci["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in ci["rec"].calls)


def test_the_campaigns_endpoint_is_the_connection_test(ci):
    base.connect("customerio", token=TOKEN)
    assert [c["url"] for c in ci["rec"].calls] == [
        "https://api.customer.io/v1/campaigns"]


def test_a_wrong_token_is_refused_with_a_clear_message(ci):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("customerio", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "customerio" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert ci["kc"].items == {}                          # a refused token is not stored
    assert store.get_account("customerio")["status"] != "connected"
    assert store.get_account("customerio")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(ci):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("customerio", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "customerio" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert ci["kc"].items == {}
    assert store.get_account("customerio")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(ci):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("customerio", token="this is not a token")
    assert e.value.code == "bad_token"
    assert "this is not a token" not in str(e.value)
    assert ci["kc"].items == {}
    assert ci["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_token_is_refused(ci):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("customerio", token="")
    assert e.value.code == "bad_token"
    assert ci["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_campaigns_and_the_broadcasts(ci):
    from ops_dashboard import db
    base.connect("customerio", token=TOKEN)
    expected = dict(fetched=4, inserted_or_updated=4, unchanged=0)
    assert base.run_sync("customerio") == expected
    docs = _docs(db)
    want = [
        "customerio/campaign/cmp-001",
        "customerio/campaign/cmp-002",
        "customerio/broadcast/bc-001",
        "customerio/broadcast/bc-002",
    ]
    assert set(docs) == set(want)

    title, content, meta = docs["customerio/campaign/cmp-001"]
    assert title == "Onboarding series"
    assert "Customer.io campaign Onboarding series" in content
    assert "id: cmp-001" in content
    assert "type: regular" in content
    assert "created at: 2024-02-01 00:00 UTC" in content
    assert "updated at: 2024-03-01 00:00 UTC" in content
    assert meta["untrusted"] is True
    assert "customerio" in meta["tags"] and "campaign" in meta["tags"]

    title, content, _meta = docs["customerio/campaign/cmp-002"]
    assert title == "Spring sale"
    assert "created at: 2024-04-01 00:00 UTC" in content
    assert "updated at: 2024-05-01 00:00 UTC" in content

    title, content, meta = docs["customerio/broadcast/bc-001"]
    assert title == "March newsletter · sent"
    assert "Customer.io broadcast March newsletter" in content
    assert "id: bc-001" in content
    assert "subject: What is new in March" in content
    assert "state: sent" in content
    assert "campaign: Onboarding series" in content
    assert "segment: seg-001" in content
    assert "recipients: 1240" in content
    assert "delivered: 1231" in content
    assert "created at: 2024-03-01 08:00 UTC" in content
    assert "sent at: 2024-03-01 10:00 UTC" in content
    assert meta["untrusted"] is True
    assert "customerio" in meta["tags"] and "broadcast" in meta["tags"]

    title, content, _meta = docs["customerio/broadcast/bc-002"]
    assert title == "Spring sale teaser · draft"
    assert "state: draft" in content
    assert "campaign: Spring sale" in content
    assert "sent at:" not in content

    # Only the two resources were asked for, and nothing was written
    # upstream.
    assert [c["url"] for c in ci["rec"].calls] == [
        "https://api.customer.io/v1/campaigns",
        "https://api.customer.io/v1/campaigns",
        "https://api.customer.io/v1/broadcasts",
    ]
    assert ci["rec"].writes() == []
    assert base.run_sync("customerio")["unchanged"] == 4


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        if path == "/campaigns":
            return [dict(id=f"c{i}", name=f"Campaign {i}") for i in range(30)]
        return [dict(id=f"b{i}", name=f"Broadcast {i}") for i in range(30)]

    monkeypatch.setattr(customerio, "_get", fake_get)
    items = list(customerio.sync(None, {}))
    assert len([i for i in items if i.kind == "campaign"]) == customerio.CAMPAIGNS_LIMIT
    assert len([i for i in items if i.kind == "broadcast"]) == customerio.BROADCASTS_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(ci):
    from ops_dashboard import db
    base.connect("customerio", token=TOKEN)
    base.run_sync("customerio")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("customerio"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in ci["rec"].calls)
    assert all("token=" not in c["url"] for c in ci["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in ci["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in ci["rec"].calls)


def test_customerio_is_read_only(ci):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("customerio")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("customerio")["has_writes"] is False
    base.connect("customerio", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("customerio", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("customerio")["permission"] == "read"


def test_the_connector_is_in_the_catalog(ci):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("customerio")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#F26E21"
    assert "customerio" in [c.id for c in base.all_connectors()]

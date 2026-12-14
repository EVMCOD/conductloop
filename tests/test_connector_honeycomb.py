"""Honeycomb connector (team API key): the key lives only in the keychain
and travels in the ``X-Honeycomb-Team`` header, the connection is tested
against ``/auth``, the team and its datasets become clean untrusted vault
documents, and nothing is ever written to Honeycomb. The key never leaks.
Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, honeycomb  # noqa: E402

TOKEN = "honeycombDummyTokenForTests01"
WRONG = "honeycombWrongTokenForTests01"
NO_SCOPE = "honeycombNoScopeTokenForTests01"


@pytest.fixture
def hc(tmp_path):
    rec = Recorded.load("honeycomb/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(honeycomb.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'honeycomb'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_key_is_kept_in_the_keychain_only(hc):
    from ops_dashboard import db
    base.connect("honeycomb", token=TOKEN)
    assert store.get_account("honeycomb")["status"] == "connected"
    assert store.get_account("honeycomb")["account_label"] == "Honeycomb (Acme Platform)"
    assert hc["kc"].items and any(TOKEN in v for v in hc["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The key goes in one header of its own and nowhere else.
    assert hc["rec"].calls[0]["url"] == "https://api.honeycomb.io/1/auth"
    assert hc["rec"].calls[0]["headers"]["x-honeycomb-team"] == TOKEN
    assert hc["rec"].calls[0]["auth"] is None            # Honeycomb does not want it there
    assert all(TOKEN not in c["url"] for c in hc["rec"].calls)


def test_the_auth_endpoint_is_the_connection_test(hc):
    base.connect("honeycomb", token=TOKEN)
    assert [c["url"] for c in hc["rec"].calls] == [
        "https://api.honeycomb.io/1/auth"]


def test_a_wrong_key_is_refused_with_a_clear_message(hc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("honeycomb", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "honeycomb" in str(e.value)
    assert WRONG not in str(e.value)                     # the key is not echoed back
    assert hc["kc"].items == {}                          # a refused key is not stored
    assert store.get_account("honeycomb")["status"] != "connected"
    assert store.get_account("honeycomb")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_key_without_permission_is_refused_with_a_clear_message(hc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("honeycomb", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "honeycomb" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert hc["kc"].items == {}
    assert store.get_account("honeycomb")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(hc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("honeycomb", token="this is not a key")
    assert e.value.code == "bad_token"
    assert "this is not a key" not in str(e.value)
    assert hc["kc"].items == {}
    assert hc["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_key_is_refused(hc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("honeycomb", token="")
    assert e.value.code == "bad_token"
    assert hc["kc"].items == {}
    assert _docs(db) == {}


def test_the_credential_is_read_by_the_connector_itself():
    """Honeycomb wants the key in a header of its own: the connector parses
    its own paste and never puts the key in an Authorization header."""
    parts = honeycomb.credential(TOKEN)
    assert parts["api_key"] == TOKEN
    with pytest.raises(ValueError):
        honeycomb.credential("")
    with pytest.raises(ValueError):
        honeycomb.credential("a key with spaces")


def test_sync_ingests_the_team_and_its_datasets(hc):
    from ops_dashboard import db
    base.connect("honeycomb", token=TOKEN)
    expected = dict(fetched=3, inserted_or_updated=3, unchanged=0)
    assert base.run_sync("honeycomb") == expected
    docs = _docs(db)
    want = [
        "honeycomb/team/team-001",
        "honeycomb/dataset/checkout-service",
        "honeycomb/dataset/frontend-events",
    ]
    assert set(docs) == set(want)

    title, content, meta = docs["honeycomb/team/team-001"]
    assert title == "Acme Platform"
    assert "Honeycomb team Acme Platform" in content
    assert "id: team-001" in content
    assert "name: Acme Platform" in content
    assert "type: team" in content
    assert meta["untrusted"] is True
    assert "honeycomb" in meta["tags"] and "team" in meta["tags"]

    title, content, meta = docs["honeycomb/dataset/checkout-service"]
    assert title == "Checkout Service"
    assert "Honeycomb dataset Checkout Service" in content
    assert "slug: checkout-service" in content
    assert "description: Traces of the checkout service" in content
    assert "created at: 2024-01-05 10:00 UTC" in content
    assert "last written: 2024-02-05 09:00 UTC" in content
    assert meta["untrusted"] is True
    assert "honeycomb" in meta["tags"] and "dataset" in meta["tags"]

    title, content, _meta = docs["honeycomb/dataset/frontend-events"]
    assert title == "Frontend Events"
    assert "slug: frontend-events" in content
    assert "created at: 2023-11-11 08:00 UTC" in content
    assert "last written: 2024-02-04 18:30 UTC" in content

    # Only the two resources were asked for, and nothing was written
    # upstream.
    assert [c["url"] for c in hc["rec"].calls] == [
        "https://api.honeycomb.io/1/auth",
        "https://api.honeycomb.io/1/auth",
        "https://api.honeycomb.io/1/datasets",
    ]
    assert hc["rec"].writes() == []
    assert base.run_sync("honeycomb")["unchanged"] == 3


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        if path == "/datasets":
            return [dict(name=f"Dataset {i}", slug=f"dataset-{i}") for i in range(30)]
        return dict(api=dict(id="team-001", name="Acme Platform", type="team"))

    monkeypatch.setattr(honeycomb, "_get", fake_get)
    items = list(honeycomb.sync(None, {}))
    assert len([i for i in items if i.kind == "team"]) == 1
    assert len([i for i in items if i.kind == "dataset"]) == honeycomb.DATASETS_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(hc):
    from ops_dashboard import db
    base.connect("honeycomb", token=TOKEN)
    base.run_sync("honeycomb")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("honeycomb"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in hc["rec"].calls)
    assert all("token=" not in c["url"] for c in hc["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in hc["rec"].calls)
    assert all(c["auth"] is None for c in hc["rec"].calls)
    assert all(c["headers"]["x-honeycomb-team"] == TOKEN for c in hc["rec"].calls)


def test_honeycomb_is_read_only(hc):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("honeycomb")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("honeycomb")["has_writes"] is False
    base.connect("honeycomb", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("honeycomb", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("honeycomb")["permission"] == "read"


def test_the_connector_is_in_the_catalog(hc):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("honeycomb")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#F5A623"
    assert "honeycomb" in [c.id for c in base.all_connectors()]

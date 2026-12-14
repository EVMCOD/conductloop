"""Fly.io connector (API token): the token lives only in the keychain and
travels in the ``Authorization: Bearer`` header, the connection is tested
against ``/v1/apps``, the apps become clean untrusted vault documents, and
nothing is ever written to Fly.io. The token never leaks.
Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, flyio  # noqa: E402

TOKEN = "flyTestTokenNotReal01"
WRONG = "flyWrongTokenNotReal02"
NO_SCOPE = "flyNoOrgTokenNotReal03"

APPS_URL = "https://api.machines.dev/v1/apps?org_slug=personal"
ACME_URL = "https://api.machines.dev/v1/apps?org_slug=acme"


@pytest.fixture
def fy(tmp_path):
    rec = Recorded.load("flyio/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(flyio.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'flyio'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(fy):
    from ops_dashboard import db
    base.connect("flyio", token=TOKEN)
    assert store.get_account("flyio")["status"] == "connected"
    assert store.get_account("flyio")["account_label"] == "Fly.io (personal)"
    assert fy["kc"].items and any(TOKEN in v for v in fy["kc"].items.values())
    assert db.list_connections() == []                     # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert fy["rec"].calls[0]["url"] == APPS_URL
    assert fy["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in fy["rec"].calls)


def test_the_apps_endpoint_is_the_connection_test(fy):
    base.connect("flyio", token=TOKEN)
    assert [c["url"] for c in fy["rec"].calls] == [APPS_URL]


def test_a_wrong_token_is_refused_with_a_clear_message(fy):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("flyio", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "flyio" in str(e.value)
    assert TOKEN not in str(e.value)                       # the token is not echoed back
    assert fy["kc"].items == {}                            # a refused token is not stored
    assert store.get_account("flyio")["status"] != "connected"
    assert store.get_account("flyio")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_that_may_not_read_is_refused_with_a_clear_message(fy):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("flyio", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "flyio" in str(e.value)
    assert TOKEN not in str(e.value)
    assert fy["kc"].items == {}
    assert store.get_account("flyio")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(fy):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("flyio", token="")
    assert e.value.code == "bad_token"
    assert TOKEN not in str(e.value)
    assert fy["kc"].items == {}
    assert _docs(db) == {}
    assert fy["rec"].calls == []                           # nothing was even asked


def test_a_token_with_spaces_is_refused(fy):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("flyio", token=TOKEN + " oops")
    assert e.value.code == "bad_token"
    assert TOKEN not in str(e.value)
    assert fy["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_apps(fy):
    from ops_dashboard import db
    base.connect("flyio", token=TOKEN)
    assert base.run_sync("flyio") == {"fetched": 3, "inserted_or_updated": 3, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "flyio/app/app-1a2b3c4d5e",
        "flyio/app/app-2b3c4d5e6f",
        "flyio/app/app-3c4d5e6f70",
    }

    title, content, meta = docs["flyio/app/app-1a2b3c4d5e"]
    assert title == "storefront"
    assert "Fly.io app: storefront" in content
    assert "id: app-1a2b3c4d5e" in content
    assert "name: storefront" in content
    assert "status: running" in content
    assert "org: personal" in content
    assert "machines: 3" in content
    assert "network: flynet" in content
    assert "updated: 2024-05-02 09:15 UTC" in content
    assert meta["url"] == "https://fly.io/apps/storefront"
    assert meta["untrusted"] is True
    assert "flyio" in meta["tags"] and "app" in meta["tags"]

    _title, content, _meta = docs["flyio/app/app-2b3c4d5e6f"]
    assert "status: stopped" in content
    assert "network:" not in content                        # a network that is off is not kept
    assert "machines:" not in content                      # no machines, no line
    assert "updated: 2024-04-11 14:05 UTC" in content

    _title, content, _meta = docs["flyio/app/app-3c4d5e6f70"]
    assert "status: deployed" in content
    assert "machines: 2" in content
    assert "network: flynet" in content

    # Only the apps were asked for, and nothing was written upstream.
    assert [c["url"] for c in fy["rec"].calls] == [APPS_URL, APPS_URL]
    assert fy["rec"].writes() == []
    assert base.run_sync("flyio")["unchanged"] == 3


def test_the_organization_comes_from_the_settings(fy):
    """The organization is configuration, not part of the token: it is read
    from the connector's own settings and travels in the query string."""
    from ops_dashboard import db
    base.save_config("flyio", {"org_slug": "acme"})
    base.connect("flyio", token=TOKEN)
    assert [c["url"] for c in fy["rec"].calls] == [ACME_URL]
    base.run_sync("flyio")
    docs = _docs(db)
    assert set(docs) == {"flyio/app/app-9z8y7x6w5v"}
    _title, content, _meta = docs["flyio/app/app-9z8y7x6w5v"]
    assert "org: acme" in content
    assert "machines: 4" in content
    assert all("org_slug=acme" in c["url"] for c in fy["rec"].calls)


def test_the_reads_are_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More apps than the cap allows: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    apps = [dict(id="app-" + str(i), name="App " + str(i), status="running")
            for i in range(flyio.LIMIT + 1)]

    monkeypatch.setattr(flyio, "_get", lambda _c, _path, _params=None: apps)
    items = list(flyio.sync(None, {}))
    assert len([i for i in items if i.kind == "app"]) == flyio.LIMIT
    assert items[-1] is base.PARTIAL


def test_the_token_never_leaks(fy):
    from ops_dashboard import db
    base.connect("flyio", token=TOKEN)
    base.run_sync("flyio")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("flyio"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in fy["rec"].calls)
    assert all("token=" not in c["url"] for c in fy["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in fy["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in fy["rec"].calls)


def test_flyio_is_read_only(fy):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("flyio")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("flyio")["has_writes"] is False
    base.connect("flyio", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("flyio", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("flyio")["permission"] == "read"


def test_the_connector_is_in_the_catalog(fy):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("flyio")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#7C3AED"
    assert "flyio" in [c.id for c in base.all_connectors()]

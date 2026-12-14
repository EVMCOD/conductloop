"""Netlify connector (personal access token): the token lives only in the
keychain and travels in the ``Authorization: Bearer`` header, the connection
is tested against ``/api/v1/user``, the sites become clean untrusted vault
documents, and nothing is ever written to Netlify. The token never leaks.
Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, netlify  # noqa: E402

TOKEN = "netlifyTestTokenNotReal01"
WRONG = "netlifyWrongTokenNotReal02"
NO_SCOPE = "netlifyNoScopeTokenNotReal03"

ME_URL = "https://api.netlify.com/api/v1/user"
SITES_URL = "https://api.netlify.com/api/v1/sites?per_page=25"


@pytest.fixture
def nf(tmp_path):
    rec = Recorded.load("netlify/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(netlify.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'netlify'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(nf):
    from ops_dashboard import db
    base.connect("netlify", token=TOKEN)
    assert store.get_account("netlify")["status"] == "connected"
    assert store.get_account("netlify")["account_label"] == "Ana Example (ana@example.test)"
    assert nf["kc"].items and any(TOKEN in v for v in nf["kc"].items.values())
    assert db.list_connections() == []                     # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert nf["rec"].calls[0]["url"] == ME_URL
    assert nf["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in nf["rec"].calls)


def test_the_user_endpoint_is_the_connection_test(nf):
    base.connect("netlify", token=TOKEN)
    assert [c["url"] for c in nf["rec"].calls] == [ME_URL]


def test_a_wrong_token_is_refused_with_a_clear_message(nf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("netlify", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "netlify" in str(e.value)
    assert TOKEN not in str(e.value)                        # the token is not echoed back
    assert nf["kc"].items == {}                             # a refused token is not stored
    assert store.get_account("netlify")["status"] != "connected"
    assert store.get_account("netlify")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_that_may_not_read_is_refused_with_a_clear_message(nf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("netlify", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "netlify" in str(e.value)
    assert TOKEN not in str(e.value)
    assert nf["kc"].items == {}
    assert store.get_account("netlify")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(nf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("netlify", token="")
    assert e.value.code == "bad_token"
    assert TOKEN not in str(e.value)
    assert nf["kc"].items == {}
    assert _docs(db) == {}
    assert nf["rec"].calls == []                            # nothing was even asked


def test_a_token_with_spaces_is_refused(nf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("netlify", token=TOKEN + " oops")
    assert e.value.code == "bad_token"
    assert TOKEN not in str(e.value)
    assert nf["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_sites(nf):
    from ops_dashboard import db
    base.connect("netlify", token=TOKEN)
    assert base.run_sync("netlify") == {"fetched": 3, "inserted_or_updated": 3, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "netlify/site/site_9a1b2c",
        "netlify/site/site_3d4e5f",
        "netlify/site/site_7g8h9i",
    }

    title, content, meta = docs["netlify/site/site_9a1b2c"]
    assert title == "acme-dashboard"
    assert "Netlify site: acme-dashboard" in content
    assert "id: site_9a1b2c" in content
    assert "name: acme-dashboard" in content
    assert "url: https://acme-dashboard.netlify.app" in content
    assert "custom_domain: www.acme.example" in content
    assert "state: current" in content
    assert "updated: 2024-05-02 09:15 UTC" in content
    assert meta["url"] == "https://acme-dashboard.netlify.app"
    assert meta["untrusted"] is True
    assert "netlify" in meta["tags"] and "site" in meta["tags"]

    _title, content, _meta = docs["netlify/site/site_3d4e5f"]
    assert "custom_domain: docs.example.com" in content      # a domain without scheme is kept
    assert "updated: 2024-04-11 14:05 UTC" in content

    _title, content, _meta = docs["netlify/site/site_7g8h9i"]
    assert "state: new" in content
    assert "custom_domain:" not in content                    # an empty domain is not kept

    # Only the user and the sites were asked for, and nothing was written
    # upstream.
    assert [c["url"] for c in nf["rec"].calls] == [ME_URL, SITES_URL]
    assert nf["rec"].writes() == []
    assert base.run_sync("netlify")["unchanged"] == 3


def test_the_reads_are_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More sites than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    sites = [dict(id="site_" + str(i), name="Site " + str(i), state="current")
             for i in range(netlify.LIMIT + 1)]

    monkeypatch.setattr(netlify, "_get", lambda _c, _path, _params=None: sites)
    items = list(netlify.sync(None, {}))
    assert len([i for i in items if i.kind == "site"]) == netlify.LIMIT
    assert items[-1] is base.PARTIAL


def test_the_token_never_leaks(nf):
    from ops_dashboard import db
    base.connect("netlify", token=TOKEN)
    base.run_sync("netlify")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("netlify"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in nf["rec"].calls)
    assert all("token=" not in c["url"] for c in nf["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in nf["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in nf["rec"].calls)


def test_netlify_is_read_only(nf):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("netlify")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("netlify")["has_writes"] is False
    base.connect("netlify", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("netlify", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("netlify")["permission"] == "read"


def test_the_connector_is_in_the_catalog(nf):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("netlify")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#0E1E25"
    assert "netlify" in [c.id for c in base.all_connectors()]

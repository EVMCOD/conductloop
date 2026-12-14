"""DigitalOcean connector (personal access token): the token lives only in the
keychain and travels in the ``Authorization: Bearer`` header, the connection
is tested against ``/v2/account``, the droplets and the App Platform apps
become clean untrusted vault documents, and nothing is ever written to
DigitalOcean. The token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, digitalocean  # noqa: E402

TOKEN = "digitaloceanTestTokenNotReal01"
WRONG = "digitaloceanWrongTokenNotReal02"
NO_SCOPE = "digitaloceanNoScopeTokenNotReal03"

ACCOUNT_URL = "https://api.digitalocean.com/v2/account"
DROPLETS_URL = "https://api.digitalocean.com/v2/droplets?per_page=25"
APPS_URL = "https://api.digitalocean.com/v2/apps?per_page=25"


@pytest.fixture
def do(tmp_path):
    rec = Recorded.load("digitalocean/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(digitalocean.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'digitalocean'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(do):
    from ops_dashboard import db
    base.connect("digitalocean", token=TOKEN)
    assert store.get_account("digitalocean")["status"] == "connected"
    assert store.get_account("digitalocean")["account_label"] == "ana@example.test"
    assert do["kc"].items and any(TOKEN in v for v in do["kc"].items.values())
    assert db.list_connections() == []                     # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert do["rec"].calls[0]["url"] == ACCOUNT_URL
    assert do["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in do["rec"].calls)


def test_the_account_endpoint_is_the_connection_test(do):
    base.connect("digitalocean", token=TOKEN)
    assert [c["url"] for c in do["rec"].calls] == [ACCOUNT_URL]


def test_a_wrong_token_is_refused_with_a_clear_message(do):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("digitalocean", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "digitalocean" in str(e.value)
    assert TOKEN not in str(e.value)                        # the token is not echoed back
    assert do["kc"].items == {}                             # a refused token is not stored
    assert store.get_account("digitalocean")["status"] != "connected"
    assert store.get_account("digitalocean")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_that_may_not_read_is_refused_with_a_clear_message(do):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("digitalocean", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "digitalocean" in str(e.value)
    assert TOKEN not in str(e.value)
    assert do["kc"].items == {}
    assert store.get_account("digitalocean")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(do):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("digitalocean", token="")
    assert e.value.code == "bad_token"
    assert TOKEN not in str(e.value)
    assert do["kc"].items == {}
    assert _docs(db) == {}
    assert do["rec"].calls == []                            # nothing was even asked


def test_a_token_with_spaces_is_refused(do):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("digitalocean", token=TOKEN + " oops")
    assert e.value.code == "bad_token"
    assert TOKEN not in str(e.value)
    assert do["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_droplets_and_the_apps(do):
    from ops_dashboard import db
    base.connect("digitalocean", token=TOKEN)
    assert base.run_sync("digitalocean") == {"fetched": 5, "inserted_or_updated": 5, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "digitalocean/droplet/3164444",
        "digitalocean/droplet/3164445",
        "digitalocean/droplet/3164446",
        "digitalocean/app/b6f1d2c3-4e5a-4f6b-8c9d-0e1f2a3b4c5d",
        "digitalocean/app/a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5e",
    }

    title, content, meta = docs["digitalocean/droplet/3164444"]
    assert title == "web-1"
    assert "DigitalOcean droplet: web-1" in content
    assert "id: 3164444" in content
    assert "status: active" in content
    assert "region: fra1" in content
    assert "size: s-1vcpu-1gb" in content
    assert "image: ubuntu-22-04-x64" in content
    assert "ip: 203.0.113.10, 10.10.0.1" in content        # the public address comes first
    assert "tags: web, prod" in content
    assert "created: 2024-05-02 09:15 UTC" in content
    assert meta["url"] == "https://cloud.digitalocean.com/droplets/3164444"
    assert meta["untrusted"] is True
    assert "digitalocean" in meta["tags"] and "droplet" in meta["tags"]

    _title, content, _meta = docs["digitalocean/droplet/3164445"]
    assert "status: off" in content
    assert "ip: 10.20.0.2" in content                        # a private address is kept too
    assert "tags:" not in content                            # no tags, no line

    _title, content, _meta = docs["digitalocean/droplet/3164446"]
    assert "region: ams3" in content
    assert "tags: data" in content

    title, content, meta = docs["digitalocean/app/b6f1d2c3-4e5a-4f6b-8c9d-0e1f2a3b4c5d"]
    assert title == "acme-storefront"
    assert "DigitalOcean app: acme-storefront" in content
    assert "id: b6f1d2c3-4e5a-4f6b-8c9d-0e1f2a3b4c5d" in content
    assert "region: lon" in content
    assert "domain: storefront.acme.example" in content
    assert "services: web" in content
    assert "deployment: ACTIVE" in content
    assert "updated: 2024-06-11 09:30 UTC" in content
    assert meta["url"] == "https://acme-storefront-abc123.ondigitalocean.app"
    assert meta["untrusted"] is True
    assert "digitalocean" in meta["tags"] and "app" in meta["tags"]

    _title, content, meta = docs["digitalocean/app/a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5e"]
    assert "name: acme-api" in content
    assert "domain:" not in content                          # an app without a domain
    assert "deployment:" not in content                      # and without a live deployment
    assert meta["url"] == ""

    # Only the account, the droplets and the apps were asked for, and nothing
    # was written upstream.
    assert [c["url"] for c in do["rec"].calls] == [ACCOUNT_URL, DROPLETS_URL, APPS_URL]
    assert do["rec"].writes() == []
    assert base.run_sync("digitalocean")["unchanged"] == 5


def test_the_reads_are_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More droplets (and apps) than the cap allows: the read stops at the
    cap and the sync says it did not finish, so nothing is pruned as if the
    set were complete."""
    droplets = [dict(id=str(1000 + i), name=f"Droplet {i}", status="active")
                for i in range(digitalocean.LIMIT + 1)]
    apps = [dict(id=f"app-{i}", spec=dict(name=f"App {i}")) for i in range(digitalocean.LIMIT + 1)]

    def fake_get(_c, path, _params=None):
        return dict(droplets=droplets) if path == "/droplets" else dict(apps=apps)

    monkeypatch.setattr(digitalocean, "_get", fake_get)
    items = list(digitalocean.sync(None, {}))
    assert len([i for i in items if i.kind == "droplet"]) == digitalocean.LIMIT
    assert len([i for i in items if i.kind == "app"]) == digitalocean.LIMIT
    assert items[-1] is base.PARTIAL


def test_the_token_never_leaks(do):
    from ops_dashboard import db
    base.connect("digitalocean", token=TOKEN)
    base.run_sync("digitalocean")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("digitalocean"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in do["rec"].calls)
    assert all("token=" not in c["url"] for c in do["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in do["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in do["rec"].calls)


def test_digitalocean_is_read_only(do):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("digitalocean")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("digitalocean")["has_writes"] is False
    base.connect("digitalocean", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("digitalocean", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("digitalocean")["permission"] == "read"


def test_the_connector_is_in_the_catalog(do):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("digitalocean")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#0080FF"
    assert "digitalocean" in [c.id for c in base.all_connectors()]

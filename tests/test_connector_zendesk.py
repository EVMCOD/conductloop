"""Zendesk connector (subdomain + email + API token): the credential lives
only in the keychain and travels in Zendesk's own Basic Authorization header
(``<email>/token:<api_token>``), the connection is tested against
``/api/v2/users/me.json``, the recent tickets become clean untrusted vault
documents, and nothing is ever written to Zendesk. The credential never
leaks. Recorded responses, no network."""
from __future__ import annotations

import base64
import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, zendesk  # noqa: E402

DESK = "acme.zendesk.com"
EMAIL = "ana@example.test"
TOKEN = "zendesk-token-not-real"
WRONG = "zendesk-token-wrong"
NO_SCOPE = "zendesk-token-no-scope"
CREDENTIAL = f"{DESK}|{EMAIL}:{TOKEN}"
WRONG_CREDENTIAL = f"{DESK}|{EMAIL}:{WRONG}"
NO_SCOPE_CREDENTIAL = f"{DESK}|{EMAIL}:{NO_SCOPE}"
HEADER = "Basic " + base64.b64encode(f"{EMAIL}/token:{TOKEN}".encode()).decode()


@pytest.fixture
def zd(tmp_path):
    rec = Recorded.load("zendesk/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(zendesk.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'zendesk'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def _split(url):
    return urlsplit(url)


def test_the_credential_is_kept_in_the_keychain_only(zd):
    from ops_dashboard import db
    base.connect("zendesk", token=CREDENTIAL)
    assert store.get_account("zendesk")["status"] == "connected"
    assert store.get_account("zendesk")["account_label"] == "Ana Example (acme.zendesk.com)"
    assert zd["kc"].items and any(CREDENTIAL in v for v in zd["kc"].items.values())
    assert db.list_connections() == []                    # no plaintext copy in the database
    # The credential goes in the Authorization header and nowhere else.
    assert zd["rec"].calls[0]["url"] == "https://acme.zendesk.com/api/v2/users/me.json"
    assert zd["rec"].calls[0]["auth"] == HEADER
    assert all(CREDENTIAL not in c["url"] for c in zd["rec"].calls)
    assert all(TOKEN not in c["url"] for c in zd["rec"].calls)


def test_a_wrong_credential_is_refused_with_a_clear_message(zd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("zendesk", token=WRONG_CREDENTIAL)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "zendesk" in str(e.value)
    assert WRONG not in str(e.value)                      # the token is not echoed back
    assert zd["kc"].items == {}                           # a refused credential is not stored
    assert store.get_account("zendesk")["status"] != "connected"
    assert store.get_account("zendesk")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_account_without_permission_is_refused_with_a_clear_message(zd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("zendesk", token=NO_SCOPE_CREDENTIAL)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "zendesk" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert zd["kc"].items == {}
    assert store.get_account("zendesk")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_credential_the_connector_cannot_read_is_refused(zd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("zendesk", token=f"{EMAIL}:{TOKEN}")        # no subdomain in the paste
    assert e.value.code == "bad_token"
    assert TOKEN not in str(e.value)
    with pytest.raises(actions.ActionError) as e:
        base.connect("zendesk", token="notes.example.test|" + f"{EMAIL}:{TOKEN}")
    assert e.value.code == "bad_token"                           # not a Zendesk desk
    assert TOKEN not in str(e.value)
    assert zd["kc"].items == {}
    assert _docs(db) == {}


def test_the_users_me_endpoint_is_the_connection_test(zd):
    base.connect("zendesk", token=CREDENTIAL)
    assert [c["url"] for c in zd["rec"].calls] == [
        "https://acme.zendesk.com/api/v2/users/me.json"]


def test_the_full_desk_url_is_accepted_as_the_subdomain(zd):
    base.connect("zendesk", token=f"https://{DESK}|{EMAIL}:{TOKEN}")
    assert zd["rec"].calls[0]["url"] == "https://acme.zendesk.com/api/v2/users/me.json"
    assert store.get_account("zendesk")["status"] == "connected"


def test_sync_ingests_the_recent_tickets(zd):
    from ops_dashboard import db
    base.connect("zendesk", token=CREDENTIAL)
    assert base.run_sync("zendesk") == {"fetched": 2, "inserted_or_updated": 2, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {"zendesk/ticket/8401", "zendesk/ticket/8402"}

    title, content, meta = docs["zendesk/ticket/8401"]
    assert title == "8401 · Login is broken on mobile"
    assert "Zendesk ticket 8401" in content
    assert "subject: Login is broken on mobile" in content
    assert "status: open" in content and "priority: high" in content
    assert "requester: Ana Example (ana@example.test)" in content
    assert "created: 2024-05-01" in content and "updated: 2024-05-02" in content
    assert "tags: login, mobile" in content
    assert "description: The session closes when I open the menu on Android 14." in content
    assert meta["untrusted"] is True
    assert "zendesk" in meta["tags"] and "ticket" in meta["tags"]
    assert "open" in meta["tags"] and "high" in meta["tags"]
    assert meta["url"] == "https://acme.zendesk.com/agent/tickets/8401"

    title, content, meta = docs["zendesk/ticket/8402"]
    assert title == "8402 · Renovación del contrato — Example SL"
    assert "status: pending" in content
    assert "priority:" not in content                        # no priority: nothing to show
    assert "requester: Luis Caso (luis@example.test)" in content
    assert "updated: 2024-04-29" in content
    assert "description:" not in content                     # empty body: nothing to show
    assert meta["untrusted"] is True and "pending" in meta["tags"]

    # Only the tickets were asked for, and nothing was written upstream.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in zd["rec"].calls]
    tickets = [q for (u, q) in calls if u.path == "/api/v2/tickets.json"]
    assert tickets and tickets[0]["per_page"] == "25"
    assert zd["rec"].writes() == []
    assert base.run_sync("zendesk")["unchanged"] == 2


def test_the_credential_never_leaks(zd):
    from ops_dashboard import db
    base.connect("zendesk", token=CREDENTIAL)
    base.run_sync("zendesk")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert CREDENTIAL not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("zendesk"), ensure_ascii=False)
    for call in zd["rec"].calls:
        assert TOKEN not in call["url"]
        assert TOKEN not in str(call["body"])
        assert call["auth"] == HEADER                       # only the derived header travels


def test_zendesk_is_read_only(zd):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("zendesk")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]      # no write action at all
    assert base.view("zendesk")["has_writes"] is False
    base.connect("zendesk", token=CREDENTIAL)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("zendesk", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("zendesk")["permission"] == "read"


def test_the_connector_is_in_the_catalog(zd):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("zendesk")
    assert spec is not None
    assert spec.description and spec.description_es            # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#03363D"
    assert spec.allowed_hosts == ("*.zendesk.com",)
    assert "zendesk" in [c.id for c in base.all_connectors()]

"""Freshdesk connector (subdomain + API key): the credential lives only in
the keychain and travels in Freshdesk's own Basic Authorization header
(``<api_key>:X``), the connection is tested against ``/api/v2/agents/me``,
the recent tickets become clean untrusted vault documents, and nothing is
ever written to Freshdesk. The credential never leaks. Recorded responses,
no network."""
from __future__ import annotations

import base64
import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, freshdesk  # noqa: E402

DESK = "acme.freshdesk.com"
# Fake keys: alphanumeric words, long enough to be a key and short enough
# that no secret scanner mistakes them for one.
API_KEY = "freshdeskApiKeyNotReal01"
WRONG = "freshdeskWrongApiKeyNotReal02"
NO_SCOPE = "freshdeskNoScopeApiKeyNotReal03"
CREDENTIAL = f"{DESK}|{API_KEY}"
WRONG_CREDENTIAL = f"{DESK}|{WRONG}"
NO_SCOPE_CREDENTIAL = f"{DESK}|{NO_SCOPE}"
HEADER = "Basic " + base64.b64encode(f"{API_KEY}:X".encode()).decode()

ME = "https://acme.freshdesk.com/api/v2/agents/me"
TICKETS = "https://acme.freshdesk.com/api/v2/tickets?per_page=25"


@pytest.fixture
def fd(tmp_path):
    rec = Recorded.load("freshdesk/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(freshdesk.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'freshdesk'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def _split(url):
    return urlsplit(url)


def test_the_credential_is_kept_in_the_keychain_only(fd):
    from ops_dashboard import db
    base.connect("freshdesk", token=CREDENTIAL)
    assert store.get_account("freshdesk")["status"] == "connected"
    assert store.get_account("freshdesk")["account_label"] == "Ana Example (acme.freshdesk.com)"
    assert fd["kc"].items and any(CREDENTIAL in v for v in fd["kc"].items.values())
    assert db.list_connections() == []                    # no plaintext copy in the database
    # The credential goes in the Authorization header and nowhere else.
    assert fd["rec"].calls[0]["url"] == ME
    assert fd["rec"].calls[0]["auth"] == HEADER
    assert all(CREDENTIAL not in c["url"] for c in fd["rec"].calls)
    assert all(API_KEY not in c["url"] for c in fd["rec"].calls)


def test_the_agents_me_endpoint_is_the_connection_test(fd):
    base.connect("freshdesk", token=CREDENTIAL)
    assert [c["url"] for c in fd["rec"].calls] == [ME]
    assert fd["rec"].calls[0]["method"] == "GET"


def test_a_wrong_credential_is_refused_with_a_clear_message(fd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("freshdesk", token=WRONG_CREDENTIAL)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "freshdesk" in str(e.value)
    assert WRONG not in str(e.value)                      # the key is not echoed back
    assert fd["kc"].items == {}                           # a refused credential is not stored
    assert store.get_account("freshdesk")["status"] != "connected"
    assert store.get_account("freshdesk")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_account_without_permission_is_refused_with_a_clear_message(fd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("freshdesk", token=NO_SCOPE_CREDENTIAL)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "freshdesk" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert fd["kc"].items == {}
    assert store.get_account("freshdesk")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_credential_the_connector_cannot_read_is_refused(fd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("freshdesk", token=API_KEY)           # no subdomain in the paste
    assert e.value.code == "bad_token"
    assert API_KEY not in str(e.value)
    with pytest.raises(actions.ActionError) as e:
        base.connect("freshdesk", token="notes.example.test|" + API_KEY)
    assert e.value.code == "bad_token"                    # not a Freshdesk desk
    assert API_KEY not in str(e.value)
    assert fd["kc"].items == {}
    assert _docs(db) == {}


def test_the_full_desk_url_is_accepted_as_the_subdomain(fd):
    base.connect("freshdesk", token=f"https://{DESK}|{API_KEY}")
    assert fd["rec"].calls[0]["url"] == ME
    assert store.get_account("freshdesk")["status"] == "connected"


def test_sync_ingests_the_recent_tickets(fd):
    from ops_dashboard import db
    base.connect("freshdesk", token=CREDENTIAL)
    assert base.run_sync("freshdesk") == {"fetched": 3, "inserted_or_updated": 3, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "freshdesk/ticket/8401",
        "freshdesk/ticket/8402",
        "freshdesk/ticket/8403",
    }

    title, content, meta = docs["freshdesk/ticket/8401"]
    assert title == "8401 · Login is broken on mobile"
    assert "Freshdesk ticket 8401" in content
    assert "subject: Login is broken on mobile" in content
    assert "status: open" in content and "priority: high" in content
    assert "type: Question" in content
    assert "created: 2024-05-01" in content and "updated: 2024-05-02" in content
    assert "tags: login, mobile" in content
    assert "description: The session closes when I open the menu on Android 14." in content
    assert meta["untrusted"] is True
    assert "freshdesk" in meta["tags"] and "ticket" in meta["tags"]
    assert "open" in meta["tags"] and "high" in meta["tags"]
    assert meta["url"] == "https://acme.freshdesk.com/agent/tickets/8401"

    title, content, meta = docs["freshdesk/ticket/8402"]
    assert title == "8402 · Renovación del contrato — Example SL"
    assert "status: pending" in content
    assert "priority: low" in content
    assert "updated: 2024-04-29" in content
    assert "description:" not in content                    # empty body: nothing to show
    assert meta["untrusted"] is True and "pending" in meta["tags"]

    title, content, meta = docs["freshdesk/ticket/8403"]
    assert "status: closed" in content
    assert "priority: medium" in content
    assert "description: Please send the invoice for March." in content   # no markup
    assert meta["untrusted"] is True and "closed" in meta["tags"]

    # Only the tickets were asked for, and nothing was written upstream.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in fd["rec"].calls]
    tickets = [q for (u, q) in calls if u.path == "/api/v2/tickets"]
    assert tickets and tickets[0]["per_page"] == "25"
    assert fd["rec"].writes() == []
    assert base.run_sync("freshdesk")["unchanged"] == 3


def test_the_credential_never_leaks(fd):
    from ops_dashboard import db
    base.connect("freshdesk", token=CREDENTIAL)
    base.run_sync("freshdesk")
    docs = _docs(db)
    assert API_KEY not in json.dumps(docs, ensure_ascii=False)
    assert CREDENTIAL not in json.dumps(docs, ensure_ascii=False)
    assert API_KEY not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert API_KEY not in json.dumps(base.load_state("freshdesk"), ensure_ascii=False)
    for call in fd["rec"].calls:
        assert API_KEY not in call["url"]
        assert API_KEY not in str(call["body"])
        assert call["auth"] == HEADER                       # only the derived header travels


def test_freshdesk_is_read_only(fd):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("freshdesk")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]      # no write action at all
    assert base.view("freshdesk")["has_writes"] is False
    base.connect("freshdesk", token=CREDENTIAL)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("freshdesk", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("freshdesk")["permission"] == "read"


def test_the_connector_is_in_the_catalog(fd):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("freshdesk")
    assert spec is not None
    assert spec.description and spec.description_es            # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#00C39C"
    assert spec.allowed_hosts == ("*.freshdesk.com",)
    assert "freshdesk" in [c.id for c in base.all_connectors()]

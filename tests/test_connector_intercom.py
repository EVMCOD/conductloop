"""Intercom connector (Access Token): the token lives only in the keychain,
the connection is tested against the API, the recent conversations and the
recent contacts become clean untrusted vault documents, and nothing is ever
written to Intercom. The token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, intercom  # noqa: E402

TOKEN = "int_10000000_TEST_intercom_not_real"
WRONG = "int_10000000_WRONG_intercom_test"
NO_SCOPE = "int_10000000_NOSCOPE_intercom_test"


@pytest.fixture
def ic(tmp_path):
    rec = Recorded.load("intercom/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(intercom.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        return {r[0]: (r[1], r[2], json.loads(r[3])) for r in conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'intercom'")}


def _split(url):
    return urlsplit(url)


def test_the_token_is_kept_in_the_keychain_only(ic):
    from ops_dashboard import db
    base.connect("intercom", token=TOKEN)
    assert store.get_account("intercom")["status"] == "connected"
    assert store.get_account("intercom")["account_label"] == "Ana Example (ana@acme.test)"
    assert ic["kc"].items and any(TOKEN in v for v in ic["kc"].items.values())
    assert db.list_connections() == []                      # no plaintext copy in the database
    # The token goes in the Authorization header and nowhere else.
    assert ic["rec"].calls[0]["url"] == "https://api.intercom.io/me"
    assert ic["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert ic["rec"].calls[0]["headers"]["accept"] == "application/json"
    assert all(TOKEN not in c["url"] for c in ic["rec"].calls)


def test_a_wrong_token_is_refused_with_a_clear_message(ic):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("intercom", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "intercom" in str(e.value)
    assert WRONG not in str(e.value)                         # the token is not echoed back
    assert ic["kc"].items == {}                              # a refused token is not stored
    assert store.get_account("intercom")["status"] != "connected"
    assert store.get_account("intercom")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(ic):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("intercom", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "intercom" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert ic["kc"].items == {}
    assert store.get_account("intercom")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_the_me_endpoint_is_the_connection_test(ic):
    base.connect("intercom", token=TOKEN)
    assert [c["url"] for c in ic["rec"].calls] == [
        "https://api.intercom.io/me"]


def test_sync_ingests_conversations_and_contacts(ic):
    from ops_dashboard import db
    base.connect("intercom", token=TOKEN)
    assert base.run_sync("intercom") == {"fetched": 4, "inserted_or_updated": 4, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {"intercom/conversation/9001", "intercom/conversation/9002",
                         "intercom/contact/5ba682d23d7cf92bef87bfd4",
                         "intercom/contact/5ba682d23d7cf92bef87bfd5"}

    title, content, meta = docs["intercom/conversation/9001"]
    assert title == "Order not delivered · open"
    assert "Intercom conversation 9001" in content
    assert "title: Order not delivered" in content
    assert "contact: Luis Caso" in content
    assert "email: luis@example.test" in content
    assert "assignee: Ana Example" in content
    assert "state: open" in content
    assert "tags: Shipping, VIP" in content
    assert "created: 2015-09-02" in content
    assert "updated: 2015-09-04" in content
    # The body arrives as HTML; the document holds readable text, not markup.
    assert "message: Hi, my order 1234 never arrived." in content
    assert "<b>" not in content and "<p>" not in content
    assert meta["untrusted"] is True
    assert "intercom" in meta["tags"] and "conversation" in meta["tags"] and "open" in meta["tags"]
    assert meta["url"] == "https://api.intercom.io/conversations/9001"

    title, content, meta = docs["intercom/conversation/9002"]
    assert title == "Thanks, the refund is on the way. · closed"
    assert "state: closed" in content
    assert "contact: Marta Ruiz" in content
    assert "assignee: Luis Caso" in content                 # the teammate, no assignee
    assert "title:" not in content                          # no title: the text is the title
    assert "tags:" not in content                           # no tags upstream
    assert meta["untrusted"] is True and "closed" in meta["tags"]

    title, content, meta = docs["intercom/contact/5ba682d23d7cf92bef87bfd4"]
    assert title == "Luis Caso · luis@example.test"
    assert "Intercom contact 5ba682d23d7cf92bef87bfd4" in content
    assert "name: Luis Caso" in content
    assert "email: luis@example.test" in content
    assert "role: user" in content
    assert "signed up: 2015-09-02" in content
    assert "last seen: 2015-09-03" in content
    assert "tags: Shipping" in content
    assert meta["untrusted"] is True and "contact" in meta["tags"]
    assert meta["url"] == "https://api.intercom.io/contacts/5ba682d23d7cf92bef87bfd4"

    title, content, meta = docs["intercom/contact/5ba682d23d7cf92bef87bfd5"]
    assert title == "Marta Ruiz · marta@example.test"
    assert "role: lead" in content
    assert "last seen:" not in content                       # never seen: no date to show

    # Only the two lists were asked for, and nothing was written upstream.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in ic["rec"].calls]
    conversations = [q for (u, q) in calls if u.path == "/conversations"]
    assert conversations and conversations[0]["per_page"] == "25"
    contacts = [q for (u, q) in calls if u.path == "/contacts"]
    assert contacts and contacts[0]["per_page"] == "25"
    assert ic["rec"].writes() == []
    assert base.run_sync("intercom")["unchanged"] == 4


def test_the_token_never_leaks(ic):
    from ops_dashboard import db
    base.connect("intercom", token=TOKEN)
    base.run_sync("intercom")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("intercom"), ensure_ascii=False)
    assert all(TOKEN not in c["url"] and TOKEN not in str(c["body"]) for c in ic["rec"].calls)


def test_intercom_is_read_only(ic):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("intercom")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("intercom")["has_writes"] is False
    base.connect("intercom", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("intercom", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("intercom")["permission"] == "read"


def test_the_connector_is_in_the_catalog(ic):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("intercom")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#1F8DED"
    assert spec.allowed_hosts == ("api.intercom.io",)
    assert "intercom" in [c.id for c in base.all_connectors()]

"""Mailchimp connector (API key): the key lives only in the keychain and
travels in the ``Authorization: Basic`` header, the datacenter of the key
decides the host, the connection is tested against ``/3.0/ping``, the
audiences and the campaigns become clean untrusted vault documents, and
nothing is ever written to Mailchimp. The key never leaks. Recorded
responses, no network."""
from __future__ import annotations

import base64
import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, mailchimp  # noqa: E402

KEY = "mailchimpDummyKeyForTests01"
TOKEN = KEY + "-us7"
WRONG = "mailchimpWrongKeyForTests02-us7"
NO_SCOPE = "mailchimpNoScopeKeyForTests03-us7"     # accepted, but it may not read
OTHER_DC = KEY + "-eu1"                                # a datacenter that does not answer
NO_DATACENTER = KEY                       # no «-<dc>» suffix at all
BAD_DATACENTER = KEY + "-notadc"          # a suffix that is not a datacenter

PING = "https://us7.api.mailchimp.com/3.0/ping"
LISTS = "https://us7.api.mailchimp.com/3.0/lists?count=25"
CAMPAIGNS = ("https://us7.api.mailchimp.com/3.0/campaigns"
             "?count=25&sort_field=send_time&sort_dir=DESC")


def _auth(key: str) -> str:
    return "Basic " + base64.b64encode(f"anystring:{key}".encode()).decode("ascii")


AUTH = _auth(KEY)
WRONG_AUTH = _auth("ffffffffffffffffffffffffffffffff")


@pytest.fixture
def mc(tmp_path):
    rec = Recorded.load("mailchimp/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(mailchimp.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'mailchimp'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_key_is_kept_in_the_keychain_only(mc):
    from ops_dashboard import db
    base.connect("mailchimp", token=TOKEN)
    assert store.get_account("mailchimp")["status"] == "connected"
    assert store.get_account("mailchimp")["account_label"] == "Mailchimp (us7)"
    assert mc["kc"].items and any(TOKEN in v for v in mc["kc"].items.values())
    assert db.list_connections() == []                     # no plaintext copy in the database
    # The key goes in one header and nowhere else.
    assert mc["rec"].calls[0]["url"] == PING
    assert mc["rec"].calls[0]["auth"] == AUTH
    assert all(KEY not in c["url"] for c in mc["rec"].calls)


def test_the_datacenter_of_the_key_decides_the_host(mc):
    """The suffix of the key is the datacenter: the API of the account
    lives there."""
    base.connect("mailchimp", token=TOKEN)
    assert [c["url"] for c in mc["rec"].calls] == [PING]
    assert all(c["url"].startswith("https://us7.api.mailchimp.com/") for c in mc["rec"].calls)


def test_the_ping_is_the_connection_test(mc):
    base.connect("mailchimp", token=TOKEN)
    assert [c["url"] for c in mc["rec"].calls] == [PING]


def test_a_wrong_key_is_refused_with_a_clear_message(mc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("mailchimp", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "mailchimp" in str(e.value)
    assert KEY not in str(e.value)                          # the key is not echoed back
    assert mc["kc"].items == {}                             # a refused key is not stored
    assert store.get_account("mailchimp")["status"] != "connected"
    assert store.get_account("mailchimp")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_key_that_may_not_read_is_refused_with_a_clear_message(mc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("mailchimp", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "mailchimp" in str(e.value)
    assert "aaaabbbbccccddddeeeeffff00001111" not in str(e.value)
    assert mc["kc"].items == {}
    assert store.get_account("mailchimp")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_key_of_another_datacenter_is_refused_with_a_clear_message(mc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("mailchimp", token=OTHER_DC)
    assert e.value.code == "not_found" and e.value.status == 404
    assert "datacenter" in str(e.value) and "mailchimp" in str(e.value)
    assert KEY not in str(e.value)
    assert mc["kc"].items == {}
    assert _docs(db) == {}


def test_a_key_without_the_datacenter_suffix_is_refused(mc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("mailchimp", token=NO_DATACENTER)
    assert e.value.code == "bad_token" and e.value.status == 400
    assert "datacenter" in str(e.value) and "mailchimp" in str(e.value)
    assert KEY not in str(e.value)                          # the key is not echoed back
    assert mc["kc"].items == {}
    assert _docs(db) == {}
    assert mc["rec"].calls == []                            # nothing was even asked


def test_a_key_with_a_wrong_datacenter_suffix_is_refused(mc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("mailchimp", token=BAD_DATACENTER)
    assert e.value.code == "bad_token" and e.value.status == 400
    assert "mailchimp" in str(e.value)
    assert KEY not in str(e.value)
    assert mc["kc"].items == {}
    assert _docs(db) == {}


def test_an_empty_token_is_refused(mc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("mailchimp", token="")
    assert e.value.code == "bad_token"
    assert mc["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_audiences_and_the_campaigns(mc):
    from ops_dashboard import db
    base.connect("mailchimp", token=TOKEN)
    assert base.run_sync("mailchimp") == {"fetched": 4, "inserted_or_updated": 4, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "mailchimp/list/a1b2c3d4e5",
        "mailchimp/list/b2c3d4e5f6",
        "mailchimp/campaign/c3d4e5f6a7",
        "mailchimp/campaign/d4e5f6a7b8",
    }

    title, content, meta = docs["mailchimp/list/a1b2c3d4e5"]
    assert title == "Newsletter"
    assert "Mailchimp audience: Newsletter" in content
    assert "audience: Newsletter" in content
    assert "audience id: a1b2c3d4e5" in content
    assert "members: 1234" in content
    assert "unsubscribed: 12" in content
    assert "open rate: 42.1%" in content
    assert "created: 2024-01-05 09:00 UTC" in content
    assert "updated: 2024-05-18 10:12 UTC" in content
    assert meta["untrusted"] is True
    assert "mailchimp" in meta["tags"] and "audience" in meta["tags"]

    title, content, _meta = docs["mailchimp/list/b2c3d4e5f6"]
    assert title == "Clientes beta"
    assert "members: 87" in content
    assert "open rate: 51.2%" in content

    title, content, meta = docs["mailchimp/campaign/c3d4e5f6a7"]
    assert title == "Spring sale — 20% off"
    assert "Mailchimp campaign: Spring sale — 20% off" in content
    assert "campaign id: c3d4e5f6a7" in content
    assert "subject: Spring sale — 20% off" in content
    assert "status: sent" in content
    assert "type: regular" in content
    assert "from: Ana García" in content
    assert "sent: 2024-05-20 10:00 UTC" in content
    assert "emails sent: 12345" in content
    assert "open rate: 42.1%" in content
    assert "click rate: 3.4%" in content
    assert meta["untrusted"] is True
    assert "mailchimp" in meta["tags"] and "campaign" in meta["tags"]

    title, content, _meta = docs["mailchimp/campaign/d4e5f6a7b8"]
    assert title == "August news"
    assert "status: save" in content

    # Only the ping and the two collections were asked for, and nothing was
    # written upstream.
    assert [c["url"] for c in mc["rec"].calls] == [PING, LISTS, CAMPAIGNS]
    assert mc["rec"].writes() == []
    assert base.run_sync("mailchimp")["unchanged"] == 4


def test_the_reads_are_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    lists = [dict(id=f"l{i:04d}", name=f"List {i}") for i in range(mailchimp.LISTS_LIMIT + 1)]
    campaigns = [dict(id=f"c{i:04d}") for i in range(mailchimp.CAMPAIGNS_LIMIT + 1)]

    def _fake_get(_c, path, _params=None):
        if path == "/lists":
            return dict(lists=lists, total_items=len(lists))
        return dict(campaigns=campaigns, total_items=len(campaigns))

    monkeypatch.setattr(mailchimp, "_get", _fake_get)
    items = list(mailchimp.sync(None, {}))
    assert len([i for i in items if i.kind == "list"]) == mailchimp.LISTS_LIMIT
    assert len([i for i in items if i.kind == "campaign"]) == mailchimp.CAMPAIGNS_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(mc):
    from ops_dashboard import db
    base.connect("mailchimp", token=TOKEN)
    base.run_sync("mailchimp")
    docs = _docs(db)
    assert KEY not in json.dumps(docs, ensure_ascii=False)
    assert KEY not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert KEY not in json.dumps(base.load_state("mailchimp"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(KEY not in c["url"] for c in mc["rec"].calls)
    assert all("key=" not in c["url"] for c in mc["rec"].calls)
    assert all(KEY not in str(c["body"]) for c in mc["rec"].calls)
    assert all(c["auth"] == AUTH for c in mc["rec"].calls)
    # The header is Basic, not the key itself.
    assert all(not c["auth"].endswith(KEY) for c in mc["rec"].calls)


def test_mailchimp_is_read_only(mc):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("mailchimp")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("mailchimp")["has_writes"] is False
    base.connect("mailchimp", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("mailchimp", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("mailchimp")["permission"] == "read"


def test_the_connector_is_in_the_catalog(mc):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("mailchimp")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#FFE01B"
    assert "mailchimp" in [c.id for c in base.all_connectors()]

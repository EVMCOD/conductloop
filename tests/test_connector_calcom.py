"""Cal.com connector (v2 API key): the key lives only in the keychain and
travels in the ``Authorization`` header, the connection is tested against
``/v2/me``, the bookings become clean untrusted vault documents, and nothing
is ever written to Cal.com. The key never leaks.
Recorded responses, no network.
"""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, calcom  # noqa: E402

# Fake keys: alphanumeric words, long enough to be a key and short enough
# that no secret scanner mistakes them for one.
KEY = "calcomTestKeyNotReal01"
WRONG = "calcomWrongKeyNotReal02"
NO_SCOPE = "calcomNoScopeKeyNotReal03"

ME = "https://api.cal.com/v2/me"
BOOKINGS = "https://api.cal.com/v2/bookings?take=25"


@pytest.fixture
def cal(tmp_path):
    rec = Recorded.load("calcom/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(calcom.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'calcom'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_key_is_kept_in_the_keychain_only(cal):
    from ops_dashboard import db
    base.connect("calcom", token=KEY)
    assert store.get_account("calcom")["status"] == "connected"
    assert store.get_account("calcom")["account_label"] == "Cal.com (Ana Ruiz - ana@example.com)"
    assert cal["kc"].items and any(KEY in v for v in cal["kc"].items.values())
    assert db.list_connections() == []                 # no plaintext copy in the database
    # The key goes in the Authorization header and nowhere else.
    assert cal["rec"].calls[0]["url"] == ME
    assert cal["rec"].calls[0]["auth"] == "Bearer " + KEY
    assert all(KEY not in c["url"] for c in cal["rec"].calls)


def test_the_me_endpoint_is_the_connection_test(cal):
    base.connect("calcom", token=KEY)
    assert [c["url"] for c in cal["rec"].calls] == [ME]
    assert cal["rec"].calls[0]["method"] == "GET"


def test_a_wrong_key_is_refused_with_a_clear_message(cal):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("calcom", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "cal.com" in str(e.value)
    assert WRONG not in str(e.value)                   # the key is not echoed back
    assert cal["kc"].items == {}                      # a refused key is not stored
    assert store.get_account("calcom")["status"] != "connected"
    assert store.get_account("calcom")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_key_without_permission_is_refused_with_a_clear_message(cal):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("calcom", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "cal.com" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert cal["kc"].items == {}
    assert store.get_account("calcom")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_key_is_refused(cal):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("calcom", token="")
    assert e.value.code == "bad_token"
    assert cal["kc"].items == {}
    assert _docs(db) == {}


def test_a_key_with_spaces_is_refused(cal):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("calcom", token="calcom key with spaces")
    assert e.value.code == "bad_token"
    assert "calcom key with spaces" not in str(e.value)
    assert cal["kc"].items == {}
    assert _docs(db) == {}


def test_a_paste_that_is_not_a_key_is_refused(cal):
    """A paste the connector cannot read is refused before anything is
    stored, and the paste is not echoed back."""
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("calcom", token="short")
    assert e.value.code == "bad_token"
    assert "short" not in str(e.value)
    assert cal["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_recent_bookings(cal):
    from ops_dashboard import db
    base.connect("calcom", token=KEY)
    assert base.run_sync("calcom") == {"fetched": 3, "inserted_or_updated": 3, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "calcom/booking/bkAcmeDemo0001",
        "calcom/booking/bkGlobexCall0002",
        "calcom/booking/bkInitechKick0003",
    }

    title, content, meta = docs["calcom/booking/bkAcmeDemo0001"]
    assert title == "Demo with Globex"
    assert "Cal.com booking: Demo with Globex" in content
    assert "uid: bkAcmeDemo0001" in content
    assert "status: ACCEPTED" in content
    assert "start: 2024-05-02 09:00 UTC" in content
    assert "end: 2024-05-02 09:30 UTC" in content
    assert "attendees: Ana Ruiz <ana@example.com>, Lucía Fernández <lucia@example.com>" in content
    assert "place: https://meet.google.com/abc-defg-hij" in content
    assert meta["untrusted"] is True
    assert "calcom" in meta["tags"] and "booking" in meta["tags"]
    assert "accepted" in meta["tags"]
    assert meta["url"] == "https://meet.google.com/abc-defg-hij"

    title, content, meta = docs["calcom/booking/bkGlobexCall0002"]
    assert title == "Discovery call"
    assert "status: PENDING" in content
    assert "start: 2024-05-03 15:00 UTC" in content
    assert "attendees: Ana Ruiz <ana@example.com>, Leo Martín <leo@example.com>" in content
    assert "description:" not in content
    assert "pending" in meta["tags"]
    assert meta["untrusted"] is True

    title, content, meta = docs["calcom/booking/bkInitechKick0003"]
    assert title == "Kickoff with Initech"
    assert "status: CANCELLED" in content
    assert "start: 2024-04-28 10:00 UTC" in content
    assert "attendees: Ana Ruiz <ana@example.com>" in content
    assert "cancelled" in meta["tags"]
    assert meta["untrusted"] is True

    # Only those reads were made, and nothing was written upstream.
    assert [c["url"] for c in cal["rec"].calls] == [ME, BOOKINGS]
    assert cal["rec"].writes() == []
    # A second sync reads the same three items again: nothing changed, so
    # nothing is rewritten.
    assert base.run_sync("calcom")["unchanged"] == 3
    assert set(_docs(db)) == set(docs)


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More bookings than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    bookings = [{"uid": f"bk-{i}", "title": f"Meeting {i}", "status": "ACCEPTED"}
                for i in range(calcom.BOOKINGS_LIMIT + 5)]

    monkeypatch.setattr(calcom, "_get", lambda _c, _path, _params=None: dict(data=bookings))
    items = list(calcom.sync(None, {}))
    assert len([i for i in items if i.kind == "booking"]) == calcom.BOOKINGS_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_key_never_leaks(cal):
    from ops_dashboard import db
    base.connect("calcom", token=KEY)
    base.run_sync("calcom")
    docs = _docs(db)
    assert KEY not in json.dumps(docs, ensure_ascii=False)
    assert KEY not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert KEY not in json.dumps(base.load_state("calcom"), ensure_ascii=False)
    assert KEY not in str(store.get_account("calcom"))
    # Not in a URL either: the secret travels in one header and nowhere else.
    for call in cal["rec"].calls:
        assert KEY not in call["url"]
        assert KEY not in str(call["body"])
        assert call["auth"] == "Bearer " + KEY


def test_calcom_is_read_only(cal):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("calcom")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("calcom")["has_writes"] is False
    base.connect("calcom", token=KEY)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("calcom", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("calcom")["permission"] == "read"


def test_the_connector_is_in_the_catalog(cal):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("calcom")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#292929"
    assert spec.allowed_hosts == ("api.cal.com",)
    assert "calcom" in [c.id for c in base.all_connectors()]

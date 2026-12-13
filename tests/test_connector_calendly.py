"""Calendly connector (personal access token): the token lives only in the
keychain and travels in the ``Authorization: Bearer`` header, the connection
is tested against ``/users/me``, the scheduled events become clean untrusted
vault documents, and nothing is ever written to Calendly. The token never
leaks. Recorded responses, no network."""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, calendly  # noqa: E402

TOKEN = "caldly_TEST_personal_access_token_not_real"
WRONG = "caldly_WRONG_personal_token_test"
NO_SCOPE = "caldly_NOSCOPE_personal_token_test"
USER_URI = "https://api.calendly.com/users/AAAAAAAAAAAAAAAAAAAAAAAA"


@pytest.fixture
def cal(tmp_path):
    rec = Recorded.load("calendly/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(calendly.CONNECTOR)
        yield env


def _split(url):
    return urlsplit(url)


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'calendly'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(cal):
    from ops_dashboard import db
    base.connect("calendly", token=TOKEN)
    assert store.get_account("calendly")["status"] == "connected"
    assert store.get_account("calendly")["account_label"] == "Ana Ruiz (ana@acme.example.com)"
    assert cal["kc"].items and any(TOKEN in v for v in cal["kc"].items.values())
    assert db.list_connections() == []                     # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert cal["rec"].calls[0]["url"] == "https://api.calendly.com/users/me"
    assert cal["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in cal["rec"].calls)


def test_the_users_me_endpoint_is_the_connection_test(cal):
    base.connect("calendly", token=TOKEN)
    assert [c["url"] for c in cal["rec"].calls] == [
        "https://api.calendly.com/users/me"]


def test_a_wrong_token_is_refused_with_a_clear_message(cal):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("calendly", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "calendly" in str(e.value)
    assert WRONG not in str(e.value)                        # the token is not echoed back
    assert cal["kc"].items == {}                            # a refused token is not stored
    assert store.get_account("calendly")["status"] != "connected"
    assert store.get_account("calendly")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(cal):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("calendly", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "calendly" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert cal["kc"].items == {}
    assert store.get_account("calendly")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(cal):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("calendly", token="")
    assert e.value.code == "bad_token"
    assert cal["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_scheduled_events(cal):
    from ops_dashboard import db
    base.connect("calendly", token=TOKEN)
    assert base.run_sync("calendly") == {"fetched": 3, "inserted_or_updated": 3, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "calendly/event/11111111-1111-1111-1111-111111111111",
        "calendly/event/22222222-2222-2222-2222-222222222222",
        "calendly/event/33333333-3333-3333-3333-333333333333",
    }

    title, content, meta = docs["calendly/event/11111111-1111-1111-1111-111111111111"]
    assert title == "30 Minute Meeting"
    assert "Calendly event: 30 Minute Meeting" in content
    assert "status: active" in content
    assert "start: 2024-05-02 09:00 UTC" in content
    assert "end: 2024-05-02 09:30 UTC" in content
    assert "location: zoom" in content
    assert "join url: https://zoom.us/j/98765432101" in content
    assert meta["untrusted"] is True
    assert "calendly" in meta["tags"] and "event" in meta["tags"] and "active" in meta["tags"]

    title, content, meta = docs["calendly/event/22222222-2222-2222-2222-222222222222"]
    assert title == "Discovery Call"
    assert "status: active" in content
    assert "location: physical" in content
    assert "place: Acme HQ, Room 3" in content
    assert "join url:" not in content                      # a physical meeting has no link
    assert meta["untrusted"] is True

    title, content, meta = docs["calendly/event/33333333-3333-3333-3333-333333333333"]
    assert title == "Design Review"
    assert "status: canceled" in content
    assert "location: google_conference" in content
    assert "join url: https://meet.google.com/abc-defg-hij" in content
    assert meta["untrusted"] is True

    # Only the account and its events were asked for, and nothing was written
    # upstream.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in cal["rec"].calls]
    events = [q for (u, q) in calls if u.path.endswith("/scheduled_events")]
    assert len(events) == 1
    assert events[0]["user"] == USER_URI
    assert events[0]["count"] == "25"
    assert events[0]["sort"] == "start_time:desc"
    assert cal["rec"].writes() == []
    assert base.run_sync("calendly")["unchanged"] == 3


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More events than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    events = [dict(uri=f"https://api.calendly.com/scheduled_events/{i}",
                   name=f"Event {i}", status="active") for i in range(calendly.EVENTS_LIMIT + 1)]

    def fake_me(_c):
        return dict(uri=USER_URI)

    def fake_events(_c, _user_uri):
        return events, True

    monkeypatch.setattr(calendly, "_me", fake_me)
    monkeypatch.setattr(calendly, "_events", fake_events)
    items = list(calendly.sync(None, {}))
    assert len([i for i in items if i.kind == "event"]) == calendly.EVENTS_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(cal):
    from ops_dashboard import db
    base.connect("calendly", token=TOKEN)
    base.run_sync("calendly")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("calendly"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in cal["rec"].calls)
    assert all("token=" not in c["url"] for c in cal["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in cal["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in cal["rec"].calls)


def test_calendly_is_read_only(cal):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("calendly")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("calendly")["has_writes"] is False
    base.connect("calendly", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("calendly", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("calendly")["permission"] == "read"


def test_the_connector_is_in_the_catalog(cal):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("calendly")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#006BFF"
    assert "calendly" in [c.id for c in base.all_connectors()]


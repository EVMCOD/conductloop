"""Toggl Track connector (personal API token): the token lives only in the
keychain and travels in the Basic header Toggl asks for, the connection is
tested against ``/api/v9/me``, the recent time entries become clean
untrusted vault documents, and nothing is ever written to Toggl Track. The
token never leaks. Recorded responses, no network."""
from __future__ import annotations

import base64
import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, toggl  # noqa: E402

# Fake tokens: alphanumeric words, long enough to be a token and short enough
# that no secret scanner mistakes them for one.
TOKEN = "togglTestTokenNotReal01"
WRONG = "togglWrongTokenNotReal02"
NO_SCOPE = "togglNoScopeTokenNotReal03"

# The header Toggl asks for: Basic, with the token as the user and
# ``api_token`` as the password.
AUTH = "Basic " + base64.b64encode(f"{TOKEN}:api_token".encode()).decode("ascii")

ME = "https://api.track.toggl.com/api/v9/me"
ENTRIES = "https://api.track.toggl.com/api/v9/me/time_entries"


@pytest.fixture
def tg(tmp_path):
    rec = Recorded.load("toggl/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(toggl.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'toggl'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(tg):
    from ops_dashboard import db
    base.connect("toggl", token=TOKEN)
    assert store.get_account("toggl")["status"] == "connected"
    assert store.get_account("toggl")["account_label"] == "Toggl Track (Ana Ruiz)"
    assert tg["kc"].items and any(TOKEN in v for v in tg["kc"].items.values())
    assert db.list_connections() == []                 # no plaintext copy in the database
    # The token goes in the Basic header Toggl asks for and nowhere else.
    assert tg["rec"].calls[0]["url"] == ME
    assert tg["rec"].calls[0]["auth"] == AUTH
    assert all(TOKEN not in c["url"] for c in tg["rec"].calls)


def test_the_me_endpoint_is_the_connection_test(tg):
    base.connect("toggl", token=TOKEN)
    assert [c["url"] for c in tg["rec"].calls] == [ME]
    assert tg["rec"].calls[0]["method"] == "GET"


def test_a_wrong_token_is_refused_with_a_clear_message(tg):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("toggl", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "toggl" in str(e.value)
    assert WRONG not in str(e.value)                    # the token is not echoed back
    assert tg["kc"].items == {}                         # a refused token is not stored
    assert store.get_account("toggl")["status"] != "connected"
    assert store.get_account("toggl")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(tg):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("toggl", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "toggl" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert tg["kc"].items == {}
    assert store.get_account("toggl")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(tg):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("toggl", token="")
    assert e.value.code == "bad_token"
    assert tg["kc"].items == {}
    assert _docs(db) == {}


def test_a_token_with_spaces_is_refused(tg):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("toggl", token="toggl token with spaces")
    assert e.value.code == "bad_token"
    assert "toggl token with spaces" not in str(e.value)
    assert tg["kc"].items == {}
    assert _docs(db) == {}


def test_a_paste_that_is_not_a_token_is_refused(tg):
    """A paste that does not look like a token is refused before anything is
    stored, and the paste is not echoed back."""
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("toggl", token="short")
    assert e.value.code == "bad_token"
    assert "short" not in str(e.value)
    assert tg["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_time_entries(tg):
    from ops_dashboard import db
    base.connect("toggl", token=TOKEN)
    assert base.run_sync("toggl") == {"fetched": 3, "inserted_or_updated": 3, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "toggl/entry/700000001",
        "toggl/entry/700000002",
        "toggl/entry/700000003",
    }

    title, content, meta = docs["toggl/entry/700000001"]
    assert title == "Writing the release notes"
    assert "Toggl Track time entry: Writing the release notes" in content
    assert "id: 700000001" in content
    assert "description: Writing the release notes" in content
    assert "duration: 1:30:00" in content
    assert "start: 2024-05-02 09:00 UTC" in content
    assert "stop: 2024-05-02 10:30 UTC" in content
    assert "tags: client-a, writing" in content
    assert meta["untrusted"] is True
    assert "toggl" in meta["tags"] and "entry" in meta["tags"]
    assert "client-a" in meta["tags"] and "writing" in meta["tags"]

    title, content, meta = docs["toggl/entry/700000002"]
    assert title == "Reviewing pull requests"
    assert "duration: 0:30:00" in content
    assert "start: 2024-05-02 11:00 UTC" in content
    assert "stop: 2024-05-02 11:30 UTC" in content
    assert "tags: review" in content
    assert meta["untrusted"] is True

    title, content, meta = docs["toggl/entry/700000003"]
    assert title == "Sprint planning"
    assert "duration: running" in content               # a timer that is still running
    assert "start: 2024-05-03 08:00 UTC" in content
    assert "stop:" not in content
    assert meta["untrusted"] is True

    # Only those reads were made, and nothing was written upstream.
    assert [c["url"] for c in tg["rec"].calls] == [ME, ENTRIES]
    assert tg["rec"].writes() == []
    # A second sync reads the same three entries again: nothing changed, so
    # nothing is rewritten.
    assert base.run_sync("toggl")["unchanged"] == 3
    assert set(_docs(db)) == set(docs)


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More entries than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    entries = [{"id": f"70000{i:04d}", "description": f"Entry {i}", "duration": 60}
               for i in range(toggl.ENTRIES_LIMIT + 5)]

    def fake_get(_c, _path, _params=None):
        return entries

    monkeypatch.setattr(toggl, "_get", fake_get)
    items = list(toggl.sync(None, {}))
    assert len([i for i in items if i.kind == "entry"]) == toggl.ENTRIES_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_token_never_leaks(tg):
    from ops_dashboard import db
    base.connect("toggl", token=TOKEN)
    base.run_sync("toggl")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("toggl"), ensure_ascii=False)
    assert TOKEN not in str(store.get_account("toggl"))
    # Not in a URL either: the secret travels in one header and nowhere else.
    for call in tg["rec"].calls:
        assert TOKEN not in call["url"]
        assert TOKEN not in str(call["body"])
        # The header carries the token encoded, as Basic auth asks: the raw
        # token is not readable in it.
        assert TOKEN not in (call["auth"] or "")
        assert base64.b64decode((call["auth"] or "").split(" ", 1)[-1]).decode() == f"{TOKEN}:api_token"


def test_toggl_is_read_only(tg):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("toggl")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("toggl")["has_writes"] is False
    base.connect("toggl", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("toggl", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("toggl")["permission"] == "read"


def test_the_connector_is_in_the_catalog(tg):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("toggl")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#E64A6B"
    assert spec.allowed_hosts == ("api.track.toggl.com",)
    assert "toggl" in [c.id for c in base.all_connectors()]

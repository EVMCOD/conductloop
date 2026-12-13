"""Monday.com connector (API v2 token): the token lives only in the keychain
and travels in the ``Authorization`` header (no scheme, the way Monday asks
for it), the connection is tested with the ``me`` query, the boards and their
recent items become clean untrusted vault documents, and nothing is ever
written to Monday.com. The token never leaks. Recorded responses, no
network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, monday  # noqa: E402

TOKEN = "mon_TEST_token_not_real"
WRONG = "mon_WRONG_token_test"
NO_SCOPE = "mon_NOSCOPE_token_test"
GQL_ERROR = "mon_GQLERROR_token_test"


@pytest.fixture
def mo(tmp_path):
    rec = Recorded.load("monday/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(monday.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'monday'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(mo):
    from ops_dashboard import db
    base.connect("monday", token=TOKEN)
    assert store.get_account("monday")["status"] == "connected"
    assert store.get_account("monday")["account_label"] == "Ana Example"
    assert mo["kc"].items and any(TOKEN in v for v in mo["kc"].items.values())
    assert db.list_connections() == []                      # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert mo["rec"].calls[0]["url"] == "https://api.monday.com/v2"
    assert mo["rec"].calls[0]["auth"] == TOKEN
    assert all(TOKEN not in c["url"] for c in mo["rec"].calls)


def test_the_me_query_is_the_connection_test(mo):
    base.connect("monday", token=TOKEN)
    assert [c["url"] for c in mo["rec"].calls] == ["https://api.monday.com/v2"]
    body = mo["rec"].calls[0]["body"]
    assert body["operationName"] == "Me"
    assert "me { id name email }" in body["query"]
    assert "mutation" not in body["query"].lower()


def test_a_wrong_token_is_refused_with_a_clear_message(mo):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("monday", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "monday" in str(e.value)
    assert WRONG not in str(e.value)                        # the token is not echoed back
    assert mo["kc"].items == {}                             # a refused token is not stored
    assert store.get_account("monday")["status"] != "connected"
    assert store.get_account("monday")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(mo):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("monday", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "monday" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert mo["kc"].items == {}
    assert store.get_account("monday")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_graphql_auth_error_is_refused_with_a_clear_message(mo):
    """Monday may answer 200 with a GraphQL error instead of a 401: the
    credential is still refused, and the token is still not echoed back."""
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("monday", token=GQL_ERROR)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "monday" in str(e.value)
    assert GQL_ERROR not in str(e.value)
    assert mo["kc"].items == {}
    assert _docs(db) == {}


def test_an_empty_token_is_refused(mo):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("monday", token="")
    assert e.value.code == "bad_token"
    assert mo["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_boards_and_the_items(mo):
    from ops_dashboard import db
    base.connect("monday", token=TOKEN)
    assert base.run_sync("monday") == {"fetched": 5, "inserted_or_updated": 5, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "monday/board/1234567",
        "monday/board/2345678",
        "monday/item/987654321",
        "monday/item/987654322",
        "monday/item/987654323",
    }

    title, content, meta = docs["monday/board/1234567"]
    assert title == "Sprint 24"
    assert "Monday board 1234567" in content
    assert "board id: 1234567" in content
    assert "name: Sprint 24" in content
    assert "state: active" in content
    assert "items: 2" in content
    assert meta["untrusted"] is True
    assert "monday" in meta["tags"] and "board" in meta["tags"]

    title, content, meta = docs["monday/item/987654321"]
    assert title == "Conectar el vault con Monday"
    assert "Monday item 987654321" in content
    assert "item id: 987654321" in content
    assert "name: Conectar el vault con Monday" in content
    assert "state: Working on it" in content
    assert "board: Sprint 24 (1234567)" in content
    assert "updated: 2026-10-20 18:00 UTC" in content
    assert meta["untrusted"] is True
    assert "monday" in meta["tags"] and "item" in meta["tags"]

    title, content, meta = docs["monday/board/2345678"]
    assert title == "Marketing Q4"
    assert "items: 1" in content

    title, content, meta = docs["monday/item/987654323"]
    assert title == "Campaña de octubre"
    assert "board: Marketing Q4 (2345678)" in content
    assert "updated: 2026-10-18 12:30 UTC" in content

    # Only the boards were asked for, and nothing was written upstream.
    assert [c["url"] for c in mo["rec"].calls] == ["https://api.monday.com/v2"] * 2
    assert mo["rec"].writes() == []
    assert base.run_sync("monday")["unchanged"] == 5


def test_the_sync_sends_only_queries(mo):
    """Read-only means read-only: not a single mutation leaves this
    connector, not even one the provider would refuse."""
    base.connect("monday", token=TOKEN)
    base.run_sync("monday")
    queries = [c["body"]["query"] for c in mo["rec"].calls]
    assert all("mutation" not in q.lower() for q in queries)
    assert any("boards(limit: 10)" in q for q in queries)
    assert any("items_page(limit: 25)" in q for q in queries)
    assert mo["rec"].writes() == []


def test_the_credential_never_leaks(mo):
    from ops_dashboard import db
    base.connect("monday", token=TOKEN)
    base.run_sync("monday")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("monday"), ensure_ascii=False)
    assert TOKEN not in str(store.get_account("monday"))
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in mo["rec"].calls)
    assert all("token=" not in c["url"] for c in mo["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in mo["rec"].calls)
    assert all(c["auth"] == TOKEN for c in mo["rec"].calls)


def test_monday_is_read_only(mo):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("monday")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("monday")["has_writes"] is False
    base.connect("monday", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("monday", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("monday")["permission"] == "read"


def test_the_connector_is_in_the_catalog(mo):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("monday")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#FF3D57"
    assert "monday" in [c.id for c in base.all_connectors()]

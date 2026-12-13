"""Trello connector (key + token): the credential lives only in the keychain,
the connection is tested against ``/1/members/me``, the open boards and their
open cards become clean untrusted vault documents, and nothing is ever
written to Trello. The credential never leaks. Recorded responses, no
network."""
from __future__ import annotations

import base64
import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, trello  # noqa: E402

KEY = "0123456789abcdef0123456789abcdef"
TOKEN = "aa11bb22cc33dd44ee55ff6600778899aabbccddeeff00112233445566778899"
WRONG = "trello-token-wrong"
NO_SCOPE = "trello-token-no-scope"
CREDENTIAL = f"{KEY}:{TOKEN}"
WRONG_CREDENTIAL = f"{KEY}:{WRONG}"
NO_SCOPE_CREDENTIAL = f"{KEY}:{NO_SCOPE}"
HEADER = "Basic " + base64.b64encode(f"{KEY}:{TOKEN}".encode()).decode()


@pytest.fixture
def tr(tmp_path):
    rec = Recorded.load("trello/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(trello.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'trello'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def _split(url):
    return urlsplit(url)


def test_the_credential_is_kept_in_the_keychain_only(tr):
    from ops_dashboard import db
    base.connect("trello", token=CREDENTIAL)
    assert store.get_account("trello")["status"] == "connected"
    assert store.get_account("trello")["account_label"] == "Ana Example (@anaexample)"
    assert tr["kc"].items and any(CREDENTIAL in v for v in tr["kc"].items.values())
    assert db.list_connections() == []                      # no plaintext copy in the database
    # The credential goes in the Authorization header and nowhere else.
    assert tr["rec"].calls[0]["url"] == "https://api.trello.com/1/members/me"
    assert tr["rec"].calls[0]["auth"] == HEADER
    assert all(CREDENTIAL not in c["url"] for c in tr["rec"].calls)


def test_a_wrong_credential_is_refused_with_a_clear_message(tr):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("trello", token=WRONG_CREDENTIAL)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "trello" in str(e.value)
    assert WRONG not in str(e.value)                         # the token is not echoed back
    assert tr["kc"].items == {}                              # a refused credential is not stored
    assert store.get_account("trello")["status"] != "connected"
    assert store.get_account("trello")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_credential_without_permission_is_refused_with_a_clear_message(tr):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("trello", token=NO_SCOPE_CREDENTIAL)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "trello" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert tr["kc"].items == {}
    assert store.get_account("trello")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_credential_without_a_token_is_refused(tr):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("trello", token=KEY)
    assert e.value.code == "bad_token"
    assert KEY not in str(e.value)                           # the key is not echoed back
    assert tr["kc"].items == {}
    assert _docs(db) == {}


def test_a_credential_with_an_empty_token_is_refused(tr):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("trello", token=f"{KEY}:")
    assert e.value.code == "bad_token"
    assert tr["kc"].items == {}
    assert _docs(db) == {}


def test_the_members_me_endpoint_is_the_connection_test(tr):
    base.connect("trello", token=CREDENTIAL)
    assert [c["url"] for c in tr["rec"].calls] == [
        "https://api.trello.com/1/members/me"]


def test_sync_ingests_the_open_boards_and_their_cards(tr):
    from ops_dashboard import db
    base.connect("trello", token=CREDENTIAL)
    assert base.run_sync("trello") == {"fetched": 5, "inserted_or_updated": 5, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "trello/board/5f0b1c2d3e4f5061728394b1",
        "trello/board/5f0b1c2d3e4f5061728394b2",
        "trello/card/5f0b1c2d3e4f5061728394c1",
        "trello/card/5f0b1c2d3e4f5061728394c2",
        "trello/card/5f0b1c2d3e4f5061728394c3",
    }

    title, content, meta = docs["trello/board/5f0b1c2d3e4f5061728394b1"]
    assert title == "Q3 Product"
    assert "Trello board Q3 Product (5f0b1c2d3e4f5061728394b1)" in content
    assert "description: Roadmap and delivery for the third quarter" in content
    assert "open cards: 2" in content
    assert meta["untrusted"] is True
    assert "trello" in meta["tags"] and "q3-product" in meta["tags"]
    assert meta["url"] == "https://trello.com/b/q3product/board-q3-product"

    title, content, meta = docs["trello/card/5f0b1c2d3e4f5061728394c1"]
    assert title == "Ship the new onboarding"
    assert "Trello card Ship the new onboarding (5f0b1c2d3e4f5061728394c1) in board Q3 Product" in content
    assert "due: 2024-06-01" in content
    assert "labels: design" in content
    assert "description: Reduce the time to the first action of a new user." in content
    assert meta["untrusted"] is True
    assert "trello" in meta["tags"] and "card" in meta["tags"] and "design" in meta["tags"]
    assert meta["url"] == "https://trello.com/c/abc12345"

    title, content, meta = docs["trello/card/5f0b1c2d3e4f5061728394c2"]
    assert title == "Renovación del contrato — Example SL"
    assert "due:" not in content                            # the card has no due date
    assert meta["untrusted"] is True

    title, content, meta = docs["trello/card/5f0b1c2d3e4f5061728394c3"]
    assert "in board Ops Incidents" in content
    assert "labels: incident, urgent" in content
    assert meta["untrusted"] is True

    # Only the open boards and their open cards were asked for, and nothing
    # was written upstream.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in tr["rec"].calls]
    boards = [q for (u, q) in calls if u.path == "/1/members/me/boards"]
    assert boards and boards[0]["filter"] == "open"
    cards = [q for (u, q) in calls if u.path.endswith("/cards")]
    assert len(cards) == 2 and all(q["filter"] == "open" for q in cards)
    assert tr["rec"].writes() == []
    assert base.run_sync("trello")["unchanged"] == 5


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More boards than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    boards = [{"id": f"b{i}", "name": f"Board {i}"} for i in range(trello.MAX_BOARDS + 1)]
    cards = [{"id": "c1", "name": "Card 1"}]

    def fake_get(_c, path, params=None):
        return boards if path == "/members/me/boards" else cards

    monkeypatch.setattr(trello, "_get", fake_get)
    items = list(trello.sync(None, {}))
    assert len([i for i in items if i.kind == "board"]) == trello.MAX_BOARDS
    assert len([i for i in items if i.kind == "card"]) == trello.MAX_BOARDS
    assert items[-1] is base.PARTIAL


def test_the_cards_are_capped(monkeypatch):
    """More cards than the cap allows: the read stops at the cap and the
    sync says it did not finish."""
    boards = [{"id": f"b{i}", "name": f"Board {i}"} for i in range(5)]
    cards = [{"id": f"c{i}", "name": f"Card {i}"} for i in range(trello.MAX_CARDS_PER_BOARD)]

    def fake_get(_c, path, params=None):
        return boards if path == "/members/me/boards" else cards

    monkeypatch.setattr(trello, "_get", fake_get)
    items = list(trello.sync(None, {}))
    assert len([i for i in items if i.kind == "card"]) == trello.MAX_CARDS
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(tr):
    from ops_dashboard import db
    base.connect("trello", token=CREDENTIAL)
    base.run_sync("trello")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert KEY not in json.dumps(docs, ensure_ascii=False)
    assert CREDENTIAL not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("trello"), ensure_ascii=False)
    # Not in a URL either: the secret travels in the header and nowhere else.
    assert all(TOKEN not in c["url"] and KEY not in c["url"] for c in tr["rec"].calls)
    assert all("token" not in c["url"] and "key=" not in c["url"] for c in tr["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in tr["rec"].calls)


def test_trello_is_read_only(tr):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("trello")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("trello")["has_writes"] is False
    base.connect("trello", token=CREDENTIAL)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("trello", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("trello")["permission"] == "read"


def test_the_connector_is_in_the_catalog(tr):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("trello")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#0079BF"
    assert "trello" in [c.id for c in base.all_connectors()]

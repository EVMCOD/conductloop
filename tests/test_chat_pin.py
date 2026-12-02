"""The conversations the owner keeps at hand: the pin of the sidebar.

A chat that matters (the plan of the week, the decision of the launch)
scrolls away with the rest of the sidebar: the list is ordered by when the
chat was had, and the newest ones push the others down. The pin is a flag on
the thread (``chat_threads.pinned``): the pinned conversations sit above the
groups of the sidebar, and one click on the tack puts a chat there or lets it
go again.

The write is the owner's alone: the endpoint answers for the machine itself
and it has to bring the CSRF token back.

The names here are the ones the tests of this repo use: alex, northwind.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import db, migrations, team_chat

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
CHAT_JS = (WEB / "chat.js").read_text(encoding="utf-8")
CHAT_HTML = (WEB / "chat.html").read_text(encoding="utf-8")
CHAT_CSS = (WEB / "chat.css").read_text(encoding="utf-8")


@pytest.fixture()
def chat_db(tmp_path, monkeypatch):
    import ops_dashboard.db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "chat.db")
    _db.init_db()
    return _db


def _thread(message="hello", agent_key="builtin:ceo"):
    """A conversation of the sidebar."""
    return team_chat._new_thread(agent_key, "direct", message)


def _touch(thread_id: int, when: int) -> None:
    """Say when a conversation was had last."""
    with db.db() as conn:
        conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (when, thread_id))


def _pin_path(thread_id: int) -> str:
    return "/api/chat/threads/" + str(thread_id) + "/pin"


def _post(base: str, path: str, payload: dict, headers: dict | None = None):
    head = dict()
    head["Content-Type"] = "application/json"
    for key, value in (headers or dict()).items():
        head[key] = value
    req = urllib.request.Request(base + path, method="POST",
                                 data=json.dumps(payload).encode(), headers=head)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


# ── the column ─────────────────────────────────────────────────────────────

def test_the_threads_table_has_a_pinned_column(chat_db):
    with db.db() as conn:
        team_chat._ensure_schema(conn)
        cols = dict()
        for row in conn.execute("PRAGMA table_info(chat_threads)"):
            cols[str(row["name"])] = row
    assert "pinned" in cols
    # It is a number that says yes or no, and every old chat is "no".
    assert int(cols["pinned"]["notnull"]) == 1
    assert str(cols["pinned"]["dflt_value"]) in ("0", "'0'")


def test_the_schema_is_written_again_without_breaking(chat_db):
    with db.db() as conn:
        team_chat._ensure_schema(conn)
        team_chat._ensure_schema(conn)
        cols = set(str(r["name"]) for r in conn.execute("PRAGMA table_info(chat_threads)"))
    assert "pinned" in cols and "project_key" in cols


def test_the_migration_is_part_of_the_versioned_list():
    assert any(version == 48 for version, _d, _fn in migrations.MIGRATIONS)


def test_the_migration_adds_the_column_to_an_old_database(tmp_path):
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.execute("CREATE TABLE chat_threads (conversation_id INTEGER PRIMARY KEY, agent_key TEXT NOT NULL)")
    conn.commit()
    migrations._mig_48_chat_threads_pinned(conn)
    cols = set(str(r[1]) for r in conn.execute("PRAGMA table_info(chat_threads)"))
    assert "pinned" in cols
    # The old rows are not pinned: the column says so by itself.
    assert conn.execute("SELECT COUNT(*) FROM chat_threads WHERE pinned = 0").fetchone()[0] == 0
    # A second run finds the column there and does nothing: it is idempotent.
    migrations._mig_48_chat_threads_pinned(conn)
    cols2 = set(str(r[1]) for r in conn.execute("PRAGMA table_info(chat_threads)"))
    assert cols2 == cols


def test_the_migration_does_nothing_when_there_are_no_chats_yet(tmp_path):
    # The table of the chats is created the first time a chat is had: a
    # machine that never had one has no table to change.
    conn = sqlite3.connect(tmp_path / "empty.db")
    migrations._mig_48_chat_threads_pinned(conn)
    tables = set(str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"))
    assert "chat_threads" not in tables


# ── the pin ────────────────────────────────────────────────────────────────

def test_a_conversation_can_be_pinned_and_unpinned(chat_db):
    tid = _thread(message="alex wants the roadmap")
    assert team_chat.set_pinned(tid, True) is True
    assert team_chat.set_pinned(tid, False) is False


def test_the_tack_toggles_the_pin(chat_db):
    tid = _thread(message="northwind and the release")
    assert team_chat.set_pinned(tid, None) is True
    assert team_chat.set_pinned(tid, None) is False


def test_a_conversation_that_does_not_exist_cannot_be_pinned(chat_db):
    assert team_chat.set_pinned(424242, True) is None


def test_the_conversation_says_whether_it_is_pinned(chat_db):
    tid = _thread(message="alex asks about the pricing")
    assert team_chat.get_thread(tid)["pinned"] is False
    team_chat.set_pinned(tid, True)
    assert team_chat.get_thread(tid)["pinned"] is True


def test_the_pinned_conversations_come_first(chat_db):
    older = _thread(message="alex and the launch")
    newer = _thread(message="northwind and the release")
    _touch(older, 100)
    _touch(newer, 200)
    # Without a pin, the newest conversation comes first.
    assert team_chat.list_threads()[0]["id"] == newer
    team_chat.set_pinned(older, True)
    found = team_chat.list_threads()
    # The pinned one is above, even though it is the older of the two.
    assert found[0]["id"] == older
    assert found[0]["pinned"] is True
    assert found[1]["id"] == newer and found[1]["pinned"] is False


def test_the_sidebar_says_which_conversations_are_pinned(chat_db):
    tid = _thread(message="alex asks about northwind")
    assert team_chat.list_threads()[0]["pinned"] is False
    team_chat.set_pinned(tid, True)
    assert team_chat.list_threads()[0]["pinned"] is True


def test_the_search_keeps_the_pin_of_a_conversation(chat_db):
    tid = _thread(message="northwind and the release")
    team_chat.set_pinned(tid, True)
    found = team_chat.list_threads(query="northwind")
    assert len(found) == 1 and found[0]["pinned"] is True


# ── the route ──────────────────────────────────────────────────────────────

def _headers(**pairs) -> dict:
    """Headers of a request. The name of a header with a dash is written
    with two underscores here, so the file stays readable."""
    out = dict()
    for key, value in pairs.items():
        out[key.replace("__", "-")] = value
    return out


@pytest.fixture()
def server(chat_db):
    from ops_dashboard.server import DashboardHandler

    srv = ThreadingHTTPServer(("127.0.0.1", 0), DashboardHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:" + str(srv.server_address[1])
    srv.shutdown()


def test_the_route_pins_a_conversation(server):
    tid = _thread(message="alex wants the roadmap")
    data = _post(server, _pin_path(tid), dict(pinned=True))
    assert data["ok"] and data["pinned"] is True
    assert team_chat.get_thread(tid)["pinned"] is True


def test_the_route_unpins_a_conversation(server):
    tid = _thread(message="northwind and the release")
    team_chat.set_pinned(tid, True)
    data = _post(server, _pin_path(tid), dict(pinned=False))
    assert data["ok"] and data["pinned"] is False
    assert team_chat.get_thread(tid)["pinned"] is False


def test_the_route_toggles_when_the_body_says_nothing(server):
    tid = _thread(message="alex asks about the pricing")
    assert _post(server, _pin_path(tid), dict())["pinned"] is True
    assert _post(server, _pin_path(tid), dict())["pinned"] is False


def test_the_route_answers_404_for_a_conversation_that_does_not_exist(server):
    with pytest.raises(urllib.error.HTTPError) as err:
        _post(server, _pin_path(424242), dict(pinned=True))
    assert err.value.code == 404


def test_the_route_refuses_a_write_without_the_csrf_token(server):
    tid = _thread(message="alex wants the roadmap")
    with pytest.raises(urllib.error.HTTPError) as err:
        _post(server, _pin_path(tid), dict(pinned=True),
              headers=_headers(Cookie="ops_csrf=the-token"))
    assert err.value.code == 403
    assert team_chat.get_thread(tid)["pinned"] is False


def test_the_route_refuses_a_write_with_the_wrong_csrf_token(server):
    tid = _thread(message="northwind and the release")
    with pytest.raises(urllib.error.HTTPError) as err:
        _post(server, _pin_path(tid), dict(pinned=True),
              headers=_headers(Cookie="ops_csrf=the-token", X__CSRF__Token="another-token"))
    assert err.value.code == 403
    assert team_chat.get_thread(tid)["pinned"] is False


def test_the_route_accepts_a_write_that_brings_the_token_back(server):
    tid = _thread(message="alex wants the roadmap")
    data = _post(server, _pin_path(tid), dict(pinned=True),
                 headers=_headers(Cookie="ops_csrf=the-token", X__CSRF__Token="the-token"))
    assert data["ok"] and data["pinned"] is True


def test_the_route_refuses_a_body_that_is_not_a_yes_or_a_no(server):
    tid = _thread(message="northwind and the release")
    with pytest.raises(urllib.error.HTTPError) as err:
        _post(server, _pin_path(tid), dict(pinned="yes please"))
    assert err.value.code == 400
    assert team_chat.get_thread(tid)["pinned"] is False


def test_the_sidebar_shows_the_pinned_conversations(server):
    tid = _thread(message="alex wants the roadmap")
    _post(server, _pin_path(tid), dict(pinned=True))
    with urllib.request.urlopen(server + "/api/chat/threads", timeout=10) as r:
        data = json.loads(r.read())
    assert data["threads"][0]["id"] == tid
    assert data["threads"][0]["pinned"] is True


# ── the page ───────────────────────────────────────────────────────────────

def test_the_page_has_a_place_for_the_pinned_conversations():
    assert 'id="pinned-block"' in CHAT_HTML
    assert 'id="threads-pinned"' in CHAT_HTML


def test_the_pinned_conversations_go_above_the_groups():
    assert "$('threads-pinned')" in CHAT_JS
    assert "if (thread.pinned) { pinned.push(thread); return; }" in CHAT_JS
    assert "pinnedList.appendChild" in CHAT_JS


def test_every_conversation_has_a_tack():
    assert "thread-pin" in CHAT_JS
    assert "/pin" in CHAT_JS
    assert "async function setPinned(id, pinned)" in CHAT_JS


def test_the_tack_brings_the_csrf_token_back():
    assert "'X-CSRF-Token'" in CHAT_JS
    assert "csrfToken()" in CHAT_JS


def test_the_styles_of_the_tack_are_in_the_stylesheet():
    assert ".thread-pin" in CHAT_CSS
    assert ".thread-pin.on" in CHAT_CSS
    assert ".pinned-block" in CHAT_CSS
    assert ".pinned-list" in CHAT_CSS


def test_the_new_words_are_written_in_both_languages():
    es = json.loads((WEB / "i18n" / "chat.es.json").read_text(encoding="utf-8"))["chat"]
    en = json.loads((WEB / "i18n" / "chat.en.json").read_text(encoding="utf-8"))["chat"]
    assert set(es) == set(en)
    for key in ("pin", "unpin", "pinned"):
        assert es[key] and en[key], key

"""The branch of a conversation: fork a chat from any of its messages.

A conversation that goes one way is not the only way it could have gone: the
person asks a question, the answer is not what they expected, and the chat
they want is the one that starts there and takes another turn. The branch is
that other chat: a copy of the conversation up to a message (or of the whole
of it), in a conversation of its own.

Three things have to be true at the same time:

* the branch holds the messages it was made from, in the order they were
  said, and only those: the messages after the one it was branched from stay
  where they are;
* the conversation it comes from is never touched: it keeps its messages,
  its title and its place in the sidebar;
* a broken request is an answer of its own (a 400 or a 404) and never the
  traceback of the server: the button of the chat page is one click away
  from any of them.

The server of these tests stays on this machine: no provider, no key, no
network and no credit are ever spent here. The names in the fixtures are
fictional (``alex``, ``northwind``): no name of the team.
"""
from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import db, team_chat

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
CHAT_JS = (WEB / "chat.js").read_text(encoding="utf-8")
CHAT_HTML = (WEB / "chat.html").read_text(encoding="utf-8")
CHAT_CSS = (WEB / "chat.css").read_text(encoding="utf-8")
I18N = WEB / "i18n"

MISSING = 999999                 # the id of a conversation that is not there
HUGE = "99999999999999999999"    # the id no row of the database can ever have
GONE = "nonexistent-thread-999"  # a thread id that is not a number at all

# The keys of the words of the branch, in the two languages.
BRANCH_KEYS = ("branch_thread", "branch_here", "branch_done")


# ── the words ───────────────────────────────────────────────────────────────

def _words(locale: str) -> dict:
    data = json.loads((I18N / f"chat.{locale}.json").read_text(encoding="utf-8"))
    return data["chat"]


def test_the_two_languages_say_the_same_thing_about_the_branch():
    """A word in one language and not in the other is a word nobody reads."""
    english = _words("en")
    spanish = _words("es")
    for key in BRANCH_KEYS:
        assert key in english, f"{key} is not in the English dictionary"
        assert key in spanish, f"{key} is not in the Spanish dictionary"
        assert english[key] and spanish[key], f"{key} is empty in one language"
    # The placeholders of a word are the same in the two languages.
    for key in BRANCH_KEYS:
        assert set(re.findall(r"\{(\w+)\}", english[key])) == \
               set(re.findall(r"\{(\w+)\}", spanish[key])), f"{key} fills other slots"


def test_the_branch_says_what_it_does_in_both_languages():
    """The button says what it does, in the language of the person."""
    assert "Branch from here" in _words("en")["branch_here"]
    assert "Ramificar desde aquí" in _words("es")["branch_here"]


# ── the unit: the branch of a conversation ──────────────────────────────────

@pytest.fixture()
def chat_db(tmp_path, monkeypatch):
    import ops_dashboard.db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "branch.db")
    _db.init_db()
    return _db


def _thread(chat_db=None, message="alex asks about the roadmap", agent_key="builtin:ceo"):
    """A conversation with four messages in it."""
    tid = team_chat._new_thread(agent_key, "direct", message)
    ids = []
    ids.append(team_chat._save(tid, "user", "alex asks about the roadmap"))
    ids.append(team_chat._save(tid, "assistant", "here is the plan of the week"))
    ids.append(team_chat._save(tid, "user", "and the budget?"))
    ids.append(team_chat._save(tid, "assistant", "the budget of the launch"))
    return tid, ids


def _messages(tid: int) -> list[dict]:
    with db.db() as conn:
        rows = conn.execute("SELECT id, role, content FROM messages WHERE conversation_id = ? ORDER BY id",
                            (tid,)).fetchall()
    return [dict(r) for r in rows]


def test_forking_the_whole_conversation_copies_every_message(chat_db):
    """The branch of a whole conversation holds its messages, in order."""
    tid, ids = _thread(chat_db)
    branch = team_chat.fork_thread(tid)
    assert branch is not None
    assert branch["thread_id"] != tid
    assert branch["messages"] == 4
    copied = _messages(branch["thread_id"])
    assert [m["content"] for m in copied] == [m["content"] for m in _messages(tid)]
    assert [m["role"] for m in copied] == [m["role"] for m in _messages(tid)]


def test_forking_from_a_message_copies_only_what_came_before_it(chat_db):
    """The messages after the one it was branched from stay where they are."""
    tid, ids = _thread(chat_db)
    branch = team_chat.fork_thread(tid, message_id=ids[1])
    assert branch is not None
    copied = _messages(branch["thread_id"])
    assert [m["content"] for m in copied] == [
        "alex asks about the roadmap",
        "here is the plan of the week",
    ]
    assert branch["messages"] == 2


def test_the_conversation_the_branch_comes_from_is_never_touched(chat_db):
    """The original keeps its messages, its title and its place."""
    tid, ids = _thread(chat_db)
    before = _messages(tid)
    with db.db() as conn:
        title = conn.execute("SELECT title FROM conversations WHERE id = ?", (tid,)).fetchone()["title"]
    branch = team_chat.fork_thread(tid, message_id=ids[0])
    assert branch is not None
    assert _messages(tid) == before
    with db.db() as conn:
        after = conn.execute("SELECT title FROM conversations WHERE id = ?", (tid,)).fetchone()["title"]
    assert after == title
    # The branch is a conversation of its own, with the same agent.
    data = team_chat.get_thread(branch["thread_id"])
    assert data is not None
    assert data["agent"] == "builtin:ceo"


def test_the_branch_keeps_the_agent_the_mode_and_the_project(chat_db):
    """The branch is a conversation of the same team, in the same place."""
    tid, _ids = _thread(chat_db)
    with db.db() as conn:
        team_chat._ensure_schema(conn)
        conn.execute("UPDATE chat_threads SET mode = 'team', project_key = 'alpha' "
                     "WHERE conversation_id = ?", (tid,))
    branch = team_chat.fork_thread(tid)
    assert branch is not None
    with db.db() as conn:
        row = conn.execute("SELECT agent_key, mode, project_key, pinned FROM chat_threads "
                           "WHERE conversation_id = ?", (branch["thread_id"],)).fetchone()
    assert row["agent_key"] == "builtin:ceo"
    assert row["mode"] == "team"
    assert row["project_key"] == "alpha"
    # A branch is not pinned: it is a new conversation, not one to keep at hand.
    assert int(row["pinned"]) == 0


def test_a_message_of_another_conversation_is_not_a_place_to_branch_from(chat_db):
    """The id of a message of another chat does not branch this one."""
    tid, _ids = _thread(chat_db)
    other, other_ids = _thread(chat_db, "northwind asks something else")
    assert team_chat.fork_thread(tid, message_id=other_ids[0]) is None
    # The other conversation is not a branch of this one either.
    assert team_chat.fork_thread(other, message_id=_messages(tid)[0]["id"]) is None


def test_a_conversation_that_is_not_there_has_no_branch(chat_db):
    """There is no branch of a conversation that does not exist."""
    assert team_chat.fork_thread(MISSING) is None
    _tid, ids = _thread(chat_db)
    assert team_chat.fork_thread(MISSING, message_id=ids[0]) is None


def test_the_branch_can_be_given_a_name(chat_db):
    """The person can name the branch; the name is what the sidebar shows."""
    tid, _ids = _thread(chat_db)
    branch = team_chat.fork_thread(tid, title="  Another way to say it  ")
    assert branch is not None
    assert branch["title"] == "Another way to say it"
    with db.db() as conn:
        row = conn.execute("SELECT title FROM conversations WHERE id = ?",
                           (branch["thread_id"],)).fetchone()
    assert row["title"] == "Another way to say it"


def test_the_branch_without_a_name_says_where_it_comes_from(chat_db):
    """Without a name, the branch says that it is a branch."""
    tid, _ids = _thread(chat_db)
    branch = team_chat.fork_thread(tid)
    assert branch is not None
    assert branch["title"]
    assert branch["title"] != team_chat.get_thread(tid)["title"]


def test_the_messages_of_a_conversation_carry_their_id(chat_db):
    """The page branches from a message: it has to know which one it is."""
    tid, ids = _thread(chat_db)
    data = team_chat.get_thread(tid)
    assert data is not None
    assert [m["id"] for m in data["messages"]] == ids


# ── the HTTP API ────────────────────────────────────────────────────────────

@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine."""
    from ops_dashboard import db as _db
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "branch.db")
    _db.init_db()
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPS_CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("OPS_VAULT_ROOT", str(tmp_path / "vault"))
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")

    class _Quiet(DashboardHandler):
        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                     daemon=True).start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()


def _req(base: str, path: str, method: str = "GET", *, raw: bytes | None = None):
    """(status, the body) of a request. A 400 or a 404 is a status, not an
    exception: the tests are about them."""
    req = urllib.request.Request(base + path, data=raw, method=method)
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _fork(base: str, thread_id, payload=None, raw=None):
    path = f"/api/chat/threads/{thread_id}/fork"
    body = raw if raw is not None else (
        json.dumps(payload).encode() if payload is not None else b"{}")
    return _req(base, path, "POST", raw=body)


def test_the_branch_of_a_conversation_is_asked_over_http(server):
    """One click on the button: the server copies the conversation and
    answers with the conversation it made."""
    tid, _ids = _thread()
    st, body = _fork(server, tid)
    assert st == 200, body
    data = json.loads(body)
    assert data["ok"] is True
    assert data["thread_id"] != tid
    assert data["messages"] == 4
    # The branch is a conversation of its own: it is served like any other.
    st, body = _req(server, f"/api/chat/threads/{data['thread_id']}")
    assert st == 200, body
    thread = json.loads(body)["thread"]
    assert len(thread["messages"]) == 4
    assert [m["content"] for m in thread["messages"]] == \
           [m["content"] for m in _messages(tid)]


def test_the_branch_from_a_message_over_http(server):
    """The branch of a message holds the messages up to it, and no more."""
    tid, ids = _thread()
    st, body = _fork(server, tid, {"message_id": ids[1]})
    assert st == 200, body
    data = json.loads(body)
    assert data["messages"] == 2
    st, body = _req(server, f"/api/chat/threads/{data['thread_id']}")
    assert st == 200, body
    contents = [m["content"] for m in json.loads(body)["thread"]["messages"]]
    assert contents == ["alex asks about the roadmap", "here is the plan of the week"]
    # The conversation it comes from still has all of its messages.
    assert len(_messages(tid)) == 4


def test_a_branch_with_a_name_over_http(server):
    """The name the person writes is the title of the branch."""
    tid, _ids = _thread()
    st, body = _fork(server, tid, {"title": "Another way to say it"})
    assert st == 200, body
    assert json.loads(body)["title"] == "Another way to say it"


BROKEN = (
    # (label, thread id, raw body, status, error)
    ("a body that is not JSON", MISSING, b"not json", 400, "bad_json"),
    ("a body that is not an object", MISSING, b"[1, 2]", 400, "body must be a JSON object"),
    ("a body that is a number", MISSING, b"42", 400, "body must be a JSON object"),
    ("a conversation that is not there", MISSING, b"{}", 404, "not_found"),
    ("a conversation whose id is a name", "alex", b"{}", 404, "not_found"),
    ("a conversation whose id is not a number", GONE, b"{}", 404, "not_found"),
    ("a conversation whose id is too big", HUGE, b"{}", 404, "not_found"),
    ("a message that is not a number", MISSING, b'{"message_id": "alex"}', 400, "bad_request"),
    ("a message that is a bool", MISSING, b'{"message_id": true}', 400, "bad_request"),
    ("a message that is a float", MISSING, b'{"message_id": 1.5}', 400, "bad_request"),
    ("a title that is not a string", MISSING, b'{"title": 42}', 400, "bad_request"),
    ("a title that is a list", MISSING, b'{"title": ["a"]}', 400, "bad_request"),
)


@pytest.mark.parametrize("label,thread_id,raw,status,error", BROKEN, ids=[b[0] for b in BROKEN])
def test_the_branch_of_a_broken_request_is_an_answer_of_its_own(server, label, thread_id,
                                                                raw, status, error):
    """A broken request never answers with the traceback of the server."""
    st, body = _fork(server, thread_id, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st < 500, f"{label} answered {st}: {text[:200]}"
    assert st == status, f"{label} answered {st}: {text[:200]}"
    assert "Traceback (most recent call last)" not in text, f"{label} leaked a traceback"
    data = json.loads(text)
    assert data.get("ok") is False, f"{label} answered {text[:200]}"
    assert data.get("error") == error, f"{label} answered {text[:200]}"


def test_a_message_of_another_conversation_is_refused_over_http(server):
    """The id of a message of another chat is not a place to branch from."""
    tid, _ids = _thread()
    other, other_ids = _thread(None, "northwind asks something else")
    st, body = _fork(server, tid, {"message_id": other_ids[0]})
    assert st == 404, body
    assert json.loads(body)["error"] == "not_found"


def test_a_message_that_is_not_there_is_refused_over_http(server):
    """The id of a message that no row has is a 404, not a crash."""
    tid, _ids = _thread()
    st, body = _fork(server, tid, {"message_id": 999999})
    assert st == 404, body
    assert json.loads(body)["error"] == "not_found"


def test_the_branch_route_is_registered():
    """A route nobody watches is a route nobody knows."""
    from ops_dashboard import routes_chat  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    assert ("POST", "/api/chat/threads/<thread_id>/fork") in set(router.registered())


# ── the page ────────────────────────────────────────────────────────────────

def test_the_page_has_a_button_to_branch_the_conversation():
    """The header of the conversation branches the whole of it."""
    assert 'id="branch-thread"' in CHAT_HTML
    assert 'data-i18n="chat.branch_thread"' in CHAT_HTML


def test_the_page_branches_from_a_message_with_one_click():
    """Every message carries the button, and it asks the server for the
    branch and opens the conversation it made."""
    assert "branch-btn" in CHAT_JS
    assert "/fork" in CHAT_JS
    # The button says what it does, in the language of the person.
    assert "t('chat.branch_here')" in CHAT_JS
    assert "t('chat.branch_thread')" in CHAT_HTML or "chat.branch_thread" in CHAT_HTML
    # The page asks the server for the branch of the conversation it shows.
    assert re.search(r"api\('/api/chat/threads/'\s*\+\s*state\.threadId\s*\+\s*'/fork'", CHAT_JS)
    # And it opens the conversation the server answered with.
    assert "openThread(data.thread_id)" in CHAT_JS
    # The person is told that the branch is there.
    assert "chat.branch_done" in CHAT_JS
    assert "window.notify" in CHAT_JS


def test_the_page_sends_the_id_of_the_message_it_branches_from():
    """The button of a message carries the id of that message."""
    assert "data-message-id" in CHAT_JS
    assert "showBranch" in CHAT_JS
    assert "body.message_id = parseInt(messageId, 10)" in CHAT_JS


def test_the_page_has_no_inline_code():
    """The chat is served with a strict policy: no inline script, no inline
    handler, no inline style."""
    assert not re.search(r"\son[a-z]+\s*=", CHAT_HTML), "an inline handler in chat.html"
    assert "<script>" not in CHAT_HTML, "an inline script in chat.html"
    assert "style=" not in CHAT_HTML, "an inline style in chat.html"
    code = "\n".join(line for line in CHAT_JS.splitlines() if not line.strip().startswith("//"))
    assert not re.search(r"\son[a-z]{3,}\s*=\s*[\"']", code), "an inline handler in chat.js"
    assert not re.search(r"\sstyle\s*=\s*[\"']", code), "an inline style in chat.js"


def test_the_branch_has_a_style_of_its_own():
    """The button is drawn by the stylesheet, not by the page."""
    assert ".branch-btn" in CHAT_CSS

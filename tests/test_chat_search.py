"""The instant full-text search of the chats (task #275).

The search lives in ``ops_dashboard/team_chat.py`` (``search_threads``) and in
``ops_dashboard/routes_chat.py`` (``GET /api/chat/search``); the bar of the
sidebar that uses it is in ``ops_dashboard/web/chat.html`` and
``ops_dashboard/web/chat.js``.

Three things are checked here:

1. **The search itself.** It looks in the titles and in the messages of the
   conversations, without regard to the case; the wildcards of ``LIKE`` are
   escaped (a search for "100%" does not match everything) and the word of
   the person is bound as a parameter (a search for "it's" does not break
   the query). Each conversation comes back with the number of matches it
   holds and the part of the message that matched.

2. **The route over the wire.** An empty or missing word is not an error: it
   is a search with nothing to look for. A limit that is not a number, or a
   negative one, is a clean 400. Nothing here is ever a 500: the bar of the
   sidebar asks this answer on every keystroke.

3. **The page.** The bar is at the top of the sidebar, it asks the route
   with a debounce, it draws the results with their snippet and it opens the
   conversation that was clicked. The page carries no inline code (the
   strict policy of the app does not allow any) and its words are written in
   both languages.

The server of these tests stays on this machine: no provider, no key, no
network and no credit are ever spent here.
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

from ops_dashboard import team_chat

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
CHAT_HTML = (WEB / "chat.html").read_text(encoding="utf-8")
CHAT_JS = (WEB / "chat.js").read_text(encoding="utf-8")
CHAT_CSS = (WEB / "chat.css").read_text(encoding="utf-8")

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")


# ── the database of the tests ───────────────────────────────────────────────

@pytest.fixture()
def chat_db(tmp_path, monkeypatch):
    """A throwaway database: the one of the machine that runs the test is
    never touched."""
    from ops_dashboard import db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "search.db")
    _db.init_db()
    return _db


def _thread(title: str, *messages: str, agent: str = "builtin:ceo") -> int:
    """A conversation of the chat, with the messages it holds."""
    tid = team_chat._new_thread(agent, "direct", title)
    for message in messages:
        team_chat._save(tid, "user", message)
    return tid


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine."""
    from ops_dashboard import db as _db
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "chat.db")
    _db.init_db()
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPS_CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("OPS_VAULT_ROOT", str(tmp_path / "vault"))
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")

    class _Quiet(DashboardHandler):
        def log_message(self, *args):        # silence the noise of every request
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


def _req(base: str, path: str, method: str = "GET"):
    """(status, the body) of a request. A 400 is a status, not an exception."""
    req = urllib.request.Request(f"{base}{path}", method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


# ── 1. the search itself ────────────────────────────────────────────────────

def test_the_search_of_nothing_is_nothing(chat_db):
    """A word that is not there is not a search: it brings no conversation."""
    _thread("Roadmap of the third quarter")
    assert team_chat.search_threads("") == []
    assert team_chat.search_threads("   ") == []
    assert team_chat.search_threads(None) == []


def test_the_search_finds_a_conversation_by_its_title(chat_db):
    tid = _thread("Roadmap of the third quarter")
    found = team_chat.search_threads("roadmap")
    assert [r["thread_id"] for r in found] == [tid]
    assert found[0]["title"] == "Roadmap of the third quarter"


def test_the_search_finds_a_conversation_by_what_its_messages_say(chat_db):
    tid = _thread("hello", "the deployment failed at midnight")
    found = team_chat.search_threads("deployment")
    assert [r["thread_id"] for r in found] == [tid]
    assert "deployment" in found[0]["snippet"]


def test_the_search_ignores_the_case(chat_db):
    tid = _thread("hello", "The Deployment failed")
    for word in ("deployment", "Deployment", "DEPLOYMENT", "dEplOyMeNt"):
        found = team_chat.search_threads(word)
        assert [r["thread_id"] for r in found] == [tid], word


def test_the_search_escapes_the_wildcards_of_like(chat_db):
    """A "%" is a percent sign and not "everything": the wildcards of LIKE
    are escaped, so a search for "100%" finds the chat that says it."""
    _thread("one", "nothing to see here")
    _thread("two", "100% of the work is done")
    found = team_chat.search_threads("100%")
    assert len(found) == 1
    assert "100%" in found[0]["snippet"]
    # The same for the underscore: it is an underscore and not any letter.
    _thread("three", "a_b and aXb")
    assert len(team_chat.search_threads("a_b")) == 1


def test_the_search_does_not_break_with_a_quote(chat_db):
    """The word of the person is bound as a parameter: it can never become
    part of the query."""
    _thread("hello", "it's a quote and a percent sign and a backslash")
    for word in ("it's", "\\", "%", "' OR 1=1 --", '"'):
        found = team_chat.search_threads(word)
        assert isinstance(found, list), word


def test_the_search_counts_the_matches_of_a_conversation(chat_db):
    _thread("pricing", "the price went up", "the price went down", "nothing here")
    found = team_chat.search_threads("price")
    assert len(found) == 1
    assert found[0]["match_count"] == 2


def test_the_title_that_matches_counts_as_a_match(chat_db):
    _thread("pricing", "nothing here")
    found = team_chat.search_threads("pricing")
    assert found[0]["match_count"] == 1


def test_the_snippet_is_the_part_of_the_message_around_the_match(chat_db):
    _thread("long", "a" * 400 + " needle " + "b" * 400)
    found = team_chat.search_threads("needle")
    assert found
    snippet = found[0]["snippet"]
    assert "needle" in snippet
    # It is a snippet: it does not carry the whole message.
    assert len(snippet) < 400
    # It is plain text: no mark of its own.
    assert "<" not in snippet


def test_the_search_respects_the_limit(chat_db):
    for i in range(5):
        _thread(f"chat number {i}", "the same word here")
    assert len(team_chat.search_threads("same", limit=2)) == 2
    assert len(team_chat.search_threads("same", limit=50)) == 5


def test_a_result_says_everything_the_sidebar_needs(chat_db):
    tid = _thread("the release of the week", "the release went out")
    found = team_chat.search_threads("release")
    assert found
    row = found[0]
    for key in ("thread_id", "title", "project_key", "updated_at", "match_count", "snippet"):
        assert key in row, key
    assert row["thread_id"] == tid
    assert row["project_key"] == "general"
    assert row["updated_at"] > 0
    assert row["match_count"] >= 1
    assert isinstance(row["snippet"], str)


def test_the_search_only_brings_conversations_of_the_chat(chat_db):
    """A conversation that is not a chat of the team cannot be opened in the
    page, so the search does not bring it."""
    from ops_dashboard import db
    cid = db.create_conversation("a note that is not a chat")
    db.add_message(cid, "user", "the deployment failed")
    assert team_chat.search_threads("deployment") == []


def test_the_search_of_a_database_that_is_not_there_is_not_a_crash(chat_db, monkeypatch):
    """The search is a convenience of the sidebar: a database that is not
    there answers with no results, never with a traceback."""
    from ops_dashboard import db as _db
    monkeypatch.setattr(_db, "DB_PATH", chat_db.DB_PATH.parent / "gone" / "x.db")
    assert team_chat.search_threads("anything") == []


# ── 2. the route over the wire ──────────────────────────────────────────────

def test_the_search_answers_with_the_conversations_that_say_the_word(server):
    from ops_dashboard import team_chat as tc
    tc._new_thread("builtin:ceo", "direct", "Roadmap of the third quarter")
    st, body = _req(server, "/api/chat/search?q=roadmap")
    assert st == 200, body
    data = json.loads(body)
    assert data["ok"] is True
    assert data["query"] == "roadmap"
    assert len(data["results"]) == 1
    assert "roadmap" in data["results"][0]["title"].lower()
    assert data["results"][0]["thread_id"] > 0


def test_a_search_without_a_word_is_not_an_error(server):
    """An empty or missing word is a search with nothing to look for: it
    answers with no results and with a 200."""
    for path in ("/api/chat/search", "/api/chat/search?q=", "/api/chat/search?q=%20%20"):
        st, body = _req(server, path)
        assert st == 200, (path, body)
        data = json.loads(body)
        assert sorted(data.keys()) == ["ok", "query", "results"], (path, data)
        assert data["ok"] is True, (path, data)
        assert data["query"] == "", (path, data)
        assert data["results"] == [], (path, data)


def test_a_limit_that_is_not_a_number_is_a_clean_400(server):
    for bad in ("abc", "1.5", "1e3", "--1", "+"):
        st, body = _req(server, f"/api/chat/search?q=roadmap&limit={bad}")
        assert st == 400, (bad, st, body)
        data = json.loads(body)
        assert data["ok"] is False
        assert isinstance(data.get("error"), str) and data["error"]


def test_a_negative_limit_is_a_clean_400(server):
    st, body = _req(server, "/api/chat/search?q=roadmap&limit=-1")
    assert st == 400, body
    data = json.loads(body)
    assert data["ok"] is False
    assert data.get("error")


def test_the_limit_is_kept_inside_its_bounds(server):
    """A limit that is too big is not an error: it is a limit."""
    st, body = _req(server, "/api/chat/search?q=roadmap&limit=0")
    assert st == 200, body
    assert json.loads(body)["ok"] is True

    st, body = _req(server, "/api/chat/search?q=roadmap&limit=999999")
    assert st == 200, body
    assert len(json.loads(body)["results"]) <= 50


def test_the_limit_says_how_many_conversations_come_back(server):
    from ops_dashboard import team_chat as tc
    for i in range(4):
        tid = tc._new_thread("builtin:ceo", "direct", f"the roadmap {i}")
        tc._save(tid, "user", "the roadmap is written")
    st, body = _req(server, "/api/chat/search?q=roadmap&limit=2")
    assert st == 200, body
    assert len(json.loads(body)["results"]) == 2


# ── 3. nothing here is ever a 500 ──────────────────────────────────────────

BROKEN_QUERIES = (
    "'", '"', "%", "_", "\\", "%' OR '1'='1", "<script>alert(1)</script>",
    "a" * 5000, "ñ", "\U0001f600", "+", "()", ";DROP TABLE messages;--",
)


@pytest.mark.parametrize("query", BROKEN_QUERIES)
def test_the_search_never_answers_with_a_server_error(server, query):
    from urllib.parse import quote
    st, body = _req(server, "/api/chat/search?q=" + quote(query, safe=""))
    text = body.decode("utf-8", "replace")
    assert st < 500, "the search of a broken word answered " + str(st) + ": " + text[:200]
    assert not any(m in text for m in _ERROR_MARKERS), "the search leaked a traceback"
    assert json.loads(text)["ok"] is True


@pytest.mark.parametrize("limit", ("abc", "-1", "-999", "1.5", "null", "[]", "%20"))
def test_the_limit_never_answers_with_a_server_error(server, limit):
    st, body = _req(server, "/api/chat/search?q=roadmap&limit=" + limit)
    text = body.decode("utf-8", "replace")
    assert st < 500, "the limit " + limit + " answered " + str(st) + ": " + text[:200]
    assert not any(m in text for m in _ERROR_MARKERS), "the limit leaked a traceback"
    assert json.loads(text)["ok"] is (st == 200)


def test_the_search_answers_with_json_always(server):
    st, body = _req(server, "/api/chat/search?q=roadmap")
    assert st == 200
    assert json.loads(body)["ok"] is True


def test_the_wrong_method_of_the_search_is_a_clean_404(server):
    """The search is a read: another method is a clean 404, never a crash."""
    st, body = _req(server, "/api/chat/search", "POST")
    assert st == 404, body
    assert not any(m in body.decode("utf-8", "replace") for m in _ERROR_MARKERS)


def test_the_search_is_a_route_of_the_registry(server):
    """A route that is not asked here is a route nobody watches."""
    from ops_dashboard import routes_chat  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = [path for _method, path in router.registered()]
    assert "/api/chat/search" in registered


# ── 4. the page ─────────────────────────────────────────────────────────────

def test_the_sidebar_has_the_bar_of_the_search():
    assert 'id="chat-search"' in CHAT_HTML
    assert 'id="chat-search-clear"' in CHAT_HTML
    assert 'id="chat-search-results"' in CHAT_HTML
    # The bar is at the top of the list of conversations: it comes before the
    # list of the recent ones.
    assert CHAT_HTML.index('id="chat-search"') < CHAT_HTML.index('id="threads"')


def test_the_page_asks_the_route_of_the_search():
    assert "/api/chat/search" in CHAT_JS
    assert "encodeURIComponent(term)" in CHAT_JS
    # The search waits for the typing to rest: it is asked with a debounce.
    assert "SEARCH_DEBOUNCE" in CHAT_JS
    assert "setTimeout" in CHAT_JS


def test_the_page_draws_the_results_with_their_snippet():
    assert "highlight(r.title, term)" in CHAT_JS
    assert "highlight(snippet, term)" in CHAT_JS
    # The text of the server is escaped before it reaches the page.
    assert "esc(r.thread_id)" in CHAT_JS


def test_a_click_on_a_result_opens_the_conversation():
    assert "openThread(r.thread_id)" in CHAT_JS


def test_the_bar_can_be_cleared():
    assert "$('chat-search-clear')" in CHAT_JS
    assert "clearSearchResults" in CHAT_JS


def test_the_styles_of_the_bar_are_there():
    assert ".chat-search" in CHAT_CSS
    assert ".chat-search-clear" in CHAT_CSS
    assert ".chat-search-results" in CHAT_CSS


def test_the_page_carries_no_inline_code():
    """The page is served with a strict policy: no inline handler and no
    inline script."""
    from ops_dashboard.routes_learning import PAGE_CSP

    assert "script-src 'self'" in PAGE_CSP
    assert "'unsafe-inline'" not in PAGE_CSP
    for match in re.finditer(r"\son([a-z]{3,})\s*=\s*[\"']", CHAT_HTML, re.IGNORECASE):
        raise AssertionError("chat.html carries an inline handler: on" + match.group(1))
    assert "<script>" not in CHAT_HTML


def test_the_words_of_the_search_are_written_in_both_languages():
    en = json.loads((WEB / "i18n" / "chat.en.json").read_text(encoding="utf-8"))["chat"]
    es = json.loads((WEB / "i18n" / "chat.es.json").read_text(encoding="utf-8"))["chat"]
    assert set(en) == set(es)
    for key in ("search_all", "search_placeholder", "search_clear_all",
                "search_matches", "search_none"):
        assert en.get(key, "").strip(), key
        assert es.get(key, "").strip(), key
    # The same placeholders in both languages.
    for key in en:
        assert set(re.findall(r"\{(\w+)\}", en[key])) == set(re.findall(r"\{(\w+)\}", es[key])), key


def test_the_title_is_the_snippet_when_no_message_says_the_word(chat_db):
    """The match is in the title: the title is the part of the conversation
    that says it, so the snippet is never empty."""
    _thread("Roadmap of the third quarter", "nothing here")
    found = team_chat.search_threads("roadmap")
    assert found
    assert found[0]["snippet"]
    assert "Roadmap" in found[0]["snippet"]

"""The chats of the sidebar, grouped by project, and the search that finds them.

Nobody is asked which project a conversation belongs to: it is read from the
projects the app knows (the registry, the repositories marked for code
sessions) and from what the thread says. And the search looks in the title,
in the project and in the messages, with the word bound as a parameter: a
search for "100%" does not bring back every chat.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import chat_projects, db, projects, team_chat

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


@pytest.fixture()
def registry(monkeypatch):
    """Two projects registered, as the app would have them."""
    monkeypatch.setattr(projects, "PROJECTS", [
        projects.Project(key="conductloop", name="ConductLoop", aliases=["conduct loop"]),
        projects.Project(key="trading", name="Trading", aliases=["trading desk"]),
    ])
    return projects.PROJECTS


def _thread(agent_key="builtin:ceo", message="hello"):
    tid = team_chat._new_thread(agent_key, "direct", message)
    return tid


def _say(thread_id, text, role="user"):
    db.add_message(thread_id, role, text)


# ── which project a text talks about ────────────────────────────────────────

def test_a_text_that_names_a_project_belongs_to_it(registry):
    assert chat_projects.classify("how does conductloop work?") == "conductloop"
    assert chat_projects.classify("the Trading desk is slow") == "trading"
    assert chat_projects.classify("CONDUCTLOOP is fine") == "conductloop"


def test_a_text_that_names_no_project_is_general(registry):
    assert chat_projects.classify("what did we do last week?") == chat_projects.GENERAL
    assert chat_projects.classify("") == chat_projects.GENERAL
    assert chat_projects.classify(None) == chat_projects.GENERAL


def test_a_word_inside_another_word_is_not_a_project(registry):
    # "myconductloop" is not the project "conductloop".
    assert chat_projects.classify("myconductloop is a typo") == chat_projects.GENERAL
    # The name of the project is a word of its own.
    assert chat_projects.classify("not-trading-desk") == chat_projects.GENERAL


def test_a_marked_repository_is_a_group_too(chat_db, registry):
    with db.db() as conn:
        now = int(time.time())
        conn.execute("INSERT INTO session_repos (repo_path, project_key, enabled, created_at, updated_at) "
                     "VALUES (?, ?, 1, ?, ?)", ("/tmp/northwind", "", now, now))
    assert chat_projects.classify("let us look at northwind") == "northwind"
    # A repo with a project of its own belongs to that project.
    with db.db() as conn:
        now = int(time.time())
        conn.execute("INSERT INTO session_repos (repo_path, project_key, enabled, created_at, updated_at) "
                     "VALUES (?, ?, 1, ?, ?)", ("/tmp/other", "trading", now, now))
    assert chat_projects.classify("the other repo") == "trading"


def test_the_name_of_a_group_is_the_name_of_the_project(registry):
    assert chat_projects.group_name("conductloop") == "ConductLoop"
    assert chat_projects.group_name("northwind") == "northwind"
    assert chat_projects.group_name(chat_projects.GENERAL) == ""


# ── the threads keep their project ──────────────────────────────────────────

def test_the_threads_table_has_a_project_column(chat_db):
    with db.db() as conn:
        team_chat._ensure_schema(conn)
        cols = set(str(r["name"]) for r in conn.execute("PRAGMA table_info(chat_threads)"))
    assert "project_key" in cols
    # The schema is written again on every call: it must not fail.
    with db.db() as conn:
        team_chat._ensure_schema(conn)
        team_chat._ensure_schema(conn)
        cols2 = set(str(r["name"]) for r in conn.execute("PRAGMA table_info(chat_threads)"))
    assert cols2 == cols


def test_a_new_thread_is_classified_from_its_first_message(chat_db, registry):
    tid = _thread(message="let us fix conductloop today")
    with db.db() as conn:
        row = conn.execute("SELECT project_key FROM chat_threads WHERE conversation_id = ?",
                           (tid,)).fetchone()
    assert row["project_key"] == "conductloop"


def test_a_thread_that_names_a_project_later_joins_it(chat_db, registry):
    tid = _thread(message="hello there")
    with db.db() as conn:
        row = conn.execute("SELECT project_key FROM chat_threads WHERE conversation_id = ?",
                           (tid,)).fetchone()
    assert row["project_key"] == chat_projects.GENERAL
    team_chat._save(tid, "user", "by the way, the trading desk needs a look")
    with db.db() as conn:
        row = conn.execute("SELECT project_key FROM chat_threads WHERE conversation_id = ?",
                           (tid,)).fetchone()
    assert row["project_key"] == "trading"


def test_the_threads_from_before_are_given_a_project(chat_db, registry):
    tid = _thread(message="a chat from before the groups existed")
    with db.db() as conn:
        conn.execute("UPDATE chat_threads SET project_key = NULL WHERE conversation_id = ?", (tid,))
    _say(tid, "it was about conductloop")
    assert team_chat.backfill_project_keys() == 1
    with db.db() as conn:
        row = conn.execute("SELECT project_key FROM chat_threads WHERE conversation_id = ?",
                           (tid,)).fetchone()
    assert row["project_key"] == "conductloop"
    # The second run finds nothing to do: it is idempotent.
    assert team_chat.backfill_project_keys() == 0


def test_the_groups_count_the_chats_of_each_project(chat_db, registry):
    _thread(message="conductloop is broken")
    _thread(message="conductloop again")
    _thread(message="the trading desk")
    _thread(message="nothing in particular")
    threads = team_chat.list_threads()
    groups = team_chat.thread_groups(threads)
    counts = dict()
    for g in groups:
        counts[g["key"]] = g["count"]
    assert counts["conductloop"] == 2
    assert counts["trading"] == 1
    assert counts[chat_projects.GENERAL] == 1
    assert [g["key"] for g in groups][-1] == chat_projects.GENERAL


# ── the search ──────────────────────────────────────────────────────────────

def test_the_search_finds_a_chat_by_its_title(chat_db, registry):
    _thread(message="fix the conductloop login")
    _thread(message="buy more coffee")
    found = team_chat.list_threads(query="conductloop")
    assert len(found) == 1
    assert "conductloop" in found[0]["title"]


def test_the_search_finds_a_chat_by_what_its_messages_say(chat_db, registry):
    tid = _thread(message="a question about nothing in particular")
    _say(tid, "the answer mentions northwind somewhere")
    found = team_chat.list_threads(query="northwind")
    assert len(found) == 1
    assert found[0]["id"] == tid
    # The snippet shows the word that was searched for.
    assert "northwind" in found[0]["snippet"]


def test_the_search_finds_a_chat_by_its_project(chat_db, registry):
    _thread(message="the trading desk needs a look")
    found = team_chat.list_threads(query="trading")
    assert len(found) == 1
    assert found[0]["project_key"] == "trading"


def test_a_search_with_nothing_in_it_returns_everything(chat_db, registry):
    _thread(message="one")
    _thread(message="two")
    assert len(team_chat.list_threads(query="")) == 2
    assert len(team_chat.list_threads(query="   ")) == 2


def test_the_wildcards_of_like_are_escaped(chat_db, registry):
    _thread(message="a chat about nothing")
    _thread(message="100% of the work is done")
    # A search for "%" finds the chat that says it, and only that one.
    found = team_chat.list_threads(query="%")
    assert len(found) == 1
    assert "100%" in found[0]["title"]
    # A search for "_" does not match every title either.
    assert team_chat.list_threads(query="_") == []


def test_a_search_cannot_run_sql(chat_db, registry):
    _thread(message="a chat about nothing")
    team_chat.list_threads(query="'; DROP TABLE chat_threads; --")
    team_chat.list_threads(query="%' OR '1'='1")
    # The table is still there.
    assert len(team_chat.list_threads()) == 1


def test_the_search_of_a_person_sees_the_chats_of_every_agent(chat_db, registry):
    _thread(agent_key="builtin:ceo", message="conductloop from the boss")
    _thread(agent_key="builtin:cto", message="conductloop from the cto")
    # Without a search the sidebar shows the chats of the agent in use.
    assert len(team_chat.list_threads("builtin:ceo")) == 1
    # With a search it looks everywhere: the person is looking for a topic.
    assert len(team_chat.list_threads(query="conductloop")) == 2


# ── the route ───────────────────────────────────────────────────────────────

def test_the_route_answers_with_the_threads_and_the_groups(chat_db, registry):
    from ops_dashboard.server import DashboardHandler

    tid = _thread(message="conductloop is broken")
    _say(tid, "and northwind too")
    _thread(agent_key="builtin:cto", message="northwind from the cto")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), DashboardHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:" + str(srv.server_address[1])
    try:
        data = json.loads(urllib.request.urlopen(base + "/api/chat/threads", timeout=10).read())
        assert data["ok"] and len(data["threads"]) == 2
        keys = [th["project_key"] for th in data["threads"]]
        assert "conductloop" in keys
        groups = dict()
        for g in data["groups"]:
            groups[g["key"]] = g["count"]
        assert groups["conductloop"] == 1
        assert groups[chat_projects.GENERAL] == 1
        found = json.loads(urllib.request.urlopen(
            base + "/api/chat/threads?q=northwind", timeout=10).read())
        # The search looks in the conversations of every agent.
        assert len(found["threads"]) == 2
        assert any("northwind" in (th["snippet"] or "") for th in found["threads"])
        assert found["query"] == "northwind"
    finally:
        srv.shutdown()


# ── the page ────────────────────────────────────────────────────────────────

def test_the_page_has_a_search_box_and_a_button_to_clear_it():
    assert 'id="thread-search"' in CHAT_HTML
    assert 'id="thread-search-clear"' in CHAT_HTML
    assert 'id="threads-no-match"' in CHAT_HTML


@pytest.mark.parametrize("needle", [
    "thread-group-head",     # the header of a group
    "thread-group-count",    # how many chats the group holds
    "thread-list-group",
    "collapsed",             # the group folds away
    "chat.project_general",
    "<mark class=\"hl\">",   # the word that was searched for, marked
    "&q=",
])
def test_the_page_groups_the_chats_and_marks_the_word(needle):
    assert needle in CHAT_JS


def test_the_styles_of_the_groups_and_the_search():
    assert ".thread-search" in CHAT_CSS
    assert ".thread-group-head" in CHAT_CSS
    assert ".thread-group-count" in CHAT_CSS
    assert ".thread-group.collapsed .thread-list-group" in CHAT_CSS
    assert "mark.hl" in CHAT_CSS


def test_the_new_words_are_written_in_both_languages():
    es = json.loads((WEB / "i18n" / "chat.es.json").read_text(encoding="utf-8"))["chat"]
    en = json.loads((WEB / "i18n" / "chat.en.json").read_text(encoding="utf-8"))["chat"]
    assert set(es) == set(en)
    for key in ("search_threads", "search_clear", "search_none", "project_general"):
        assert es[key] and en[key], key

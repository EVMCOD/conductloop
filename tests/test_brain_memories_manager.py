"""The manager of the saved memories (task #299).

The brain had a key/value memory: the preferences the owner wrote down. Task
#299 turns it into a manager — a category, a pinned flag, and a place in
/brain where the owner sees them, edits them and forgets them.

What is checked here:

* **the module** (``ops_dashboard/brain_memories.py``): the five categories,
  the order of the list (the pinned ones first), the search, the filter of
  the category, the summary, the strict validation (an empty key, a value
  that is too long, a category that does not exist, a pinned flag that is
  not a yes or a no), the update that changes only what it is given, the
  forget that takes the embedding with it, and the block of the prompt;
* **the routes** (``/api/brain/memories``): the four answers (the list, the
  save, the change, the forget), the keys that travel URL-encoded, the
  403 of the caller that is not on this machine, and the Zero-500: a body
  that is not JSON, a body that is not an object, a field of the wrong
  type and a query that is not a category are all a 400 with a reason;
* **the prompt**: a pinned memory is in the prompt of the brain and in the
  prompt of the team chat, and it is written once and once only;
* **the page**: the card of /brain, the strict policy (no inline script,
  no inline style, no inline handler) and the words of the card in the two
  languages;
* **the old chain**: ``/api/brain/memory`` answers exactly as before.

    pytest tests/test_brain_memories_manager.py -q
"""
from __future__ import annotations

import io
import json
import re
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

import pytest

from ops_dashboard import brain, brain_memories, db, routes_brain, team_chat

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

BRAIN_HTML = (WEB / "brain.html").read_text(encoding="utf-8")
BRAIN_JS = (WEB / "brain.js").read_text(encoding="utf-8")
BRAIN_CSS = (WEB / "brain.css").read_text(encoding="utf-8")

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")

# The bodies a client can send that are not the body of a route.
MALFORMED = (
    b"{not json",
    b"",
    b"null",
    b"[1,2]",
    json.dumps("a string").encode(),
    b"123",
    b'{"a": tru}',
    b"\xff\xfe not utf-8",
)


# ── the machine of the tests ────────────────────────────────────────────────

@pytest.fixture()
def env(tmp_path, monkeypatch):
    """A throwaway machine: its own database, its own vault."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "memories.db")
    db.init_db()
    return tmp_path


@pytest.fixture()
def server(env):
    """The real handler on an ephemeral port."""
    from ops_dashboard.server import DashboardHandler

    class Handler(DashboardHandler):
        def log_message(self, *args):
            pass

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever,
                     kwargs=dict(poll_interval=0.02), daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    httpd.shutdown()
    httpd.server_close()


class FakeHandler:
    """The handler of the routes, without a server behind it."""

    def __init__(self, path: str, *, local: bool = True, body: bytes = b"{}") -> None:
        self.path = path
        self.local = local
        self.status = None
        self.body = None
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = io.BytesIO(body)

    def _is_local(self) -> bool:
        return self.local

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.status = status
        try:
            self.body = json.loads(body.decode("utf-8"))
        except ValueError:
            self.body = {"raw": body.decode("utf-8", "replace")}


def _route(fn, path: str, *, local: bool = True, body: bytes = b"{}",
           key: str | None = None) -> tuple[int, dict]:
    """The answer of a route of the manager, as (status, body)."""
    handler = FakeHandler(path, local=local, body=body)
    if key is None:
        fn(handler)
    else:
        fn(handler, key)
    return handler.status, handler.body


def _request(base: str, path: str, method: str = "GET", raw: bytes | None = None):
    """The answer of a request over the wire, as (status, body)."""
    request = urllib.request.Request(base + path, data=raw, method=method)
    if raw is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(text)
        except ValueError:
            return exc.code, {"raw": text}


# ── 1. the module ──────────────────────────────────────────────────────────

def test_the_categories_are_the_five_of_the_manager(env):
    assert brain_memories.CATEGORIES == ("preference", "fact", "rule", "goal", "context")
    assert brain_memories.DEFAULT_CATEGORY == "fact"


def test_a_saved_memory_carries_its_category_and_its_pin(env):
    memory = brain_memories.upsert_memory("db", "PostgreSQL", category="fact")
    assert memory["key"] == "db"
    assert memory["value"] == "PostgreSQL"
    assert memory["category"] == "fact"
    assert memory["pinned"] is False


def test_the_memories_are_ordered_with_the_pinned_ones_first(env):
    brain_memories.upsert_memory("a", "first")
    brain_memories.upsert_memory("b", "second")
    brain_memories.upsert_memory("c", "third", pinned=True)
    keys = [m["key"] for m in brain_memories.list_memories()["memories"]]
    assert keys[0] == "c"
    assert set(keys) == {"a", "b", "c"}


def test_the_search_looks_at_the_key_and_at_the_value(env):
    brain_memories.upsert_memory("db", "PostgreSQL")
    brain_memories.upsert_memory("tone", "answer in Spanish")
    assert [m["key"] for m in brain_memories.list_memories(q="postgre")["memories"]] == ["db"]
    assert [m["key"] for m in brain_memories.list_memories(q="tone")["memories"]] == ["tone"]
    assert brain_memories.list_memories(q="nothing here")["memories"] == []


def test_the_category_filter_keeps_one_category(env):
    brain_memories.upsert_memory("a", "1", category="rule")
    brain_memories.upsert_memory("b", "2", category="goal")
    answer = brain_memories.list_memories(category="rule")
    assert [m["key"] for m in answer["memories"]] == ["a"]


def test_the_pinned_filter_keeps_the_pinned_ones(env):
    brain_memories.upsert_memory("a", "1")
    brain_memories.upsert_memory("b", "2", pinned=True)
    answer = brain_memories.list_memories(pinned_only=True)
    assert [m["key"] for m in answer["memories"]] == ["b"]
    assert answer["summary"]["pinned"] == 1


def test_the_summary_counts_the_memories(env):
    brain_memories.upsert_memory("a", "1", category="rule")
    brain_memories.upsert_memory("b", "2", category="rule", pinned=True)
    summary = brain_memories.list_memories()["summary"]
    assert summary["total"] == 2
    assert summary["pinned"] == 1
    assert summary["by_category"]["rule"] == 2


def test_saving_a_memory_again_changes_its_value_and_keeps_its_pin(env):
    brain_memories.upsert_memory("db", "PostgreSQL", pinned=True)
    memory = brain_memories.upsert_memory("db", "MySQL")
    assert memory["value"] == "MySQL"
    assert memory["pinned"] is True


def test_the_update_changes_only_what_it_is_given(env):
    brain_memories.upsert_memory("db", "PostgreSQL", category="fact", pinned=True)
    memory = brain_memories.update_memory("db", value="MySQL")
    assert memory["value"] == "MySQL"
    assert memory["category"] == "fact"
    assert memory["pinned"] is True
    memory = brain_memories.update_memory("db", pinned=False)
    assert memory["value"] == "MySQL"
    assert memory["pinned"] is False


def test_updating_a_memory_that_is_not_there_is_a_not_found(env):
    with pytest.raises(brain_memories.MemoryNotFound):
        brain_memories.update_memory("nothing", value="x")


def test_forgetting_a_memory_takes_it_and_its_embedding(env):
    brain_memories.upsert_memory("db", "PostgreSQL")
    with db.db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO memory_embeddings (key, vector, model, indexed_at) "
            "VALUES (?, ?, ?, ?)", ("db", "[0.1]", "all-MiniLM-L6-v2", 1))
    assert brain_memories.forget_memory("db") is True
    assert brain_memories.list_memories()["memories"] == []
    with db.db() as conn:
        left = conn.execute("SELECT COUNT(*) FROM memory_embeddings WHERE key = ?",
                            ("db",)).fetchone()[0]
    assert left == 0


def test_forgetting_a_memory_that_is_not_there_says_so(env):
    assert brain_memories.forget_memory("nothing") is False


@pytest.mark.parametrize("key,value,category,pinned", [
    ("", "a value", "fact", None),
    ("   ", "a value", "fact", None),
    ("k" * 121, "a value", "fact", None),
    ("key", "", "fact", None),
    ("key", "v" * 4001, "fact", None),
    ("key", "a value", "not-a-category", None),
    ("key", "a value", "fact", "yes"),
    ("key", "a value", "fact", 1),
])
def test_what_cannot_be_stored_is_refused_with_a_clean_error(env, key, value, category, pinned):
    with pytest.raises(brain_memories.MemoryValidationError):
        brain_memories.upsert_memory(key, value, category=category, pinned=pinned)


def test_a_key_that_is_not_a_string_is_refused(env):
    with pytest.raises(brain_memories.MemoryValidationError):
        brain_memories.upsert_memory(42, "a value")
    with pytest.raises(brain_memories.MemoryValidationError):
        brain_memories.upsert_memory("key", ["a value"])


def test_the_longest_key_and_the_longest_value_are_accepted(env):
    memory = brain_memories.upsert_memory("k" * 120, "v" * 4000)
    assert len(memory["key"]) == 120
    assert len(memory["value"]) == 4000


# ── 2. the block of the prompt ─────────────────────────────────────────────

def test_the_block_of_the_prompt_is_empty_when_nothing_is_pinned(env):
    brain_memories.upsert_memory("db", "PostgreSQL")
    assert brain_memories.pinned_context_block() == ""


def test_the_block_of_the_prompt_carries_the_pinned_memories(env):
    brain_memories.upsert_memory("db", "PostgreSQL")
    brain_memories.upsert_memory("tone", "answer in Spanish", pinned=True)
    block = brain_memories.pinned_context_block()
    assert "## Pinned Owner Memories" in block
    assert "tone: answer in Spanish" in block
    # the memory that is not pinned is not in the block
    assert "PostgreSQL" not in block


def test_the_block_of_the_prompt_is_the_same_every_time(env):
    brain_memories.upsert_memory("a", "one", pinned=True)
    brain_memories.upsert_memory("b", "two", pinned=True)
    assert brain_memories.pinned_context_block() == brain_memories.pinned_context_block()


def test_the_block_of_the_prompt_never_grows_past_its_budget(env):
    brain_memories.upsert_memory("a", "x" * 500, pinned=True)
    brain_memories.upsert_memory("b", "y" * 500, pinned=True)
    block = brain_memories.pinned_context_block(max_chars=200)
    assert len(block) <= 200
    assert block


def test_the_block_of_the_prompt_never_raises(env, monkeypatch):
    """A database that cannot be read loses the block, not the turn."""
    def _boom(*args, **kwargs):
        raise RuntimeError("no database here")

    monkeypatch.setattr(brain_memories, "_pinned_rows", _boom)
    assert brain_memories.pinned_context_block() == ""


# ── 3. the routes ──────────────────────────────────────────────────────────

def test_the_route_lists_the_memories(env):
    brain_memories.upsert_memory("db", "PostgreSQL")
    status, body = _route(routes_brain.brain_memories_list, "/api/brain/memories")
    assert status == 200
    assert body["ok"] is True
    assert [m["key"] for m in body["memories"]] == ["db"]
    assert body["summary"]["total"] == 1


def test_the_route_filters_what_it_is_asked(env):
    brain_memories.upsert_memory("db", "PostgreSQL", category="fact")
    brain_memories.upsert_memory("tone", "Spanish", category="preference", pinned=True)
    status, body = _route(routes_brain.brain_memories_list,
                           "/api/brain/memories?category=preference")
    assert status == 200
    assert [m["key"] for m in body["memories"]] == ["tone"]
    status, body = _route(routes_brain.brain_memories_list,
                           "/api/brain/memories?pinned=1")
    assert [m["key"] for m in body["memories"]] == ["tone"]
    status, body = _route(routes_brain.brain_memories_list,
                           "/api/brain/memories?q=postgre")
    assert [m["key"] for m in body["memories"]] == ["db"]


def test_the_route_saves_a_memory(env):
    raw = json.dumps({"key": "db", "value": "PostgreSQL",
                      "category": "fact", "pinned": True}).encode()
    status, body = _route(routes_brain.brain_memories_create,
                           "/api/brain/memories", body=raw)
    assert status == 201
    assert body["memory"]["key"] == "db"
    assert body["memory"]["pinned"] is True
    assert brain_memories.list_memories()["summary"]["total"] == 1


def test_the_route_changes_a_memory(env):
    brain_memories.upsert_memory("db", "PostgreSQL")
    raw = json.dumps({"value": "MySQL"}).encode()
    status, body = _route(routes_brain.brain_memories_update,
                           "/api/brain/memories/db", body=raw, key="db")
    assert status == 200
    assert body["memory"]["value"] == "MySQL"


def test_the_route_forgets_a_memory(env):
    brain_memories.upsert_memory("db", "PostgreSQL")
    status, body = _route(routes_brain.brain_memories_delete,
                           "/api/brain/memories/db", key="db")
    assert status == 200
    assert body["ok"] is True
    assert brain_memories.list_memories()["memories"] == []


def test_the_route_says_that_the_memory_is_not_there(env):
    status, body = _route(routes_brain.brain_memories_update,
                           "/api/brain/memories/nothing",
                           body=json.dumps({"value": "x"}).encode(), key="nothing")
    assert status == 404
    assert body["ok"] is False
    status, body = _route(routes_brain.brain_memories_delete,
                           "/api/brain/memories/nothing", key="nothing")
    assert status == 404
    assert body["ok"] is False


def test_a_key_that_travels_encoded_comes_back_the_same(env):
    key = "db principal / año"
    brain_memories.upsert_memory(key, "PostgreSQL")
    status, body = _route(routes_brain.brain_memories_update,
                           "/api/brain/memories/" + quote(key, safe=""),
                           body=json.dumps({"value": "MySQL"}).encode(),
                           key=quote(key, safe=""))
    assert status == 200
    assert body["memory"]["key"] == key
    assert body["memory"]["value"] == "MySQL"
    status, body = _route(routes_brain.brain_memories_delete,
                           "/api/brain/memories/" + quote(key, safe=""),
                           key=quote(key, safe=""))
    assert status == 200
    assert brain_memories.list_memories()["memories"] == []


def test_the_caller_that_is_not_on_this_machine_is_refused(env):
    for fn, key in ((routes_brain.brain_memories_list, None),
                    (routes_brain.brain_memories_create, None),
                    (routes_brain.brain_memories_update, "db"),
                    (routes_brain.brain_memories_delete, "db")):
        status, body = _route(fn, "/api/brain/memories", local=False, key=key)
        assert status == 403, fn
        assert body["ok"] is False
        assert body["error"] == "local_only"


@pytest.mark.parametrize("raw", MALFORMED)
def test_a_body_that_is_not_a_body_is_a_400(env, raw):
    status, body = _route(routes_brain.brain_memories_create,
                           "/api/brain/memories", body=raw)
    assert status == 400
    assert body["ok"] is False
    assert body["error"]


@pytest.mark.parametrize("payload", [
    {"key": 42, "value": "a value"},
    {"key": "db", "value": ["a value"]},
    {"key": "db", "value": "a value", "category": 7},
    {"key": "db", "value": "a value", "pinned": "yes"},
    {"key": "db", "value": "a value", "pinned": 1},
    {"key": "", "value": "a value"},
    {"key": "db", "value": ""},
])
def test_a_field_of_the_wrong_type_is_a_400(env, payload):
    raw = json.dumps(payload).encode()
    status, body = _route(routes_brain.brain_memories_create,
                           "/api/brain/memories", body=raw)
    assert status == 400
    assert body["ok"] is False
    assert body["error"]


def test_a_query_that_is_not_a_category_is_a_400(env):
    status, body = _route(routes_brain.brain_memories_list,
                           "/api/brain/memories?category=nope")
    assert status == 400
    assert body["ok"] is False
    status, body = _route(routes_brain.brain_memories_list,
                           "/api/brain/memories?pinned=maybe")
    assert status == 400
    assert body["ok"] is False


def test_the_old_routes_answer_exactly_as_before(env):
    """The chain of /api/brain/memory is not touched by the manager."""
    status, body = _route(routes_brain.brain_memory, "/api/brain/memory")
    assert status == 200
    assert body == []
    raw = json.dumps({"key": "db", "value": "PostgreSQL"}).encode()
    status, body = _route(routes_brain.brain_memory_set,
                           "/api/brain/memory", body=raw)
    assert status == 200
    assert body["ok"] is True
    status, body = _route(routes_brain.brain_memory, "/api/brain/memory")
    assert body == [{"key": "db", "value": "PostgreSQL", "updated_at": body[0]["updated_at"]}]


# ── 4. over the wire ───────────────────────────────────────────────────────

def test_the_manager_answers_over_the_wire(server):
    status, body = _request(server, "/api/brain/memories")
    assert status == 200
    assert body["ok"] is True
    assert body["memories"] == []

    raw = json.dumps({"key": "db", "value": "PostgreSQL",
                      "category": "fact", "pinned": True}).encode()
    status, body = _request(server, "/api/brain/memories", "POST", raw)
    assert status == 201
    assert body["memory"]["pinned"] is True

    status, body = _request(server, "/api/brain/memories")
    assert [m["key"] for m in body["memories"]] == ["db"]
    assert body["summary"]["pinned"] == 1


def test_the_key_of_the_url_comes_back_the_same_over_the_wire(server):
    key = "db principal / año"
    raw = json.dumps({"key": key, "value": "PostgreSQL"}).encode()
    status, body = _request(server, "/api/brain/memories", "POST", raw)
    assert status == 201
    path = "/api/brain/memories/" + quote(key, safe="")
    status, body = _request(server, path, "PATCH",
                            json.dumps({"value": "MySQL"}).encode())
    assert status == 200
    assert body["memory"]["key"] == key
    assert body["memory"]["value"] == "MySQL"
    status, body = _request(server, path, "DELETE")
    assert status == 200
    status, body = _request(server, "/api/brain/memories")
    assert body["memories"] == []


@pytest.mark.parametrize("raw", MALFORMED)
def test_no_malformed_body_is_a_500_over_the_wire(server, raw):
    status, body = _request(server, "/api/brain/memories", "POST", raw)
    assert status < 500, (raw, status, body)
    if status >= 400:
        assert body.get("ok") is False
        assert body.get("error")


def test_the_manager_never_answers_a_500(server):
    """Every write and every read of the manager, with the bodies and the
    queries a client can send."""
    paths = ["/api/brain/memories", "/api/brain/memories/db", "/api/brain/memories/x%20y"]
    for path in paths:
        for method in ("POST", "PATCH", "PUT", "DELETE"):
            for raw in MALFORMED:
                status, body = _request(server, path, method, raw)
                assert status < 500, (path, method, raw, status)
                text = json.dumps(body)
                assert not any(m in text for m in _ERROR_MARKERS), (path, method, text[:200])
    for query in ("", "?q=", "?q=%20", "?category=nope", "?pinned=maybe", "?pinned=1",
                  "?q=a&category=fact&pinned=0"):
        status, body = _request(server, "/api/brain/memories" + query)
        assert status < 500, (query, status)


# ── 5. the prompt ──────────────────────────────────────────────────────────

def test_a_pinned_memory_is_in_the_prompt_of_the_brain(env):
    brain_memories.upsert_memory("tone", "answer in Spanish", pinned=True)
    pinned, preferences = brain._memory_prompt_parts()
    assert "## Pinned Owner Memories" in pinned
    assert "tone: answer in Spanish" in pinned
    # the memory is written once and once only
    assert "tone" not in preferences


def test_a_memory_that_is_not_pinned_stays_in_the_preferences(env):
    brain_memories.upsert_memory("db", "PostgreSQL")
    pinned, preferences = brain._memory_prompt_parts()
    assert pinned == ""
    assert "db: PostgreSQL" in preferences


def test_a_pinned_memory_is_in_the_prompt_of_the_team_chat(env):
    brain_memories.upsert_memory("tone", "answer in Spanish", pinned=True)
    agent = {"name": "Alex", "title": "Engineer", "description": "", "skills": "notes"}
    system = team_chat.agent_system(agent, "", "")
    assert "## Pinned Owner Memories" in system
    assert "tone: answer in Spanish" in system


def test_the_prompt_of_the_team_chat_is_whole_when_the_database_is_not(env, monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError("no database here")

    monkeypatch.setattr(brain_memories, "pinned_context_block", _boom)
    agent = {"name": "Alex", "title": "Engineer", "description": "", "skills": "notes"}
    assert "Alex" in team_chat.agent_system(agent, "", "")


# ── 6. the page ────────────────────────────────────────────────────────────

def test_the_page_has_the_manager_of_the_memories():
    assert "brain.memories_title" in BRAIN_HTML
    for element in ('id="mem-summary"', 'id="mem-filters"', 'id="mem-q"',
                    'id="mem-key"', 'id="mem-value"', 'id="mem-category"',
                    'id="mem-pinned"', 'id="mem-add-button"', 'id="mem-list"'):
        assert element in BRAIN_HTML, element
    for pill in ("all", "pinned", "preference", "fact", "rule", "goal", "context"):
        assert f'data-mem-filter="{pill}"' in BRAIN_HTML, pill


def test_the_script_of_the_page_has_the_manager():
    for name in ("loadMemories", "renderMemories", "memCard", "memApi"):
        assert name in BRAIN_JS, name
    for action in ("data-mem-pin", "data-mem-edit", "data-mem-forget", "data-mem-save"):
        assert action in BRAIN_JS, action
    assert "/api/brain/memories" in BRAIN_JS


def test_the_styles_of_the_manager_are_in_the_stylesheet():
    for name in (".mem-card", ".mem-filters", ".mem-search", ".mem-add", ".mem-badge"):
        assert name in BRAIN_CSS, name
    # the colours of the page come from the design system
    assert "var(--cl-" in BRAIN_CSS
    assert ":root" not in BRAIN_CSS


def test_the_page_carries_no_inline_code():
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", BRAIN_HTML, re.I)
    assert not re.search(r"""\sstyle\s*=""", BRAIN_HTML)
    assert not re.search(r"""\son[a-z]+\s*=""", BRAIN_HTML, re.I)
    assert not re.search(r"""\sstyle\s*=\s*["']""", BRAIN_JS)
    assert not re.search(r"\.style\s*=", BRAIN_JS)
    assert "@media" not in BRAIN_HTML
    assert "@media" not in BRAIN_JS


def test_the_words_of_the_manager_are_in_the_two_languages():
    en = json.loads((I18N / "brain.en.json").read_text(encoding="utf-8"))["brain"]
    es = json.loads((I18N / "brain.es.json").read_text(encoding="utf-8"))["brain"]
    assert set(en) == set(es)
    for key in ("memories_title", "memories_all", "memories_pinned", "memories_preference",
                "memories_fact", "memories_rule", "memories_goal", "memories_context",
                "memories_pin", "memories_unpin", "memories_edit", "memories_forget",
                "memories_save", "memories_cancel", "memories_add"):
        assert en[key] and es[key], key

"""The brain group, out of the monolith (task #33).

``/api/brain/*`` moved onto the shared route registry
(``ops_dashboard/routes_brain.py``). This file pins what the move must not
change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies (the question
  and its answer, the conversations, the preferences of the person, the
  providers, the templates, the map of the brain, the search, the key of a
  provider);
* the same corners of the old chain: a question that is not there is a 400
  "question required", a body that is not JSON is a 400 "bad json", a
  conversation that is not there is a 404 "not found", and a stream without
  a question is a 400 with the plain body "missing question";
* the same security: the reads need a session from outside the machine, the
  writes need one too, and the key of a provider refuses anybody who is not
  at the machine (403 "local only").

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

BRAIN_ROUTES = (
    ("GET", "/api/brain/ask"),
    ("POST", "/api/brain/ask"),
    ("GET", "/api/brain/ask-tools"),
    ("POST", "/api/brain/ask-tools"),
    ("GET", "/api/brain/stream"),
    ("GET", "/api/brain/conversations"),
    ("GET", "/api/brain/conversation"),
    ("GET", "/api/brain/conversation/export"),
    ("GET", "/api/brain/briefing"),
    ("GET", "/api/brain/providers"),
    ("GET", "/api/brain/templates"),
    ("GET", "/api/brain/memory"),
    ("POST", "/api/brain/memory"),
    ("GET", "/api/brain/grafo"),
    ("GET", "/api/brain/search"),
    ("POST", "/api/brain/providers/key"),
)


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from ops_dashboard import db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "brain.db")
    _db.init_db()
    return _db


@pytest.fixture()
def server(db, tmp_path, monkeypatch):
    """The real handler on a real port; ``peer`` fakes where the request came
    from (another machine on the LAN)."""
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path))
    servers: list[ThreadingHTTPServer] = []

    def start(peer: str | None = None) -> str:
        class Handler(DashboardHandler):
            def setup(self):
                super().setup()
                if peer:
                    self.client_address = (peer, 51000)

            def log_message(self, *args):
                pass

        port = _free_port()
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        servers.append(httpd)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{port}"

    yield start
    for httpd in servers:
        httpd.shutdown()


def _req(base: str, path: str, method: str = "GET", body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{base}{path}", data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _req_raw(base: str, path: str, raw: bytes, method: str = "POST"):
    """A body that is not JSON (the client of the brain may send anything)."""
    req = urllib.request.Request(f"{base}{path}", data=raw, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _q(path: str, **params) -> str:
    """The path with its query string, encoded."""
    query = urllib.parse.urlencode(params)
    return f"{path}?{query}"


class _FakeProvider:
    """A provider that answers without a network and without a key."""

    name = "mock"
    model = "mock-model"

    def __init__(self, *, with_tools: bool = True):
        self._with_tools = with_tools
        self.calls: list = []

    def supports_tools(self) -> bool:
        return self._with_tools

    def ask_with_tools(self, system, messages, tools, on_tool_call=None):
        self.calls.append({"system": system, "messages": messages})
        if on_tool_call:
            on_tool_call("search", {"q": "northwind"}, {"ok": True})
        return "the answer of the tools"

    def stream(self, system, messages):
        self.calls.append({"system": system, "messages": messages})
        return iter(["the ", "answer ", "of the stream"])


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_brain_routes_are_registered():
    """The group left server.py: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in BRAIN_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_brain_group_back():
    """The point of the move: server.py does not answer the brain any more."""
    import re
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    # No branch of the old chain answers a path of the group any more.
    assert not re.search(r'path == "/api/brain/', src)
    # And the private helpers of the group moved with it.
    for gone in ("self._brain_ask()", "self._brain_ask_tools()", "self._brain_stream()",
                 "self._brain_grafo()", "self._brain_memory_set()", "self._provider_set_key()"):
        assert gone not in src, gone


# ── the same answers as before ────────────────────────────────────────────

def test_the_brain_answers_the_question_with_its_citations(server, db, monkeypatch):
    """POST /api/brain/ask — the answer, the citations and the provider."""
    from ops_dashboard import brain

    seen: dict = {}

    def _ask(question, **kwargs):
        seen["question"] = question
        seen.update(kwargs)
        return brain.BrainAnswer(
            answer="the answer of northwind",
            citations=[{"source": "obsidian", "title": "The plan of northwind",
                        "path": "northwind/plan.md"}],
            provider="mock", model="mock-model",
            project_key=kwargs.get("project_key"), duration_ms=42,
        )

    monkeypatch.setattr(brain, "ask", _ask)
    st, body, ctype = _req(server(), "/api/brain/ask", method="POST",
                           body={"question": "what is the plan of northwind?"})
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["answer"] == "the answer of northwind"
    assert data["citations"][0]["title"] == "The plan of northwind"
    assert data["provider"] == "mock"
    assert data["model"] == "mock-model"
    assert data["duration_ms"] == 42
    # The question reached the brain as it was asked.
    assert seen["question"] == "what is the plan of northwind?"


def test_the_answer_is_the_json_of_before(server, db, monkeypatch):
    """The bytes do not change: the indented JSON (indent 2, ensure_ascii
    False) the reader has always got."""
    from ops_dashboard import brain

    monkeypatch.setattr(brain, "ask", lambda q, **kw: brain.BrainAnswer(
        answer="the answer", citations=[], provider="mock", model="mock-model"))
    st, body, ctype = _req(server(), "/api/brain/ask", method="POST",
                           body={"question": "what does alex know?"})
    assert st == 200 and ctype == "application/json"
    expected = {
        "conversation_id": 1,
        "answer": "the answer",
        "citations": [],
        "provider": "mock",
        "model": "mock-model",
        "project_key": None,
        "duration_ms": 0,
        "memory_proposals": [],
    }
    assert body == json.dumps(expected, ensure_ascii=False, default=str, indent=2).encode()
    # Not the compact serialization of the error bodies.
    assert body != json.dumps(expected, default=str).encode()


def test_the_question_may_be_scoped_to_one_project(server, db, monkeypatch):
    """The scope travels with the question, so the RAG cannot answer it with
    the files of another business."""
    from ops_dashboard import brain

    seen: dict = {}

    def _ask(question, **kwargs):
        seen.update(kwargs)
        return brain.BrainAnswer(answer="the answer", citations=[], provider="mock",
                                  model="mock-model", project_key=kwargs.get("project_key"))

    monkeypatch.setattr(brain, "ask", _ask)
    st, body, _ = _req(server(), "/api/brain/ask", method="POST",
                        body={"question": "what does northwind know?", "project_key": "northwind"})
    assert st == 200
    assert seen["project_key"] == "northwind"
    assert json.loads(body)["project_key"] == "northwind"


def test_a_question_that_is_not_there_is_a_400(server, db):
    """Before the move a missing question was a 400 with this body."""
    st, body, ctype = _req(server(), "/api/brain/ask", method="POST", body={})
    assert st == 400
    assert ctype == "application/json"
    assert body == b'{"error":"question required"}'


def test_an_empty_question_is_a_400_too(server, db):
    """An empty question is no question: the same 400."""
    st, body, _ = _req(server(), "/api/brain/ask", method="POST", body={"question": "   "})
    assert st == 400
    assert body == b'{"error":"question required"}'


def test_a_body_that_is_not_json_is_a_400(server, db):
    """Before the move a body that is not JSON was a 400 "bad json"."""
    st, body, ctype = _req_raw(server(), "/api/brain/ask", b"{not json")
    assert st == 400
    assert ctype == "application/json"
    assert body == b'{"error":"bad json"}'


def test_the_turn_is_saved_in_a_conversation(server, db, monkeypatch):
    """A question without a conversation opens one and answers with its id."""
    from ops_dashboard import brain

    monkeypatch.setattr(brain, "ask", lambda q, **kw: brain.BrainAnswer(
        answer="the answer", citations=[], provider="mock", model="mock-model"))
    st, body, _ = _req(server(), "/api/brain/ask", method="POST",
                        body={"question": "what does alex know?"})
    assert st == 200
    conv_id = json.loads(body)["conversation_id"]
    assert conv_id
    # The turn is in the database, and the conversation can be read back.
    st, body, _ = _req(server(), _q("/api/brain/conversation", id=conv_id))
    assert st == 200
    data = json.loads(body)
    assert data["conversation"]["id"] == conv_id
    assert [m["role"] for m in data["messages"]] == ["user", "assistant"]
    assert data["messages"][0]["content"] == "what does alex know?"


def test_the_tools_answer_the_question_with_the_log_of_the_calls(server, db, monkeypatch):
    """POST /api/brain/ask-tools — the answer and the log of the tools."""
    from ops_dashboard import brain

    provider = _FakeProvider()
    monkeypatch.setattr(brain, "resolve_provider", lambda name: provider)
    st, body, ctype = _req(server(), "/api/brain/ask-tools", method="POST",
                            body={"question": "what does northwind know?"})
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["answer"] == "the answer of the tools"
    assert data["provider"] == "mock"
    assert data["tool_log"] == [{"name": "search", "args": {"q": "northwind"}, "ok": True}]


def test_a_provider_without_tools_is_a_400(server, db, monkeypatch):
    """Before the move a provider that cannot call tools was a 400."""
    from ops_dashboard import brain

    monkeypatch.setattr(brain, "resolve_provider", lambda name: _FakeProvider(with_tools=False))
    st, body, ctype = _req(server(), "/api/brain/ask-tools", method="POST",
                            body={"question": "what does alex know?"})
    assert st == 400
    assert ctype == "application/json"
    assert body == b'{"error":"provider does not support tools"}'


def test_a_question_that_is_not_there_is_a_400_for_the_tools_too(server, db):
    """The same 400 of the plain question."""
    st, body, _ = _req(server(), "/api/brain/ask-tools", method="POST", body={})
    assert st == 400
    assert body == b'{"error":"question required"}'


def test_the_stream_answers_with_the_events(server, db, monkeypatch):
    """GET /api/brain/stream — the SSE of the answer: meta, deltas, done."""
    from ops_dashboard import brain

    monkeypatch.setattr(brain, "resolve_provider", lambda name: _FakeProvider())
    monkeypatch.setattr(brain, "_retrieve", lambda q, k=8, project_key=None: [])
    st, body, ctype = _req(server(), _q("/api/brain/stream", question="what does alex know?"))
    assert st == 200
    assert ctype == "text/event-stream"
    events = [json.loads(line[len("data: "):]) for line in body.decode("utf-8").splitlines()
              if line.startswith("data: ")]
    assert events[0]["type"] == "meta"
    assert events[0]["provider"] == "mock"
    assert [e for e in events if e["type"] == "delta"] == [
        {"type": "delta", "content": "the "},
        {"type": "delta", "content": "answer "},
        {"type": "delta", "content": "of the stream"},
    ]
    assert events[-1] == {"type": "done"}


def test_a_stream_without_a_question_is_a_400(server, db):
    """Before the move this was a 400 with the plain body "missing
    question" (not the JSON one of the other routes)."""
    st, body, ctype = _req(server(), "/api/brain/stream")
    assert st == 400
    assert body == b"missing question"
    assert ctype != "application/json"


def test_the_conversations_are_listed(server, db):
    """GET /api/brain/conversations — the conversations, the newest first."""
    from ops_dashboard import db as _db
    _db.save_conversation_turn(title="The plan of northwind", user_content="what is it?",
                                assistant_content="the plan of northwind")
    st, body, ctype = _req(server(), "/api/brain/conversations")
    assert st == 200
    assert ctype == "application/json"
    rows = json.loads(body)
    assert len(rows) == 1
    assert rows[0]["title"] == "The plan of northwind"
    # The answer is still the indented JSON of before.
    assert body == json.dumps(rows, ensure_ascii=False, default=str, indent=2).encode()


def test_the_number_of_conversations_is_the_one_that_is_asked_for(server, db, monkeypatch):
    from ops_dashboard import db as _db
    seen: dict = {}

    def _list(limit=20, agent_key=None):
        seen["limit"] = limit
        seen["agent_key"] = agent_key
        return []

    monkeypatch.setattr(_db, "list_conversations", _list)
    st, _, _ = _req(server(), _q("/api/brain/conversations", limit=3))
    assert st == 200
    assert seen["limit"] == 3
    assert seen["agent_key"] is None


def test_the_conversations_of_one_agent_are_asked_for_by_its_id(server, db, monkeypatch):
    from ops_dashboard import db as _db
    seen: dict = {}

    def _list(limit=20, agent_key=None):
        seen["agent_key"] = agent_key
        return []

    monkeypatch.setattr(_db, "list_conversations", _list)
    st, _, _ = _req(server(), _q("/api/brain/conversations", member_id=7))
    assert st == 200
    assert seen["agent_key"] == "m:7"


def test_a_limit_that_is_not_a_number_is_the_default(server, db):
    """Before the move a limit that is not a number was the default of 50."""
    st, body, _ = _req(server(), _q("/api/brain/conversations", limit="many"))
    assert st == 200
    assert json.loads(body) == []


def test_a_conversation_that_is_not_there_is_a_404(server, db):
    """Before the move a conversation that is not there was a 404."""
    st, body, ctype = _req(server(), _q("/api/brain/conversation", id=404))
    assert st == 404
    assert ctype == "application/json"
    assert body == b'{"error":"not found"}'


def test_the_conversation_is_exported_as_markdown(server, db):
    """GET /api/brain/conversation/export — the chat as a file to keep."""
    from ops_dashboard import db as _db
    conv_id = _db.save_conversation_turn(title="The plan of northwind",
                                         user_content="what is it?",
                                         assistant_content="the plan of northwind")
    req = urllib.request.Request(f"{server()}/api/brain/conversation/export?id={conv_id}")
    with urllib.request.urlopen(req, timeout=20) as r:
        st, body, ctype = r.status, r.read(), r.headers.get("Content-Type")
        disposition = r.headers.get("Content-Disposition")
    assert st == 200
    assert ctype == "text/markdown; charset=utf-8"
    assert "The plan of northwind" in body.decode("utf-8")
    assert "the plan of northwind" in body.decode("utf-8")
    # An attachment, so the page can save it with <a download>.
    assert disposition == f'attachment; filename="conversation-{conv_id}.md"'


def test_a_conversation_that_is_not_there_is_a_404_for_the_export_too(server, db):
    st, body, _ = _req(server(), _q("/api/brain/conversation/export", id=404))
    assert st == 404
    assert body == b'{"error":"not found"}'


def test_the_preferences_are_listed(server, db):
    """GET /api/brain/memory — what the person asked the brain to remember."""
    from ops_dashboard import db as _db
    _db.memory_set("language", "the language of alex")
    st, body, ctype = _req(server(), "/api/brain/memory")
    assert st == 200
    assert ctype == "application/json"
    rows = json.loads(body)
    assert len(rows) == 1
    assert rows[0]["key"] == "language"
    assert rows[0]["value"] == "the language of alex"


def test_a_preference_is_set(server, db):
    """POST /api/brain/memory — one more thing to remember."""
    st, body, ctype = _req(server(), "/api/brain/memory", method="POST",
                            body={"key": "language", "value": "the language of northwind"})
    assert st == 200
    assert ctype == "application/json"
    assert body == b'{"ok":true}'
    # And it is there for the next question.
    st, body, _ = _req(server(), "/api/brain/memory")
    assert json.loads(body)[0]["value"] == "the language of northwind"


def test_a_preference_without_a_key_is_a_400(server, db):
    """Before the move a preference without a key was a 400."""
    st, body, ctype = _req(server(), "/api/brain/memory", method="POST", body={"value": "northwind"})
    assert st == 400
    assert ctype == "application/json"
    assert body == b'{"error":"key and value required"}'


def test_a_body_that_is_not_json_is_a_400_for_the_preferences_too(server, db):
    st, body, _ = _req_raw(server(), "/api/brain/memory", b"{not json")
    assert st == 400
    assert body == b'{"error":"bad json"}'


def test_the_briefing_is_answered(server, db, monkeypatch):
    """GET /api/brain/briefing — the standing brief of the day."""
    from ops_dashboard import brain
    monkeypatch.setattr(brain, "briefing", lambda locale=None: "# The brief of northwind")
    st, body, ctype = _req(server(), "/api/brain/briefing")
    assert st == 200
    assert ctype == "application/json"
    assert json.loads(body) == {"text": "# The brief of northwind"}


def test_the_providers_are_answered_without_their_keys(server, db, monkeypatch):
    """GET /api/brain/providers — which provider answers. Never the key."""
    from ops_dashboard import brain
    monkeypatch.setattr(brain, "list_providers_status", lambda: [
        {"name": "mock", "available": True, "model": "mock-model", "base_url": "",
         "local": True, "key_storage": None}])
    st, body, ctype = _req(server(), "/api/brain/providers")
    assert st == 200
    assert ctype == "application/json"
    rows = json.loads(body)
    assert rows[0]["name"] == "mock"
    assert rows[0]["available"] is True
    # No key is ever in the answer.
    assert "api_key" not in body.decode("utf-8")


def test_the_templates_are_answered(server, db):
    """GET /api/brain/templates — the prompts to start a question from."""
    from ops_dashboard import templates
    st, body, ctype = _req(server(), "/api/brain/templates")
    assert st == 200
    assert ctype == "application/json"
    rows = json.loads(body)
    assert rows == templates.list_templates()


def test_the_map_of_the_brain_is_answered(server, db):
    """GET /api/brain/grafo — the radial graph of what the brain holds."""
    st, body, ctype = _req(server(), "/api/brain/grafo")
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["center"] == {"id": "center", "label": "Brain", "type": "center"}
    assert "nodes" in data and "edges" in data


def test_the_conversations_are_searched(server, db):
    """GET /api/brain/search?q= — the conversations that mention the words."""
    from ops_dashboard import db as _db
    _db.save_conversation_turn(title="The plan of northwind",
                                user_content="what is the plan of northwind?",
                                assistant_content="the plan of northwind")
    _db.save_conversation_turn(title="The notes of alex",
                                user_content="what did alex write?",
                                assistant_content="the notes of alex")
    st, body, ctype = _req(server(), _q("/api/brain/search", q="northwind"))
    assert st == 200
    assert ctype == "application/json"
    rows = json.loads(body)["rows"]
    # The search answers the messages that mention the words (the question
    # and the answer of the conversation of northwind).
    assert len(rows) == 2
    for row in rows:
        assert "northwind" in (row["content"] or "").lower() or \
            "northwind" in (row["title"] or "").lower()
    # Without a question every message is answered.
    st, body, _ = _req(server(), "/api/brain/search")
    assert len(json.loads(body)["rows"]) == 4


def test_the_key_of_a_provider_is_stored(server, db, monkeypatch):
    """POST /api/brain/providers/key — BYOK: the key of a provider."""
    from ops_dashboard import brain
    seen: dict = {}

    def _set_key(provider, **kwargs):
        seen["provider"] = provider
        seen.update(kwargs)
        return [{"name": provider, "available": True}]

    monkeypatch.setattr(brain, "set_provider_key", _set_key)
    st, body, ctype = _req(server(), "/api/brain/providers/key", method="POST",
                            body={"provider": "anthropic", "api_key": "sk-not-a-real-key"})
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["ok"] is True
    assert data["providers"][0]["name"] == "anthropic"
    assert seen["provider"] == "anthropic"
    assert seen["api_key"] == "sk-not-a-real-key"


def test_a_provider_that_is_not_there_is_a_400(server, db, monkeypatch):
    """Before the move a provider that is not there was a 400 with the
    reason of the brain."""
    from ops_dashboard import brain

    def _set_key(provider, **kwargs):
        raise ValueError("unknown provider: " + provider)

    monkeypatch.setattr(brain, "set_provider_key", _set_key)
    st, body, ctype = _req(server(), "/api/brain/providers/key", method="POST",
                            body={"provider": "nobody"})
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body) == {"error": "unknown provider: nobody"}


# ── the same security ─────────────────────────────────────────────────────

def test_the_reads_need_a_session_from_outside(server, db):
    """Before the move these were ordinary GETs: from another machine they
    need a session, and they still do."""
    base = server(peer="192.168.50.7")
    st, _, _ = _req(base, "/api/brain/memory")
    assert st == 401
    st, _, _ = _req(base, "/api/brain/conversations")
    assert st == 401
    st, _, _ = _req(base, "/api/brain/providers")
    assert st == 401
    # From the machine itself there is nothing to ask for.
    st, _, _ = _req(server(), "/api/brain/memory")
    assert st == 200


def test_the_writes_need_a_session_from_outside(server, db):
    """The writes keep the session + CSRF gate every write has."""
    base = server(peer="192.168.50.7")
    st, body, _ = _req(base, "/api/brain/ask", method="POST", body={"question": "what?"})
    assert st == 401
    assert body == b'{"error":"authentication required"}'
    st, _, _ = _req(base, "/api/brain/memory", method="POST",
                    body={"key": "language", "value": "northwind"})
    assert st == 401


def test_the_key_of_a_provider_is_local_only(server, db):
    """The key of a provider is set by the machine itself, never from the
    network: the route is public (it needs no session), and the handler
    itself refuses anybody who is not at the machine."""
    base = server(peer="192.168.50.7")
    st, body, ctype = _req(base, "/api/brain/providers/key", method="POST",
                            body={"provider": "anthropic", "api_key": "sk-not-a-real-key"})
    assert st == 403
    assert ctype == "application/json"
    assert body == b'{"error":"local only"}'

"""The brain routes over the wire (task #137).

One group lives in ``ops_dashboard/routes_brain.py``, on the shared route
registry: the questions (``/api/brain/ask``, ``/api/brain/ask-tools`` and
the letters of ``/api/brain/stream``), the conversations, what the brain
knows about itself (the brief, the providers, the templates, the
preferences), the map of the brain, the search over the conversations and
the one write that is local only (the key of a provider).

Every route of the group is asked here over HTTP — the real handler on an
ephemeral port — with the bodies a request can carry: the good ones, the
empty ones, the broken ones (a body that is not JSON, a body that is not an
object, a number where a name belongs) and the ids that are not there.
Every answer must be a status of its own (200, 400, 404), never a 500 with
the traceback of the server: the brain is asked on every visit of the
dashboard.

The brain of these tests is a fake that stays on this machine: no provider,
no key, no network and no credit are ever spent here. The people in the
fixtures are fictional on purpose (``alex``, ``northwind``): no name of the
team is used here.
"""
from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

# The routes of the module, as they are registered on the shared registry.
BRAIN_ROUTES = (
    ("GET", "/api/brain/ask"), ("POST", "/api/brain/ask"),
    ("GET", "/api/brain/ask-tools"), ("POST", "/api/brain/ask-tools"),
    ("GET", "/api/brain/stream"),
    ("GET", "/api/brain/conversations"), ("GET", "/api/brain/conversation"),
    ("GET", "/api/brain/conversation/export"),
    ("GET", "/api/brain/briefing"), ("GET", "/api/brain/providers"),
    ("GET", "/api/brain/templates"),
    ("GET", "/api/brain/memory"), ("POST", "/api/brain/memory"),
    ("GET", "/api/brain/grafo"), ("GET", "/api/brain/search"),
    ("POST", "/api/brain/providers/key"),
)

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")

ALEX = "alex"
NORTHWIND = "northwind"          # the names that are not there
MISSING = 4242                    # the id that is not there
HUGE = "99999999999999999999"     # the id no row can ever have


def _b(**fields) -> bytes:
    """The body of a request, as it goes on the wire."""
    return json.dumps(fields).encode()


def _req(base: str, path: str, method: str = "GET", *, raw: bytes | None = None):
    """(status, the body, the content type) of a request.

    A 400, a 404 or a 500 is a status and not an exception: the tests are
    about them. ``raw`` is the body of the request as it goes on the wire.
    """
    req = urllib.request.Request(f"{base}{path}", data=raw, method=method)
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


class _FakeProvider:
    """A provider that answers without a network, without a key and without
    a credit."""

    name = "mock"
    model = "mock-model"

    def supports_tools(self) -> bool:
        return True

    def ask_with_tools(self, system, messages, tools, on_tool_call=None):
        if on_tool_call:
            on_tool_call("search", {"q": NORTHWIND}, {"ok": True})
        return "the answer of the tools"

    def stream(self, system, messages):
        return iter(["the ", "answer ", "of the stream"])


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine: its own
    database, its own secrets and its own config. The brain of the test is a
    fake, so no provider of the machine that runs it is ever called."""
    from ops_dashboard import brain
    from ops_dashboard import db as _db
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "brain.db")
    _db.init_db()
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPS_CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")

    def _ask(question, **kwargs):
        return brain.BrainAnswer(answer="the answer of northwind", citations=[],
                                 provider="mock", model="mock-model",
                                 project_key=kwargs.get("project_key"))

    monkeypatch.setattr(brain, "ask", _ask)
    monkeypatch.setattr(brain, "resolve_provider", lambda name=None: _FakeProvider())
    monkeypatch.setattr(brain, "_retrieve", lambda q, k=8, project_key=None: [])
    monkeypatch.setattr(brain, "set_provider_key",
                        lambda provider, **kw: [{"name": provider, "available": True}])
    servers: list[ThreadingHTTPServer] = []

    def start(peer: str | None = None) -> str:
        class Handler(DashboardHandler):
            def setup(self):
                super().setup()
                if peer:
                    self.client_address = (peer, 51000)

            def log_message(self, *args):
                pass

        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        httpd.daemon_threads = True
        servers.append(httpd)
        threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                         daemon=True).start()
        return "http://127.0.0.1:" + str(port)

    yield start
    for httpd in servers:
        httpd.shutdown()


# ── the group is registered, and it keeps the gate of the server ─────────

def test_the_brain_routes_are_registered():
    """The group lives on the shared registry."""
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
    assert not re.search(r'path == "/api/brain/', src)


# ── the sweep: every route of the group, with every body ──────────────────

# Every route of the group with the bodies a request can carry: the good
# ones, the empty ones, the broken ones and the ids that are not there. The
# answer of each of them is a status of its own, never the traceback of the
# server.
SWEEP = (
    ("the question without a body", "GET", "/api/brain/ask", None, 400, "question required"),
    ("the question", "POST", "/api/brain/ask", _b(question=ALEX), 200, None),
    ("the question with a broken body", "POST", "/api/brain/ask", b"{not json", 400, "bad json"),
    ("the question with a body that is not an object", "POST", "/api/brain/ask", b"[1, 2]", 400, "body must be a JSON object"),
    ("the question with an empty body", "POST", "/api/brain/ask", b"", 400, "question required"),
    ("the question without a question", "POST", "/api/brain/ask", _b(), 400, "question required"),
    ("the question with a number as a question", "POST", "/api/brain/ask", _b(question=42), 400, "question required"),
    ("the question with a name as a conversation", "POST", "/api/brain/ask", _b(question=ALEX, conversation_id=NORTHWIND), 400, "bad conversation_id"),
    ("the question with the tools", "POST", "/api/brain/ask-tools", _b(question=ALEX), 200, None),
    ("the question with the tools and a broken body", "POST", "/api/brain/ask-tools", b"{not json", 400, "bad json"),
    ("the question with the tools and no question", "POST", "/api/brain/ask-tools", _b(), 400, "question required"),
    ("the conversations", "GET", "/api/brain/conversations", None, 200, None),
    ("the conversations with a limit that is not a number", "GET", "/api/brain/conversations?limit=northwind", None, 200, None),
    ("one conversation that is not there", "GET", f"/api/brain/conversation?id={MISSING}", None, 404, "not found"),
    ("one conversation whose id is not a number", "GET", "/api/brain/conversation?id=northwind", None, 400, "bad id"),
    ("one conversation whose id is too big", "GET", f"/api/brain/conversation?id={HUGE}", None, 400, "bad id"),
    ("one conversation without an id", "GET", "/api/brain/conversation", None, 400, "bad id"),
    ("the export of a conversation that is not there", "GET", f"/api/brain/conversation/export?id={MISSING}", None, 404, "not found"),
    ("the export of a conversation whose id is not a number", "GET", "/api/brain/conversation/export?id=northwind", None, 400, "bad id"),
    ("the brief of the day", "GET", "/api/brain/briefing", None, 200, None),
    ("the providers", "GET", "/api/brain/providers", None, 200, None),
    ("the templates", "GET", "/api/brain/templates", None, 200, None),
    ("the preferences", "GET", "/api/brain/memory", None, 200, None),
    ("a preference", "POST", "/api/brain/memory", _b(key="language", value=NORTHWIND), 200, None),
    ("a preference without a key", "POST", "/api/brain/memory", _b(value=NORTHWIND), 400, "key and value required"),
    ("a preference with a broken body", "POST", "/api/brain/memory", b"{not json", 400, "bad json"),
    ("a preference with a body that is not an object", "POST", "/api/brain/memory", b"[1, 2]", 400, "body must be a JSON object"),
    ("a preference with a number as a key", "POST", "/api/brain/memory", _b(key=42, value=NORTHWIND), 400, "key and value required"),
    ("the map of the brain", "GET", "/api/brain/grafo", None, 200, None),
    ("the search", "GET", "/api/brain/search?q=northwind", None, 200, None),
    ("the key of a provider", "POST", "/api/brain/providers/key", _b(provider="anthropic", api_key="sk-not-a-real-key"), 200, None),
    ("the key of a provider with a broken body", "POST", "/api/brain/providers/key", b"{not json", 400, "bad json"),
    ("the key of a provider with a body that is not an object", "POST", "/api/brain/providers/key", b"[1, 2]", 400, "body must be a JSON object"),
    ("the key of a provider without a provider", "POST", "/api/brain/providers/key", _b(), 400, "provider required"),
)


@pytest.mark.parametrize("label,method,path,raw,status,error", SWEEP,
                         ids=[s[0] for s in SWEEP])
def test_no_route_of_the_group_answers_with_a_server_error(server, label, method, path,
                                                            raw, status, error):
    """Every route of the group answers with a status and never with the
    traceback of the server: a 500 in the brain is a broken page of the
    dashboard, and the dashboard asks these answers on every visit."""
    st, body, ctype = _req(server(), path, method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st == status, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert not any(m in text for m in _ERROR_MARKERS), f"{method} {path} ({label}) leaked a traceback"
    assert ctype is not None, f"{method} {path} ({label}) answered without a content type"
    assert "json" in ctype, f"{method} {path} ({label}) answered {ctype}"
    data = json.loads(text)
    assert data is not None, f"{method} {path} ({label}) answered {text[:300]}"
    if error is not None:
        assert data.get("error") == error, f"{method} {path} ({label}) answered {text[:300]}"


# ── the answers the group gives, on the good bodies ──────────────────────

def test_the_question_is_answered_and_the_turn_is_kept(server):
    """POST /api/brain/ask — the answer, the citations and the conversation
    the turn was saved in (with its export as a Markdown file)."""
    st, body, ctype = _req(server(), "/api/brain/ask", "POST", raw=_b(question=ALEX))
    assert st == 200 and "json" in ctype
    data = json.loads(body)
    assert data["answer"] == "the answer of northwind"
    assert data["provider"] == "mock"
    conv_id = data["conversation_id"]
    assert conv_id
    st, body, _ = _req(server(), f"/api/brain/conversation?id={conv_id}")
    assert st == 200
    assert [m["role"] for m in json.loads(body)["messages"]] == ["user", "assistant"]
    st, body, ctype = _req(server(), f"/api/brain/conversation/export?id={conv_id}")
    assert st == 200 and "markdown" in ctype
    assert ALEX in body.decode("utf-8")


def test_the_question_with_the_tools_answers_with_the_log_of_the_calls(server):
    """POST /api/brain/ask-tools — the answer and the tools it used."""
    st, body, _ = _req(server(), "/api/brain/ask-tools", "POST", raw=_b(question=ALEX))
    assert st == 200
    data = json.loads(body)
    assert data["answer"] == "the answer of the tools"
    assert data["tool_log"] == [{"name": "search", "args": {"q": NORTHWIND}, "ok": True}]


def test_the_stream_answers_with_the_events(server):
    """GET /api/brain/stream — the SSE of the answer: meta, deltas, done."""
    st, body, ctype = _req(server(), "/api/brain/stream?question=" + ALEX)
    assert st == 200 and ctype == "text/event-stream"
    events = [json.loads(line[len("data: "):]) for line in body.decode("utf-8").splitlines()
              if line.startswith("data: ")]
    assert events[0]["type"] == "meta"
    assert [e for e in events if e["type"] == "delta"] == [
        {"type": "delta", "content": "the "},
        {"type": "delta", "content": "answer "},
        {"type": "delta", "content": "of the stream"},
    ]
    assert events[-1] == {"type": "done"}


def test_a_stream_without_a_question_is_a_400(server):
    """Before the move this was a 400 with the plain body "missing
    question" (not the JSON one of the other routes)."""
    st, body, ctype = _req(server(), "/api/brain/stream")
    assert st == 400
    assert body == b"missing question"
    assert "json" not in ctype


def test_the_preferences_are_kept(server):
    """POST /api/brain/memory — one more thing to remember."""
    st, body, _ = _req(server(), "/api/brain/memory", "POST",
                        raw=_b(key="language", value=NORTHWIND))
    assert st == 200
    st, body, _ = _req(server(), "/api/brain/memory")
    assert json.loads(body)[0]["value"] == NORTHWIND


# ── the failures nobody expected are not a 500 ────────────────────────────

def test_a_provider_that_fails_is_not_a_500(server, monkeypatch):
    """A provider that breaks while the tools are called is the friendly
    answer of the provider (a 502 with its stable code), never the 500 of
    the server."""
    from ops_dashboard import brain

    class _Broken(_FakeProvider):
        def ask_with_tools(self, system, messages, tools, on_tool_call=None):
            raise RuntimeError("the provider of northwind is down")

    monkeypatch.setattr(brain, "resolve_provider", lambda name=None: _Broken())
    st, body, ctype = _req(server(), "/api/brain/ask-tools", "POST", raw=_b(question=ALEX))
    assert st == 502, body
    assert "json" in ctype
    data = json.loads(body)
    assert data["code"] == "provider_down"
    assert data["provider"] == "mock"


def test_a_database_that_cannot_be_read_is_not_a_500(server, monkeypatch):
    """A database that cannot be read is a clean 503 "unavailable": the
    reason stays in the log of the server, and the client never sees a
    traceback."""
    from ops_dashboard import db as _db

    def _boom():
        raise RuntimeError("the database of northwind is not there")

    monkeypatch.setattr(_db, "memory_list", _boom)
    st, body, ctype = _req(server(), "/api/brain/memory")
    assert st == 503
    assert "json" in ctype
    assert json.loads(body) == {"error": "unavailable"}
    assert "northwind" not in body.decode("utf-8", "replace")


def test_a_provider_that_is_not_there_is_a_400(server, monkeypatch):
    """A provider that the brain does not know is a 400 with the reason of
    the brain."""
    from ops_dashboard import brain

    def _set_key(provider, **kwargs):
        raise ValueError("unknown provider: " + provider)

    monkeypatch.setattr(brain, "set_provider_key", _set_key)
    st, body, ctype = _req(server(), "/api/brain/providers/key", "POST",
                            raw=_b(provider="nobody"))
    assert st == 400
    assert "json" in ctype
    assert json.loads(body) == {"error": "unknown provider: nobody"}


# ── the same security ─────────────────────────────────────────────────────

def test_the_reads_and_the_writes_need_a_session_from_outside(server):
    """From another machine the reads and the writes need a session, and
    they still do."""
    base = server(peer="192.168.50.7")
    for path in ("/api/brain/memory", "/api/brain/conversations", "/api/brain/providers"):
        st, _, _ = _req(base, path)
        assert st == 401, (path, st)
    st, body, _ = _req(base, "/api/brain/ask", "POST", raw=_b(question=ALEX))
    assert st == 401
    assert body == b'{"error":"authentication required"}'


def test_the_key_of_a_provider_is_local_only(server):
    """The key of a provider is set by the machine itself, never from the
    network: the route is public (it needs no session), and the handler
    itself refuses anybody who is not at the machine."""
    base = server(peer="192.168.50.7")
    st, body, ctype = _req(base, "/api/brain/providers/key", "POST",
                            raw=_b(provider="anthropic", api_key="sk-not-a-real-key"))
    assert st == 403
    assert "json" in ctype
    assert json.loads(body) == {"error": "local only"}

"""The vault search, out of the monolith (task #29).

``/api/search/semantic`` moved from server.py's if/elif onto the shared route
registry (``ops_dashboard/routes_vault.py``). This file pins what the move
must not change:

* the same route, with the same method;
* the same answers: the same status codes and the same bodies (the answer is
  still the indented JSON, and the error of a broken engine is still the
  compact one it always was);
* the same security: a GET from outside the machine needs a session, exactly
  as before the move.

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

SEARCH_ROUTES = (
    ("GET", "/api/search/semantic"),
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
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "vault.db")
    _db.init_db()
    return _db


@pytest.fixture()
def engine(monkeypatch):
    """No embedding model is downloaded in a test: the engine says it is not
    there, and the search answers an empty list (as it does in a build
    without the engine)."""
    from ops_dashboard import embeddings

    def _no_engine(text, *, kind="db"):
        raise embeddings.EmbeddingsUnavailable("no engine in this build")

    monkeypatch.setattr(embeddings, "embed", _no_engine)
    return embeddings


@pytest.fixture()
def server(db, engine, tmp_path, monkeypatch):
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


def _req(base: str, path: str, method: str = "GET"):
    req = urllib.request.Request(f"{base}{path}", method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _q(path: str, **params) -> str:
    """The path with its query string, encoded."""
    query = urllib.parse.urlencode(params)
    return f"{path}?{query}"


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_search_route_is_registered():
    """The group left server.py: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in SEARCH_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_search_group_back():
    """The point of the move: server.py does not answer the search any more."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    assert 'path == "/api/search/semantic"' not in src


# ── the same answers as before ────────────────────────────────────────────

def test_the_search_answers_the_notes_the_engine_found(server, db, monkeypatch):
    from ops_dashboard import embeddings

    rows = [
        {"id": 1, "source": "northwind", "path": "northwind/plan.md",
         "title": "The plan of northwind", "score": 0.91, "excerpt": ""},
        {"id": 2, "source": "alex", "path": "alex/notes.md",
         "title": "Notes of alex", "score": 0.42, "excerpt": ""},
    ]
    seen: dict = {}

    def _search(query, limit=15):
        seen["query"] = query
        seen["limit"] = limit
        return rows

    monkeypatch.setattr(embeddings, "search", _search)
    st, body, ctype = _req(server(), _q("/api/search/semantic", q="the plan of northwind"))
    assert st == 200
    assert ctype == "application/json"
    assert json.loads(body) == rows
    # The question reached the engine as it was asked...
    assert seen["query"] == "the plan of northwind"
    # ...and the default of 15 notes is still the default.
    assert seen["limit"] == 15


def test_the_number_of_notes_is_the_one_that_is_asked_for(server, db, monkeypatch):
    from ops_dashboard import embeddings

    seen: dict = {}

    def _search(query, limit=15):
        seen["limit"] = limit
        return []

    monkeypatch.setattr(embeddings, "search", _search)
    st, _, _ = _req(server(), _q("/api/search/semantic", q="alex", n=3))
    assert st == 200
    assert seen["limit"] == 3


def test_the_answer_is_the_json_of_before(server, db, monkeypatch):
    """The bytes do not change: the indented JSON (indent 2, ensure_ascii
    False) the reader has always got."""
    from ops_dashboard import embeddings

    rows = [{"id": 1, "source": "northwind", "path": "northwind/plan.md",
             "title": "Plan", "score": 0.5, "excerpt": ""}]
    monkeypatch.setattr(embeddings, "search", lambda query, limit=15: rows)
    st, body, ctype = _req(server(), _q("/api/search/semantic", q="plan"))
    assert st == 200 and ctype == "application/json"
    assert body == json.dumps(rows, ensure_ascii=False, default=str, indent=2).encode()
    # Not the compact serialization of the error bodies.
    assert body != json.dumps(rows, default=str).encode()


def test_the_answer_keeps_the_letters_as_they_are(server, db, monkeypatch):
    """The accents are not escaped: the same bytes as before the move."""
    from ops_dashboard import embeddings

    rows = [{"id": 1, "title": "El plan de Málaga", "path": "northwind/plan.md"}]
    monkeypatch.setattr(embeddings, "search", lambda query, limit=15: rows)
    st, body, _ = _req(server(), _q("/api/search/semantic", q="plan"))
    assert st == 200
    assert "Málaga".encode() in body
    assert b"\\u00e1" not in body


def test_a_question_that_is_not_there_is_a_400(server, db):
    """Before the move a missing question was a 400 with this body."""
    st, body, ctype = _req(server(), "/api/search/semantic")
    assert st == 400
    assert ctype == "application/json"
    assert body == b'{"error":"missing q"}'


def test_an_empty_question_is_a_400_too(server, db):
    """An empty question is no question: the same 400."""
    st, body, _ = _req(server(), _q("/api/search/semantic", q=""))
    assert st == 400
    assert body == b'{"error":"missing q"}'


def test_a_number_that_is_not_a_number_is_a_500(server, db):
    """Before the move the number was read without a guard, so the answer was
    the generic 500 of the server — and it still is."""
    st, body, ctype = _req(server(), _q("/api/search/semantic", q="alex", n="many"))
    assert st == 500
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["error"] == "internal server error"
    # The generic body of the server: no traceback, no path, no query.
    assert "many" not in body.decode("utf-8")


def test_an_engine_that_fails_answers_a_500(server, db, monkeypatch):
    """A broken engine is a 500 with the error in it — the same body the old
    chain sent (compact, not the indented one of the answers)."""
    from ops_dashboard import embeddings

    def _boom(query, limit=15):
        raise RuntimeError("the engine of northwind did not answer")

    monkeypatch.setattr(embeddings, "search", _boom)
    st, body, ctype = _req(server(), _q("/api/search/semantic", q="alex"))
    assert st == 500
    assert ctype == "application/json"
    assert json.loads(body) == {"error": "the engine of northwind did not answer"}
    assert body == json.dumps({"error": "the engine of northwind did not answer"}).encode()


def test_the_search_degrades_to_an_empty_list_without_an_engine(server, db):
    """A build without the engine answers an empty list, not an error: the
    search falls back to the keyword search of /api/find."""
    st, body, ctype = _req(server(), _q("/api/search/semantic", q="alex"))
    assert st == 200
    assert ctype == "application/json"
    assert json.loads(body) == []


def test_the_search_does_not_answer_a_write(server, db):
    """Before the move only a GET was answered here: a POST was a 404, and
    it still is."""
    st, _, _ = _req(server(), _q("/api/search/semantic", q="alex"), method="POST")
    assert st == 404


# ── the same security: a GET needs a session from outside ─────────────────

def test_the_search_route_is_not_public(server, db):
    """Before the move this was an ordinary GET: from another machine it
    needs a session, and it still does."""
    base = server(peer="192.168.50.7")
    st, _, _ = _req(base, _q("/api/search/semantic", q="alex"))
    assert st == 401
    # From the machine itself there is nothing to ask for.
    st, _, _ = _req(server(), _q("/api/search/semantic", q="alex"))
    assert st == 200

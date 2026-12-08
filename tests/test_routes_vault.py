"""The vault: the semantic search over the notes (task #29, task #126).

``/api/search/semantic`` moved from server.py's if/elif onto the shared route
registry (``ops_dashboard/routes_vault.py``). This file pins what the move must
not change (the route, the answers and the security) and locks in the zero-500
stability of the group: every route of it, with every method and with the
bodies a request can carry, answers with a status and never with the
traceback of the server. Every answer of the group is JSON as well, the
errors and the unknown paths included.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``).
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

SEARCH_ROUTES = (("GET", "/api/search/semantic"),)

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error",
                   "TemplateNotFound", "jinja2.exceptions")


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _req(base: str, path: str, method: str = "GET", body: dict | None = None, *,
         raw: bytes | None = None, headers: dict | None = None):
    """(status, the body, the content type) of a request.

    A 400 or a 500 is a status and not an exception: the tests are about them.
    ``raw`` is the body of the request as it goes on the wire, for the bodies
    that are not JSON at all.
    """
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(f"{base}{path}", data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _q(path: str, **params) -> str:
    """The path with its query string, encoded."""
    return f"{path}?{urllib.parse.urlencode(params)}"


def _looks_like_a_server_error(text: str) -> bool:
    """True when the body of the answer carries the traceback of the server."""
    return any(marker in text for marker in _ERROR_MARKERS)


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from ops_dashboard import db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "vault.db")
    _db.init_db()
    return _db


@pytest.fixture()
def engine(monkeypatch):
    """No embedding model is downloaded in a test: the engine says it is not
    there, and the search answers an empty list."""
    from ops_dashboard import embeddings

    def _no_engine(text, *, kind="db"):
        raise embeddings.EmbeddingsUnavailable("no engine in this build")

    monkeypatch.setattr(embeddings, "embed", _no_engine)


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


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_search_route_is_registered():
    """The group left server.py: it is on the shared registry now, and the
    monolith does not grow it back."""
    from pathlib import Path

    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in SEARCH_ROUTES:
        assert (method, path) in registered, (method, path)
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    assert 'path == "/api/search/semantic"' not in src


# ── the same answers as before ────────────────────────────────────────────

def test_the_search_answers_the_notes_the_engine_found(server, db, monkeypatch):
    """The notes the engine found are the answer, with the number of notes
    that was asked for (15 by default)."""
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
    # A number in the query is the number of notes that are asked for.
    st, _, _ = _req(server(), _q("/api/search/semantic", q="alex", n=3))
    assert st == 200
    assert seen["limit"] == 3


def test_the_answer_is_the_json_of_before(server, db, monkeypatch):
    """The bytes do not change: the indented JSON (indent 2, ensure_ascii
    False) the reader has always got, the accents included."""
    from ops_dashboard import embeddings

    rows = [{"id": 1, "source": "northwind", "path": "northwind/plan.md",
             "title": "El plan de Malaga", "score": 0.5, "excerpt": ""}]
    monkeypatch.setattr(embeddings, "search", lambda query, limit=15: rows)
    st, body, ctype = _req(server(), _q("/api/search/semantic", q="plan"))
    assert st == 200 and ctype == "application/json"
    assert body == json.dumps(rows, ensure_ascii=False, default=str, indent=2).encode()
    # Not the compact serialization of the error bodies.
    assert body != json.dumps(rows, default=str).encode()


@pytest.mark.parametrize("query", [None, ""])
def test_a_question_that_is_not_there_is_a_400(server, db, query):
    """A missing question and an empty one are the same 400."""
    path = "/api/search/semantic" if query is None else _q("/api/search/semantic", q=query)
    st, body, ctype = _req(server(), path)
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body) == dict(error="missing q")


@pytest.mark.parametrize("number", ["many", "-3", "1.5"])
def test_a_number_that_is_not_a_number_is_a_400(server, db, number):
    """A bad number of notes is a bad request, not the generic 500 of the
    server: the old chain read the number without a guard."""
    st, body, ctype = _req(server(), _q("/api/search/semantic", q="alex", n=number))
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body) == dict(error="bad n")
    # The number of the request does not come back in the answer.
    assert number not in body.decode("utf-8")


def test_an_engine_that_fails_does_not_answer_with_a_server_error(server, db, monkeypatch):
    """A build without the engine, and an engine that breaks: both are the
    empty list of notes, not a 500.

    The search degrades to the keyword search of /api/find, and the vault
    asks for it on every keystroke: a 500 there is a broken page. The text of
    the exception (a path, a query, a secret of the machine) must never
    reach the client either.
    """
    from ops_dashboard import embeddings

    st, body, ctype = _req(server(), _q("/api/search/semantic", q="alex"))
    assert st == 200
    assert ctype == "application/json"
    assert json.loads(body) == []

    def _boom(query, limit=15):
        raise RuntimeError("the engine of northwind did not answer")

    monkeypatch.setattr(embeddings, "search", _boom)
    st, body, ctype = _req(server(), _q("/api/search/semantic", q="alex"))
    assert st == 200, (st, body[:200])
    assert ctype == "application/json"
    assert json.loads(body) == []
    text = body.decode("utf-8", "replace")
    assert not _looks_like_a_server_error(text)
    assert "northwind" not in text


# ── the same security: a GET needs a session from outside ─────────────────

def test_the_search_route_is_not_public(server, db):
    """Before the move this was an ordinary GET: from another machine it
    needs a session, and it still does.

    The writes are behind the same gate (a session, or the machine itself,
    and the CSRF token).
    """
    base = server(peer="192.168.50.7")
    st, _, _ = _req(base, _q("/api/search/semantic", q="alex"))
    assert st == 401
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        st, _, ctype = _req(base, "/api/search/semantic", method=method, body={})
        assert st == 401, (method, st)
        assert ctype == "application/json", (method, ctype)
    # From the machine itself there is nothing to ask for.
    st, _, _ = _req(server(), _q("/api/search/semantic", q="alex"))
    assert st == 200


def test_a_page_of_another_origin_cannot_read_the_search(server, db):
    """A GET of the API from a page of another origin is refused (403): the
    answer of the search is the notes of the person."""
    st, body, ctype = _req(server(), _q("/api/search/semantic", q="alex"),
                           headers={"Origin": "https://example.invalid"})
    assert st == 403
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "forbidden_origin"


# ── the paths of the group that are not a route of it ─────────────────────

@pytest.mark.parametrize("method,path", [
    ("POST", "/api/search/semantic"),
    ("PUT", "/api/search/semantic"),
    ("PATCH", "/api/search/semantic"),
    ("DELETE", "/api/search/semantic"),
    ("POST", "/api/search/semantic/northwind"),
    ("GET", "/api/search/semantic/1"),
    ("GET", "/api/search/semantic/northwind"),
    ("GET", "/api/search/semantic/../../etc/passwd"),
    ("POST", "/api/search/semantic/../../etc/passwd"),
    ("GET", "/api/search/semantic/%2e%2e/%2e%2e/etc/passwd"),
    ("GET", "/api/search/unknown"),
    ("GET", "/api/search/"),
])
def test_a_path_of_the_group_that_is_not_a_route_is_a_clean_404(server, db, method, path):
    """A path of the group that is not a route of it is a 404 in JSON.

    The group only reads (a write on it is the same 404), there is no second
    route under the search, and a path that tries to walk out of it (a "..",
    a file name) is refused the same way.
    """
    st, body, ctype = _req(server(), path, method=method, raw=b"{not json")
    assert st == 404, (method, path, st, body[:200])
    assert ctype == "application/json", (method, path, ctype)
    assert json.loads(body) == dict(error="not found")
    assert not _looks_like_a_server_error(body.decode("utf-8", "replace"))


# ── the sweep: no route of the group answers with a server error ──────────

# Every route of the group, with every method and with the bodies a request
# can carry: the good ones, the empty ones, the broken ones and the ones of
# a path that is not a route of the group. The answer of each of them is a
# status and never a traceback.
_BODY = json.dumps(dict(q="plan")).encode()

SWEEP = (
    ("the search", "GET", "/api/search/semantic?q=plan", None),
    ("the search without a question", "GET", "/api/search/semantic", None),
    ("the search with an empty question", "GET", "/api/search/semantic?q=", None),
    ("the search with a bad number", "GET", "/api/search/semantic?q=alex&n=many", None),
    ("the search with a broken percent", "GET", "/api/search/semantic?q=%ZZ", None),
    ("the search with a path traversal", "GET", "/api/search/semantic/../../etc/passwd", None),
    ("the search with a body", "POST", "/api/search/semantic?q=plan", _BODY),
    ("the search empty", "POST", "/api/search/semantic", b"{}"),
    ("the search broken", "POST", "/api/search/semantic", b"{not json"),
    ("the search no body", "POST", "/api/search/semantic", b""),
    ("the search put", "PUT", "/api/search/semantic", b"{}"),
    ("the search patch", "PATCH", "/api/search/semantic", _BODY),
    ("the search delete", "DELETE", "/api/search/semantic", None),
    ("a path under the group", "GET", "/api/search/semantic/1/unknown", None),
    ("a path under the group", "POST", "/api/search/semantic/1/unknown", b"{}"),
    ("a path under the group", "DELETE", "/api/search/semantic/1/unknown", None),
)


@pytest.mark.parametrize("label,method,path,raw", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_route_of_the_group_answers_with_a_server_error(server, db, label, method, path, raw):
    """Every route of the group answers with a status and never with the
    traceback of the server: a 500 in the group is invisible, the vault asks
    for the search on every keystroke."""
    st, body, ctype = _req(server(), path, method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st < 500, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert not _looks_like_a_server_error(text), f"{method} {path} ({label}) leaked a traceback"
    assert ctype == "application/json", f"{method} {path} ({label}) answered {ctype}"
    assert json.loads(text) is not None, f"{method} {path} ({label}) answered {text[:300]}"

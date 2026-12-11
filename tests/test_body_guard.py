"""The guard of the request layer: a body that is not an object never
reaches a route (task #159).

Why: eight of the nineteen 500s the server logged on 8 December 2026 were
the same family — a body that was a list, a string or a number where the
route expected an object (``'list' object has no attribute 'get'``). Each
one was fixed by hand, in its route, and the family stayed open.

So the rule lives in the request layer (``ops_dashboard/server.py``), and
this file is the guard of the guard: it sends a body that is not an object
to *every* route that takes one and asserts that none of them answers a
500. The day a new route opens the family, this file fails.

The routes are enumerated, not written by hand: the ones of the shared
registry (``ops_dashboard/routing.py``) and the ones of the legacy chain
of ``ops_dashboard/server.py`` (the paths its source mentions). A route
that is added to either of them is swept the day it lands.

    pytest tests/test_body_guard.py -v
"""
from __future__ import annotations

import json
import re
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from fake_home import fake_home

# The methods that carry a body. Every one of them goes through the guard
# of the request layer before any route runs.
WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")

# The bodies that are JSON but not an object: the family of the 500s of
# December 2026. A list, a string, a number and null.
NOT_AN_OBJECT = (b"[1, 2]", b'"northwind"', b"5", b"null")

# What the guard says. The message is the one of the refusal of the
# request layer: it says what is wrong, and it says it before any route
# runs.
THE_REFUSAL = "body must be a JSON object"

# The three routes that broke in December, and the paths of the request
# layer that answer them.
DECEMBER = (
    ("POST", "/api/mcp/servers"),
    ("PUT", "/api/mcp/servers/northwind"),
    ("POST", "/api/pair/start"),
)


# ── the server of the tests ────────────────────────────────────────────────

def _req(base: str, path: str, method: str, raw: bytes):
    """(status, the body) of a request. A 400 and a 500 are statuses here."""
    req = urllib.request.Request(f"{base}{path}", data=raw, method=method)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine."""
    from ops_dashboard import db as _db
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "guard.db")
    _db.init_db()
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path))
    fake_home(monkeypatch, tmp_path / "home")
    (tmp_path / "home").mkdir()
    servers: list[ThreadingHTTPServer] = []

    def start() -> str:
        class Handler(DashboardHandler):
            def log_message(self, *args):
                pass

        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        httpd.daemon_threads = True
        servers.append(httpd)
        threading.Thread(target=httpd.serve_forever,
                         kwargs=dict(poll_interval=0.02), daemon=True).start()
        return f"http://127.0.0.1:{port}"

    yield start
    for httpd in servers:
        httpd.shutdown()


# ── the routes that take a body ────────────────────────────────────────────

def _concrete(pattern: str) -> str:
    """The path of a pattern of the registry, with a name in it.

    The guard answers before the route runs, so the name does not have to
    be a real one: what matters is that the request reaches the guard.
    """
    return re.sub(r"<[a-zA-Z_][a-zA-Z0-9_]*(\.\.\.)?>", "northwind", pattern)


def _registered_routes() -> list[tuple[str, str]]:
    """The routes of the shared registry that carry a body."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    return [(method, _concrete(pattern))
            for method, pattern in router.registered()
            if method in WRITE_METHODS]


def _legacy_routes() -> list[tuple[str, str]]:
    """The routes of the legacy chain of the server that carry a body.

    They are not on the registry (they are the if/elif chain of
    ``server.py``), so the paths are read from the source of the method
    that answers them. A path that the chain mentions is a path the chain
    answers, and a new one is swept the day it lands.
    """
    src = (Path(__file__).resolve().parent.parent
           / "ops_dashboard" / "server.py").read_text(encoding="utf-8")
    parts = re.split(r"\n    def (do_[A-Z]+)\(", src)
    sections = {parts[i]: parts[i + 1] for i in range(1, len(parts), 2)}
    out: list[tuple[str, str]] = []
    for name, section in sections.items():
        method = name.removeprefix("do_")
        if method not in WRITE_METHODS:
            continue
        paths: set[str] = set()
        for rx in (r'path\s*==\s*"(/[^"]*)"',
                   r'path\.startswith\(\s*"(/[^"]*)"',
                   r'path\.startswith\(\(\s*"(/[^"]*)"'):
            paths.update(m.group(1) for m in re.finditer(rx, section))
        out.extend((method, path) for path in sorted(paths))
    return out


def _every_route_that_takes_a_body() -> list[tuple[str, str]]:
    """Every route that carries a body, of the registry and of the chain."""
    routes = _registered_routes() + _legacy_routes()
    seen: set[tuple[str, str]] = set()
    out: list[tuple[str, str]] = []
    for method, path in routes:
        if (method, path) not in seen:
            seen.add((method, path))
            out.append((method, path))
    return out


# ── the guard ──────────────────────────────────────────────────────────────

def test_the_guard_is_in_the_request_layer():
    """The rule is in the request layer, and it is said once.

    The server reads the body of a request in one place, and that place
    refuses a body that is not an object before any route runs. A route
    that checks the shape of the body itself is a route that opens the
    family again.
    """
    from ops_dashboard import server

    src = (Path(__file__).resolve().parent.parent
           / "ops_dashboard" / "server.py").read_text(encoding="utf-8")
    # The guard is called by every method that carries a body, before the
    # route registry is asked.
    for method in WRITE_METHODS:
        section = src.split(f"    def do_{method}(", 1)[1].split("\n    def ", 1)[0]
        guard = section.find("_check_body()")
        routes = section.find("_router.dispatch")
        assert guard != -1, method
        assert routes == -1 or guard < routes, method
    # The refusal of the guard has its own name, and it is a bad request.
    assert issubclass(server.BodyNotAnObject, server.BodyError)
    assert server.BodyNotAnObject("x").code == "bad_body"


def test_a_body_that_is_not_an_object_is_refused_by_the_guard(server):
    """The three routes that broke in December answer 400 through the guard.

    They do not check the shape of the body themselves: the guard of the
    request layer answers first, and the route never runs.
    """
    base = server()
    for method, path in DECEMBER:
        for raw in NOT_AN_OBJECT:
            st, body = _req(base, path, method, raw)
            assert st == 400, (method, path, raw, st, body[:200])
            assert json.loads(body)["error"] == THE_REFUSAL, (method, path, raw, body[:200])


@pytest.mark.parametrize("raw", NOT_AN_OBJECT, ids=("list", "string", "number", "null"))
def test_no_route_answers_a_500_to_a_body_that_is_not_an_object(server, raw):
    """Every route that takes a body answers 400, and never a 500.

    This is the guard of the guard: it walks every route of the registry
    and every path of the legacy chain, and it fails the day a route
    opens the family of the 500s of December 2026.
    """
    base = server()
    for method, path in _every_route_that_takes_a_body():
        st, body = _req(base, path, method, raw)
        assert st != 500, (method, path, raw, st, body[:200])
        assert st == 400, (method, path, raw, st, body[:200])
        assert json.loads(body)["error"] == THE_REFUSAL, (method, path, raw, body[:200])


def test_a_body_that_is_an_object_is_not_refused_by_the_guard(server):
    """The guard refuses what is not an object, and nothing else.

    A body that is an object goes to the route as it always did: the
    routes that answer 200 keep answering 200.
    """
    base = server()
    save = json.dumps({"name": "northwind", "transport": "stdio",
                       "command": ["alex"]}).encode()
    st, body = _req(base, "/api/mcp/servers", "POST", save)
    assert st == 200, (st, body[:200])
    assert json.loads(body)["id"] > 0, body[:200]
    # A body that is not JSON at all is the business of the route: the
    # guard does not change what a route says about it.
    st, body = _req(base, "/api/mcp/servers", "POST", b"{not json")
    assert st == 400, (st, body[:200])
    assert "name required" in json.loads(body)["error"], body[:200]


def test_a_body_that_never_arrives_is_refused_and_not_waited_for(server, monkeypatch):
    """A caller that promises a body and sends nothing is refused.

    The guard reads the body of the request (it has to know what it is
    before a route runs), so the read has a deadline: the thread of the
    server is not kept busy for ever by a caller that says nothing.
    """
    from ops_dashboard import server as server_module

    monkeypatch.setattr(server_module, "BODY_READ_TIMEOUT", 0.5)
    base = server()
    host, port = base.removeprefix("http://").split(":")
    with socket.create_connection((host, int(port)), timeout=10) as sock:
        sock.sendall(b"POST /api/mcp/servers HTTP/1.0\r\n"
                     b"Content-Type: application/json\r\n"
                     b"Content-Length: 32\r\n\r\n")
        sock.settimeout(10)
        answer = b""
        while b"\r\n\r\n" not in answer:
            chunk = sock.recv(4096)
            if not chunk:
                break
            answer += chunk
    assert answer.startswith(b"HTTP/1.0 400"), answer[:200]

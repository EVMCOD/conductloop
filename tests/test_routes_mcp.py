"""The MCP routes over the wire (task #130).

Two groups of paths live in ``ops_dashboard/routes_mcp.py``: ``/api/mcp/servers*``
(the API the old dashboard still drives — not local-only, it keeps the gate of
the server) and ``/api/connectors/mcp/*`` (the MCP servers section of the
Conectores page — local only, like the rest of the connectors API).

Every route of the group is asked here over HTTP — the real handler on an
ephemeral port — with the bodies a request can carry: the good ones, the empty
ones, the broken ones and the names that are not there. Every answer must be a
status of its own (200, 400, 404), never a 500 with the traceback of the
server. The people in the fixtures are fictional on purpose (``alex``,
``northwind``).
"""

from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from fake_home import fake_home

# The routes of the module, as they are registered on the shared registry.
MCP_ROUTES = (
    ("GET", "/api/mcp/servers"), ("GET", "/api/mcp/servers/<rest...>"),
    ("POST", "/api/mcp/servers"), ("POST", "/api/mcp/servers/<rest...>"),
    ("PUT", "/api/mcp/servers/<rest...>"), ("DELETE", "/api/mcp/servers/<rest...>"),
    ("GET", "/api/connectors/mcp"), ("POST", "/api/connectors/mcp/servers"),
    ("POST", "/api/connectors/mcp/servers/<name>/refresh"),
    ("POST", "/api/connectors/mcp/servers/<name>/permission"),
    ("POST", "/api/connectors/mcp/servers/<name>/tools/<tool>/mode"),
    ("POST", "/api/connectors/mcp/servers/<name>/tools/<tool>/call"),
    ("POST", "/api/connectors/mcp/servers/<name>/remove"),
)

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error", "jinja2.exceptions")

# The two groups of paths, the servers of the fixtures and the body of a
# server: fictional people, one server each.
OLD = "/api/mcp/servers"
SECTION = "/api/connectors/mcp"
ALEX = "alex-server"
NORTHWIND = "northwind-server"
SAVE = {"name": ALEX, "transport": "stdio", "command": ["alex"]}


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


def _body(payload: dict) -> bytes:
    """The body of a request, as it goes on the wire."""
    return json.dumps(payload).encode()


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine: its own
    database, its own home and its own secrets. ``peer`` fakes where the
    request came from (another machine on the LAN)."""
    from ops_dashboard import db as _db
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "mcp.db")
    _db.init_db()
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path))
    fake_home(monkeypatch, tmp_path / "home")
    (tmp_path / "home").mkdir()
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
        return f"http://127.0.0.1:{port}"

    yield start
    for httpd in servers:
        httpd.shutdown()


@pytest.fixture()
def secrets():
    """The secrets live in memory (a test never writes to the keychain of the
    machine that runs it) and the servers of the test do not stay in the
    global registry of the connectors."""
    from ops_dashboard import connector_registry as registry
    from ops_dashboard import connector_tokens as tokens

    prev = tokens.use_backend(tokens.MemoryBackend())
    yield tokens.backend()
    tokens.use_backend(prev)
    for spec in list(registry.all_specs()):
        if spec.id.startswith("mcp-"):
            registry.unregister(spec.id)


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_mcp_routes_are_registered():
    """The group left the if/elif chain: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = set(router.registered())
    for method, path in MCP_ROUTES:
        assert (method, path) in registered, (method, path)
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    for gone in ('path == "/api/mcp/servers"', 'path.startswith("/api/mcp/servers")',
                 'path == "/api/connectors/mcp"', 'path.startswith("/api/connectors/mcp")'):
        assert gone not in src, gone


# ── the old MCP servers API (/api/mcp/servers) ────────────────────────────

def test_a_server_is_created_and_listed(server):
    """POST /api/mcp/servers, GET /api/mcp/servers and GET .../<name>."""
    st, body, _ = _req(server(), OLD, method="POST", raw=_body(SAVE))
    assert st == 200 and json.loads(body)["id"] > 0
    # The empty body and a body that is not JSON are the 400 of the route:
    # no name and no transport.
    for raw in (b"{}", b"{not json"):
        st, body, _ = _req(server(), OLD, method="POST", raw=raw)
        assert st == 400 and "name required" in json.loads(body)["error"], (raw, st)
    # A body that is JSON but not an object is refused by the guard of the
    # request layer, before the route runs: one rule for every route.
    for raw in (b"[1, 2]", b'"alex"', b"null"):
        st, body, _ = _req(server(), OLD, method="POST", raw=raw)
        assert st == 400 and "JSON object" in json.loads(body)["error"], (raw, st)
    # A name or a transport that is not text is not a name.
    for payload in ({"name": 42}, {"name": ALEX, "transport": 42},
                    {"name": ALEX, "transport": "carrier-pigeon"}):
        st, _, _ = _req(server(), OLD, method="POST", raw=_body(payload))
        assert st == 400, (payload, st)
    # The list is the compact one of the old chain.
    st, body, ctype = _req(server(), OLD)
    assert st == 200 and ctype == "application/json"
    assert [r["name"] for r in json.loads(body)["rows"]] == [ALEX]
    # The single server is the indented one.
    st, body, _ = _req(server(), f"{OLD}/{ALEX}")
    assert st == 200 and json.loads(body)["transport"] == "stdio"
    assert body.decode("utf-8").startswith("{\n  ")


def test_the_discovery_of_a_server(server, monkeypatch):
    """POST /api/mcp/servers/<name>/discover — the tools of the server, or why not."""
    from ops_dashboard import mcp as mcp_mod

    _req(server(), OLD, method="POST", raw=_body({**SAVE, "name": NORTHWIND}))
    # A server that does not exist is a 404.
    st, body, _ = _req(server(), f"{OLD}/{ALEX}/discover", method="POST", raw=b"{}")
    assert st == 404 and json.loads(body) == {"error": "not found"}
    # A discovery that fails says so, and it is not a 500.
    monkeypatch.setattr(mcp_mod, "discover_tools", lambda *a, **k: (None, "boom"))
    st, body, _ = _req(server(), f"{OLD}/{NORTHWIND}/discover", method="POST", raw=b"{}")
    assert st == 200
    data = json.loads(body)
    assert data["ok"] is False and data["error"] == "boom"
    # A discovery that works keeps the tools on the row.
    monkeypatch.setattr(mcp_mod, "discover_tools", lambda *a, **k: ([{"name": "search"}], None))
    st, body, _ = _req(server(), f"{OLD}/{NORTHWIND}/discover", method="POST", raw=b"{}")
    assert st == 200 and json.loads(body) == {"ok": True, "tools": [{"name": "search"}]}


def test_a_server_is_trusted_and_removed(server, secrets):
    """PUT and DELETE /api/mcp/servers/<name>."""
    _req(server(), OLD, method="POST", raw=_body(SAVE))
    # The trust of a server that does not exist is a 404.
    st, body, _ = _req(server(), f"{OLD}/{NORTHWIND}", method="PUT",
                       raw=_body({"trust_readonly": True}))
    assert st == 404 and json.loads(body)["error"] == "unknown_server"
    # A body that is JSON but not an object is refused by the guard of the
    # request layer: a 400, never a crash.
    for raw in (b"[1, 2]", b'"alex"', b"null"):
        st, body, _ = _req(server(), f"{OLD}/{ALEX}", method="PUT", raw=raw)
        assert st == 400 and "JSON object" in json.loads(body)["error"], (raw, st)
    # A body that is not JSON at all is no payload for the route: it is not
    # a crash either.
    st, _, _ = _req(server(), f"{OLD}/{ALEX}", method="PUT", raw=b"{not json")
    assert st == 200
    # ".../name/anything" still removes the server "name".
    st, body, _ = _req(server(), f"{OLD}/{ALEX}/anything", method="DELETE")
    assert st == 200 and json.loads(body) == {"ok": True}
    st, body, _ = _req(server(), OLD)
    assert json.loads(body)["rows"] == []


def test_the_old_api_keeps_the_gate_of_the_server(server):
    """Unlike the connectors API, the old MCP paths are not local-only: they
    keep the gate of the server (a session, the CSRF, the origin guard)."""
    base = server(peer="192.168.50.7")
    st, body, _ = _req(base, OLD)
    assert st == 401 and json.loads(body)["error"] == "authentication required"
    st, _, _ = _req(base, OLD, method="POST", raw=b"{}")
    assert st == 401


def test_a_database_that_cannot_be_read_is_not_a_500(server, monkeypatch):
    """The list of the servers is a nicety of the answer: a database that
    cannot be read is an empty list, never a 500 of the server."""
    from ops_dashboard import db as _db

    def _boom():
        raise RuntimeError("the database of northwind cannot be read")

    monkeypatch.setattr(_db, "list_mcp_servers", _boom)
    st, body, ctype = _req(server(), OLD)
    assert st == 200 and ctype == "application/json"
    assert json.loads(body) == {"rows": []}
    assert "northwind" not in body.decode("utf-8")


# ── the MCP servers section of the Conectores page ────────────────────────

def test_the_section_is_local_only():
    """The guard of the connectors API: this page is this machine's page."""
    from ops_dashboard import routes_mcp

    class _Fake:
        """The part of the handler that the guard of the group uses."""

        def _is_local(self) -> bool:
            return False

        def _send(self, status, body, content_type="text/html", headers=None):
            self.sent = (status, body, content_type)

    handler = _Fake()
    routes_mcp.mcp_list(handler)
    status, body, _ = handler.sent
    assert status == 403 and json.loads(body)["error"] == "local_only"


def test_the_section_saves_and_lists(server, secrets):
    """POST /api/connectors/mcp/servers and GET /api/connectors/mcp."""
    st, body, ctype = _req(server(), SECTION)
    assert st == 200 and "json" in ctype
    data = json.loads(body)
    assert data["ok"] is True and data["keychain"] is True and data["servers"] == []

    st, body, _ = _req(server(), f"{SECTION}/servers", method="POST",
                       raw=_body({**SAVE, "env": {"LOG_LEVEL": "info"},
                                  "secret_env": {"FAKE_TOKEN": "alex-secret"}}))
    assert st == 200, body[:200]
    view = json.loads(body)["server"]
    assert view["name"] == ALEX and view["env"] == {"LOG_LEVEL": "info"}
    # The secret goes to the keychain: the answer only says that it is set.
    assert view["secret_vars"] == [{"name": "FAKE_TOKEN", "set": True}]
    assert "alex-secret" not in body.decode("utf-8")
    assert secrets.get(f"mcp-env:{ALEX}:FAKE_TOKEN") == "alex-secret"

    st, body, _ = _req(server(), SECTION)
    assert [s["name"] for s in json.loads(body)["servers"]] == [ALEX]


# ── the sweep: every route of the group, with every method ────────────────

# Every route of the group, with every method and with the bodies a request
# can carry: the good ones, the empty ones, the broken ones and the names that
# are not there. The answer of each of them is a status and never a traceback.
SWEEP = (
    ("the servers", "GET", OLD, None, 200, None),
    ("a server that is not there", "GET", f"{OLD}/{NORTHWIND}", None, 404, "not found"),
    ("a discovery with a GET", "GET", f"{OLD}/{NORTHWIND}/discover", None, 405, "method not allowed"),
    ("an unknown subpath", "GET", f"{OLD}/{NORTHWIND}/extra", None, 404, "unknown subpath"),
    ("the create", "POST", OLD, b"{}", 400, None),
    ("the create broken", "POST", OLD, b"{not json", 400, None),
    ("the create that is not an object", "POST", OLD, b"[1, 2]", 400, "body must be a JSON object"),
    ("the create of a server", "POST", OLD, _body(SAVE), 200, None),
    ("the discovery of a server", "POST", f"{OLD}/{NORTHWIND}/discover", b"{}", 404, "not found"),
    ("a post that is not a discovery", "POST", f"{OLD}/{NORTHWIND}/whatever", b"{}", 404, None),
    ("the update of a server", "PUT", f"{OLD}/{ALEX}", b"{}", 200, None),
    ("the update that is not an object", "PUT", f"{OLD}/{ALEX}", b"[1, 2]", 400,
     "body must be a JSON object"),
    ("the update of a server that is not there", "PUT", f"{OLD}/{NORTHWIND}",
     _body({"trust_readonly": True}), 404, "unknown_server"),
    ("the update with a tail", "PUT", f"{OLD}/{NORTHWIND}/extra", b"{}", 404, "not found"),
    ("the delete of a server", "DELETE", f"{OLD}/{NORTHWIND}", None, 404, "not found"),
    ("the delete without a name", "DELETE", f"{OLD}/", None, 400, "bad name"),
    ("the servers patch", "PATCH", OLD, b"{}", 404, None),
    ("the section", "GET", SECTION, None, 200, None),
    ("the save", "POST", f"{SECTION}/servers", b"{}", 400, "bad_name"),
    ("the save broken", "POST", f"{SECTION}/servers", b"{not json", 400, "bad_json"),
    ("the save that is not an object", "POST", f"{SECTION}/servers", b"[1, 2]", 400,
     "body must be a JSON object"),
    ("the save of a server", "POST", f"{SECTION}/servers", _body(SAVE), 200, None),
    ("the save with a bad env", "POST", f"{SECTION}/servers",
     _body({**SAVE, "env": "not-an-object"}), 400, "bad_env"),
    ("the save with a bad token", "POST", f"{SECTION}/servers",
     _body({**SAVE, "token": 42}), 400, "bad_token"),
    ("the refresh of a server that is not there", "POST", f"{SECTION}/servers/{NORTHWIND}/refresh",
     b"{}", 404, "unknown_server"),
    ("the permission", "POST", f"{SECTION}/servers/{NORTHWIND}/permission", b"{}", 400, "bad_permission"),
    ("the mode", "POST", f"{SECTION}/servers/{NORTHWIND}/tools/search/mode", b"{}", 400, "bad_mode"),
    ("the call", "POST", f"{SECTION}/servers/{NORTHWIND}/tools/search/call", b"{}", 404, "unknown_server"),
    ("the call with bad arguments", "POST", f"{SECTION}/servers/{NORTHWIND}/tools/search/call",
     _body({"arguments": "not-an-object"}), 400, "bad_arguments"),
    ("the remove of a server that is not there", "POST", f"{SECTION}/servers/{NORTHWIND}/remove",
     b"{}", 404, "unknown_server"),
    ("the section put", "PUT", SECTION, b"{}", 404, None),
    ("the section delete", "DELETE", SECTION, None, 404, None),
    ("the save with a GET", "GET", f"{SECTION}/servers", None, 404, None),
    ("a path under the section", "GET", f"{SECTION}/extra", None, 404, None),
)


@pytest.mark.parametrize("label,method,path,raw,status,error", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_route_of_the_group_answers_with_a_server_error(server, secrets,
                                                            label, method, path, raw, status, error):
    """Every route of the group answers with a status and never with the
    traceback of the server: a 500 in the group is a broken page of the
    MCP servers, and the panel asks for these answers on every visit."""
    st, body, ctype = _req(server(), path, method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st == status, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert st < 500
    assert not any(m in text for m in _ERROR_MARKERS), f"{method} {path} ({label}) leaked a traceback"
    assert ctype is not None, f"{method} {path} ({label}) answered without a content type"
    if "json" in ctype:
        data = json.loads(text)
        assert data is not None, f"{method} {path} ({label}) answered {text[:300]}"
        if error is not None:
            assert data["error"] == error, f"{method} {path} ({label}) answered {text[:300]}"


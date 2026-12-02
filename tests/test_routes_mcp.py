"""The MCP group, out of the monolith (task #39).

Two groups of paths live in ``ops_dashboard/routes_mcp.py``, on the shared route
registry:

* ``/api/mcp/servers*`` — the API the old dashboard still drives;
* ``/api/connectors/mcp/*`` — the MCP servers section of the Conectores page.

This file pins what that module must not change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies (and the corners
  of the old chain: the compact list, the indented single server, the 404 of a
  name that does not exist, the 405 of a GET on ".../discover", the plain 404 of
  a POST that is not a discovery);
* the same security: the Conectores-page paths are local-only and same-origin
  (the guard of ``routes_connectors``), while the old MCP paths keep the gate
  of the server;
* the same secrets: a bearer token or a secret variable is accepted on a write
  and never returned.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

# The routes of the module, as they are registered on the shared registry.
MCP_ROUTES = (
    # the old API, which the dashboard still drives
    ("GET", "/api/mcp/servers"),
    ("GET", "/api/mcp/servers/<rest...>"),
    ("POST", "/api/mcp/servers"),
    ("POST", "/api/mcp/servers/<rest...>"),
    ("PUT", "/api/mcp/servers/<rest...>"),
    ("DELETE", "/api/mcp/servers/<rest...>"),
    # the MCP servers section of the Conectores page
    ("GET", "/api/connectors/mcp"),
    ("POST", "/api/connectors/mcp/servers"),
    ("POST", "/api/connectors/mcp/servers/<name>/refresh"),
    ("POST", "/api/connectors/mcp/servers/<name>/permission"),
    ("POST", "/api/connectors/mcp/servers/<name>/tools/<tool>/mode"),
    ("POST", "/api/connectors/mcp/servers/<name>/tools/<tool>/call"),
    ("POST", "/api/connectors/mcp/servers/<name>/remove"),
)

NOT_FOUND = {"error": "not found"}
UNKNOWN_SUBPATH = {"error": "unknown subpath"}
METHOD_NOT_ALLOWED = {"error": "method not allowed"}


class FakeHandler:
    """The part of ``DashboardHandler`` that the MCP routes use.

    The routes are called through the shared registry, so the paths and their
    patterns are tested too; this object only stands in for the request.
    """

    def __init__(self, method: str = "GET", path: str = "/api/mcp/servers", *,
                 body: bytes = b"", headers: dict | None = None, local: bool = True):
        self.command = method
        self.path = path
        self.headers = {"Host": "127.0.0.1:7777", "Content-Type": "application/json"}
        self.headers.update(headers or {})
        if body:
            self.headers["Content-Length"] = str(len(body))
        self.rfile = io.BytesIO(body)
        self._local = local
        self.sent: tuple | None = None

    def _is_local(self) -> bool:
        return self._local

    def _send(self, status: int, body: bytes, content_type: str = "text/html",
              headers: dict | None = None) -> None:
        self.sent = (status, body, content_type, headers)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw or b"{}")
        except Exception:
            return {}


def _call(method: str, path: str, *, body: bytes = b"", headers: dict | None = None,
          local: bool = True) -> tuple:
    """Send a request to the registry and return what was answered."""
    from ops_dashboard.routing import router

    handler = FakeHandler(method, path, body=body, headers=headers, local=local)
    # The server dispatches on the path without the query; the route reads the
    # query out of ``handler.path``.
    assert router.dispatch(handler, method, path.split("?", 1)[0]), (method, path)
    assert handler.sent is not None, (method, path)
    return handler.sent


def _get(path: str, **kw) -> tuple:
    return _call("GET", path, **kw)


def _post(path: str, body: dict | None = None, **kw) -> tuple:
    raw = b"" if body is None else json.dumps(body).encode()
    return _call("POST", path, body=raw, **kw)


def _put(path: str, body: dict | None = None, **kw) -> tuple:
    raw = b"" if body is None else json.dumps(body).encode()
    return _call("PUT", path, body=raw, **kw)


def _delete(path: str, **kw) -> tuple:
    return _call("DELETE", path, **kw)


def _json(sent: tuple) -> dict:
    return json.loads(sent[1] or b"{}")


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from ops_dashboard import db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "mcp.db")
    _db.init_db()
    return _db


@pytest.fixture()
def keychain():
    """The secrets live in memory: a test never writes to the keychain of the
    machine that runs it."""
    from ops_dashboard import connector_tokens as tokens
    prev = tokens.use_backend(tokens.MemoryBackend())
    yield tokens.backend()
    tokens.use_backend(prev)


@pytest.fixture()
def clean_registry():
    """The hub registers every server as a connector: the registry is global,
    so the servers of a test are unregistered when it ends."""
    from ops_dashboard import connector_registry as registry
    yield registry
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


def test_the_monolith_does_not_grow_the_mcp_group_back():
    """The point of the move: server.py does not answer the MCP group any more."""
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    for gone in ('path == "/api/mcp/servers"', 'path.startswith("/api/mcp/servers")',
                 'path == "/api/connectors/mcp"', 'path.startswith("/api/connectors/mcp")'):
        assert gone not in src, gone


# ── the old MCP servers API ────────────────────────────────────────────────

def test_the_mcp_servers_are_listed(db):
    db.upsert_mcp_server("northwind", "stdio", command=["northwind"])
    sent = _get("/api/mcp/servers")
    assert sent[0] == 200
    rows = _json(sent)["rows"]
    assert [r["name"] for r in rows] == ["northwind"]


def test_one_mcp_server_is_answered(db):
    db.upsert_mcp_server("northwind", "stdio", command=["northwind"])
    sent = _get("/api/mcp/servers/northwind")
    assert sent[0] == 200
    body = _json(sent)
    assert body["name"] == "northwind" and body["transport"] == "stdio"


def test_an_mcp_server_that_does_not_exist_is_a_404(db):
    sent = _get("/api/mcp/servers/northwind")
    assert sent[0] == 404
    assert _json(sent) == NOT_FOUND


def test_a_get_on_discover_is_a_405(db):
    """Only a POST discovers: a GET on the same path is not allowed."""
    sent = _get("/api/mcp/servers/northwind/discover")
    assert sent[0] == 405
    assert _json(sent) == METHOD_NOT_ALLOWED


def test_an_unknown_subpath_is_a_404(db):
    sent = _get("/api/mcp/servers/northwind/northwind")
    assert sent[0] == 404
    assert _json(sent) == UNKNOWN_SUBPATH


def test_an_mcp_server_is_created(db):
    sent = _post("/api/mcp/servers", {"name": "northwind", "transport": "stdio",
                                      "command": ["northwind"]})
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True and body["id"] > 0
    assert db.get_mcp_server("northwind")["transport"] == "stdio"


def test_an_mcp_server_without_a_name_is_a_400(db):
    sent = _post("/api/mcp/servers", {"transport": "stdio"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "name required, transport in {stdio,http,sse}"


def test_a_transport_that_is_not_one_is_a_400(db):
    sent = _post("/api/mcp/servers", {"name": "northwind", "transport": "carrier-pigeon"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "name required, transport in {stdio,http,sse}"


def test_a_post_that_is_not_a_discovery_is_a_plain_404(db):
    """The old chain only answered the paths that end in "/discover"."""
    sent = _post("/api/mcp/servers/northwind/whatever", {})
    assert sent[0] == 404
    assert sent[1] == b"not found"


def test_the_discovery_of_a_server_that_does_not_exist_is_a_404(db):
    sent = _post("/api/mcp/servers/northwind/discover", {})
    assert sent[0] == 404
    assert _json(sent) == NOT_FOUND


def test_a_discovery_that_fails_is_answered_with_the_error(db, monkeypatch):
    from ops_dashboard import mcp as mcp_mod
    db.upsert_mcp_server("northwind", "stdio", command=["northwind"])
    monkeypatch.setattr(mcp_mod, "discover_tools", lambda *a, **k: (None, "boom"))
    sent = _post("/api/mcp/servers/northwind/discover", {})
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is False and body["error"] == "boom"
    # The error is kept on the row, so the page can show it.
    assert db.get_mcp_server("northwind")["last_error"] == "boom"


def test_a_discovery_that_works_caches_the_tools(db, monkeypatch):
    from ops_dashboard import mcp as mcp_mod
    db.upsert_mcp_server("northwind", "stdio", command=["northwind"])
    monkeypatch.setattr(mcp_mod, "discover_tools", lambda *a, **k: ([{"name": "search"}], None))
    sent = _post("/api/mcp/servers/northwind/discover", {})
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True and body["tools"] == [{"name": "search"}]
    assert db.get_mcp_server("northwind")["tools_cache"] == [{"name": "search"}]


def test_the_user_can_trust_a_server(db):
    from ops_dashboard import db_mcp
    db.upsert_mcp_server("northwind", "stdio", command=["northwind"])
    db_mcp.set_mcp_server_trust("northwind", False)
    sent = _put("/api/mcp/servers/northwind", {"trust_readonly": True})
    assert sent[0] == 200
    assert _json(sent) == {"ok": True}
    assert db.get_mcp_server("northwind")["trust_readonly"] == 1


def test_trusting_a_server_that_does_not_exist_is_a_404(db):
    sent = _put("/api/mcp/servers/northwind", {"trust_readonly": True})
    assert sent[0] == 404
    assert _json(sent)["error"] == "unknown_server"


def test_a_put_with_more_than_one_segment_deletes_the_row(db):
    """The old chain fell through to a branch that deleted the whole name."""
    db.upsert_mcp_server("northwind/extra", "stdio", command=["northwind"])
    sent = _put("/api/mcp/servers/northwind/extra", {})
    assert sent[0] == 200
    assert _json(sent) == {"ok": True}
    assert db.get_mcp_server("northwind/extra") is None


def test_a_put_with_a_tail_that_does_not_exist_is_a_404(db):
    sent = _put("/api/mcp/servers/northwind/extra", {})
    assert sent[0] == 404
    assert _json(sent) == NOT_FOUND


def test_a_delete_takes_the_first_segment_of_the_tail(db, keychain):
    """".../name/anything" still removes the server "name"."""
    db.upsert_mcp_server("northwind", "stdio", command=["northwind"])
    sent = _delete("/api/mcp/servers/northwind/anything")
    assert sent[0] == 200
    assert _json(sent) == {"ok": True}
    assert db.get_mcp_server("northwind") is None


def test_deleting_a_server_that_does_not_exist_is_a_404(db):
    sent = _delete("/api/mcp/servers/northwind")
    assert sent[0] == 404
    assert _json(sent) == NOT_FOUND


def test_deleting_without_a_name_is_a_400(db):
    sent = _delete("/api/mcp/servers/")
    assert sent[0] == 400
    assert _json(sent) == {"error": "bad name"}


def test_the_old_mcp_paths_keep_the_gate_of_the_server(db):
    """Unlike the connectors API, the old MCP paths are not local-only: they
    keep the gate of the server (a session, the CSRF, the origin guard)."""
    db.upsert_mcp_server("northwind", "stdio", command=["northwind"])
    sent = _get("/api/mcp/servers", headers={"Origin": "https://evil.example"})
    assert sent[0] == 200
    assert [r["name"] for r in _json(sent)["rows"]] == ["northwind"]


# ── the Conectores page: the MCP servers section ──────────────────────────

def test_the_section_is_local_only(db, keychain, clean_registry):
    """The guard of the connectors API: this page is this machine's page."""
    sent = _get("/api/connectors/mcp", local=False)
    assert sent[0] == 403
    assert _json(sent)["error"] == "local_only"


def test_the_section_refuses_another_origin(db, keychain, clean_registry):
    sent = _get("/api/connectors/mcp", headers={"Origin": "https://evil.example"})
    assert sent[0] == 403
    assert _json(sent)["error"] == "cross_origin"


def test_the_section_refuses_a_post_that_is_not_json(db, keychain, clean_registry):
    """No simple cross-site form post: a write must be a JSON body."""
    sent = _call("POST", "/api/connectors/mcp/servers", body=b"{}",
                 headers={"Content-Type": "text/plain"})
    assert sent[0] == 415
    assert _json(sent)["error"] == "json_required"


def test_the_servers_are_listed(db, keychain, clean_registry):
    _post("/api/connectors/mcp/servers", {"name": "northwind", "transport": "stdio",
                                           "command": ["northwind"]})
    sent = _get("/api/connectors/mcp")
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True and body["keychain"] is True
    assert [s["name"] for s in body["servers"]] == ["northwind"]


def test_a_server_is_saved(db, keychain, clean_registry):
    sent = _post("/api/connectors/mcp/servers", {"name": "northwind", "transport": "stdio",
                                                  "command": ["northwind"],
                                                  "env": {"LOG_LEVEL": "info"}})
    assert sent[0] == 200
    server = _json(sent)["server"]
    assert server["name"] == "northwind" and server["command"] == ["northwind"]
    assert server["env"] == {"LOG_LEVEL": "info"}


def test_a_secret_is_stored_and_never_returned(db, keychain, clean_registry):
    """The secret goes to the keychain; the answer only says that it is set."""
    sent = _post("/api/connectors/mcp/servers", {"name": "northwind", "transport": "stdio",
                                                  "command": ["northwind"],
                                                  "secret_env": {"FAKE_TOKEN": "alex-secret"}})
    assert sent[0] == 200
    body = _json(sent)
    assert body["server"]["secret_vars"] == [{"name": "FAKE_TOKEN", "set": True}]
    assert "alex-secret" not in json.dumps(body)
    assert keychain.get("mcp-env:northwind:FAKE_TOKEN") == "alex-secret"


def test_a_server_with_a_bad_env_is_refused(db, keychain, clean_registry):
    sent = _post("/api/connectors/mcp/servers", {"name": "northwind", "transport": "stdio",
                                                  "command": ["northwind"], "env": "not-an-object"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_env"


def test_a_server_with_a_bad_token_is_refused(db, keychain, clean_registry):
    sent = _post("/api/connectors/mcp/servers", {"name": "northwind", "transport": "stdio",
                                                  "command": ["northwind"], "token": 42})
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_token"


def test_a_server_with_a_bad_name_is_refused(db, keychain, clean_registry):
    sent = _post("/api/connectors/mcp/servers", {"name": "Northwind!", "transport": "stdio",
                                                  "command": ["northwind"]})
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_name"


def test_a_variable_that_looks_secret_goes_to_the_secret_variables(db, keychain, clean_registry):
    """A secret-looking variable in ``env`` is refused: it would be stored in
    plain text in the row."""
    sent = _post("/api/connectors/mcp/servers", {"name": "northwind", "transport": "stdio",
                                                  "command": ["northwind"],
                                                  "env": {"OPENAI_API_KEY": "sk-alex"}})
    assert sent[0] == 400
    assert _json(sent)["error"] == "secret_in_env"


def test_the_refresh_of_a_server_that_does_not_exist_is_a_404(db, keychain, clean_registry):
    sent = _post("/api/connectors/mcp/servers/northwind/refresh", {})
    assert sent[0] == 404
    assert _json(sent)["error"] == "unknown_server"


def test_the_permission_of_a_server_is_changed(db, keychain, clean_registry):
    _post("/api/connectors/mcp/servers", {"name": "northwind", "transport": "stdio",
                                           "command": ["northwind"]})
    sent = _post("/api/connectors/mcp/servers/northwind/permission", {"permission": "write"})
    assert sent[0] == 200
    assert _json(sent)["server"]["permission"] == "write"


def test_a_permission_that_is_not_read_or_write_is_refused(db, keychain, clean_registry):
    sent = _post("/api/connectors/mcp/servers/northwind/permission", {"permission": "admin"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_permission"


def test_a_tool_mode_that_is_not_one_is_refused(db, keychain, clean_registry):
    sent = _post("/api/connectors/mcp/servers/northwind/tools/search/mode", {"mode": "maybe"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_mode"


def test_a_tool_that_is_not_known_is_a_404(db, keychain, clean_registry):
    _post("/api/connectors/mcp/servers", {"name": "northwind", "transport": "stdio",
                                           "command": ["northwind"]})
    sent = _post("/api/connectors/mcp/servers/northwind/tools/search/mode", {"mode": "read"})
    assert sent[0] == 404
    assert _json(sent)["error"] == "unknown_tool"


def test_the_arguments_of_a_call_must_be_an_object(db, keychain, clean_registry):
    sent = _post("/api/connectors/mcp/servers/northwind/tools/search/call",
                 {"arguments": "not-an-object"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_arguments"


def test_a_server_is_removed_with_its_secrets(db, keychain, clean_registry):
    _post("/api/connectors/mcp/servers", {"name": "northwind", "transport": "stdio",
                                           "command": ["northwind"],
                                           "secret_env": {"FAKE_TOKEN": "alex-secret"}})
    assert keychain.items
    sent = _post("/api/connectors/mcp/servers/northwind/remove", {})
    assert sent[0] == 200
    assert _json(sent) == {"ok": True}
    assert keychain.items == {}
    assert _json(_get("/api/connectors/mcp"))["servers"] == []

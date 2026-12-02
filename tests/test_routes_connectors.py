"""The connectors group, out of the monolith (task #38).

The ``/connectors`` page, the ``/api/connectors/*`` API and the old
``/api/mcp/servers`` API live in ``ops_dashboard/routes_connectors.py``, on
the shared route registry. This file pins what that module must not change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies (the page, the
  list of connectors, the client id, the OAuth flow, the personal token, the
  flows, the permission, the pending actions, the expiry, the audit, and the
  old MCP servers API with its corners);
* the same security: the connectors API is local-only and same-origin (its own
  guard: loopback peer, loopback ``Host``, same ``Origin``, same-site fetch,
  JSON bodies), while the old MCP paths keep the gate of the server;
* the same rules: a write needs the payload hash of the card, and a grant of
  ``write`` needs a new consent.

The people in the fixtures are fictional on purpose (``northwind``): no name
of the team is used here.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from connectors_fake import fake_spec

# The routes of the module, as they are registered on the shared registry.
CONNECTOR_ROUTES = (
    ("GET", "/connectors"),
    ("GET", "/connectors.css"),
    ("GET", "/api/connectors"),
    ("POST", "/api/connectors/<connector_id>/client"),
    ("POST", "/api/connectors/<connector_id>/connect"),
    ("POST", "/api/connectors/<connector_id>/connect-token"),
    ("GET", "/api/connectors/flows/<state>"),
    ("POST", "/api/connectors/<connector_id>/disconnect"),
    ("POST", "/api/connectors/<connector_id>/permission"),
    ("GET", "/api/connectors/actions"),
    ("POST", "/api/connectors/actions/<action_id>/confirm"),
    ("POST", "/api/connectors/actions/<action_id>/reject"),
    ("GET", "/api/connectors/expiring"),
    ("GET", "/api/connectors/audit"),
)

# The old MCP servers API, which the dashboard still drives.
MCP_ROUTES = (
    ("GET", "/api/mcp/servers"),
    ("GET", "/api/mcp/servers/<rest...>"),
    ("POST", "/api/mcp/servers"),
    ("POST", "/api/mcp/servers/<rest...>"),
    ("PUT", "/api/mcp/servers/<rest...>"),
    ("DELETE", "/api/mcp/servers/<rest...>"),
)

NOT_FOUND = {"error": "not found"}
UNKNOWN_SUBPATH = {"error": "unknown subpath"}
METHOD_NOT_ALLOWED = {"error": "method not allowed"}


class FakeHandler:
    """The part of ``DashboardHandler`` that the connectors routes use.

    The routes are called through the shared registry, so the paths and their
    patterns are tested too; this object only stands in for the request.
    """

    def __init__(self, method: str = "GET", path: str = "/api/connectors", *,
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
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "connectors.db")
    _db.init_db()
    return _db


@pytest.fixture()
def keychain():
    """The credentials live in memory: a test never writes to the keychain of
    the machine that runs it."""
    from ops_dashboard import connector_tokens as tokens
    prev = tokens.use_backend(tokens.MemoryBackend())
    yield tokens.backend()
    tokens.use_backend(prev)


@pytest.fixture()
def connectors(db, keychain):
    """Three fake connectors: one OAuth, one that takes a personal token and
    one that is an MCP server (the last one is not in the list of connectors).
    """
    from ops_dashboard import connector_registry as registry

    oauth_spec = fake_spec("fakechat")
    token_spec = registry.ConnectorSpec(
        id="faketoken", name="FakeToken", auth="token",
        allowed_hosts=("api.fake.test",), token_auth=True)
    mcp_spec = registry.ConnectorSpec(
        id="fakemcp", name="FakeMcp", auth="mcp", allowed_hosts=())
    try:
        for spec in (oauth_spec, token_spec, mcp_spec):
            registry.register(spec, replace=True)
        yield oauth_spec, token_spec, mcp_spec
    finally:
        for spec in (oauth_spec, token_spec, mcp_spec):
            registry.unregister(spec.id)


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_connectors_routes_are_registered():
    """The group left the if/elif chain: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in CONNECTOR_ROUTES + MCP_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_connectors_group_back():
    """The point of the move: server.py does not answer the connectors group
    any more."""
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    for gone in ('path == "/api/connectors"', 'path == "/api/connectors/actions"',
                 'path == "/api/connectors/audit"', 'path == "/api/connectors/expiring"',
                 'path == "/api/mcp/servers"', 'path.startswith("/api/connectors/")',
                 'path.startswith("/api/mcp/servers")'):
        assert gone not in src, gone


# ── the guard: local-only, same-origin, JSON bodies ───────────────────────

def test_the_guard_refuses_a_request_from_another_machine():
    from ops_dashboard import routes_connectors as rc
    h = FakeHandler("GET", "/api/connectors", local=False)
    assert rc.guard_failure(h) == (403, "local_only")


@pytest.mark.parametrize("host", ["evil.example", "example.com:8080", "127.0.0.1.evil.example"])
def test_the_guard_refuses_a_host_that_is_not_this_machine(host):
    """DNS rebinding: the Host must be a loopback name."""
    from ops_dashboard import routes_connectors as rc
    h = FakeHandler("GET", "/api/connectors", headers={"Host": host})
    assert rc.guard_failure(h) == (421, "invalid_host")


@pytest.mark.parametrize("host", ["127.0.0.1:7777", "localhost:7777", "[::1]:7777"])
def test_the_guard_lets_the_loopback_hosts_through(host):
    from ops_dashboard import routes_connectors as rc
    h = FakeHandler("GET", "/api/connectors", headers={"Host": host})
    assert rc.guard_failure(h) is None


def test_the_guard_refuses_another_origin():
    from ops_dashboard import routes_connectors as rc
    h = FakeHandler("GET", "/api/connectors", headers={"Origin": "https://evil.example"})
    assert rc.guard_failure(h) == (403, "cross_origin")
    # The origin of the page itself is fine.
    h = FakeHandler("GET", "/api/connectors", headers={"Origin": "http://127.0.0.1:7777"})
    assert rc.guard_failure(h) is None


def test_the_guard_refuses_a_cross_site_fetch():
    from ops_dashboard import routes_connectors as rc
    h = FakeHandler("GET", "/api/connectors", headers={"Sec-Fetch-Site": "cross-site"})
    assert rc.guard_failure(h) == (403, "cross_site")
    for site in ("same-origin", "none"):
        h = FakeHandler("GET", "/api/connectors", headers={"Sec-Fetch-Site": site})
        assert rc.guard_failure(h) is None


def test_the_guard_refuses_a_post_that_is_not_json():
    """No simple cross-site form post: a write must be a JSON body."""
    from ops_dashboard import routes_connectors as rc
    h = FakeHandler("POST", "/api/connectors/fakechat/client",
                    headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert rc.guard_failure(h) == (415, "json_required")
    # A charset on the content type is still JSON.
    h = FakeHandler("POST", "/api/connectors/fakechat/client",
                    headers={"Content-Type": "application/json; charset=utf-8"})
    assert rc.guard_failure(h) is None


def test_a_refused_request_never_reaches_the_route(connectors):
    """The guard answers before the route does, and it says why."""
    sent = _get("/api/connectors", headers={"Origin": "https://evil.example"})
    assert sent[0] == 403
    body = _json(sent)
    assert body["ok"] is False and body["error"] == "cross_origin"
    # A write with a form body is refused the same way.
    sent = _call("POST", "/api/connectors/fakechat/client", body=b"client_id=x",
                 headers={"Content-Type": "text/plain"})
    assert sent[0] == 415
    assert _json(sent)["error"] == "json_required"


def test_the_page_is_guarded_too(connectors):
    """The page is local-only as well: it is the connectors of this machine."""
    sent = _get("/connectors", local=False)
    assert sent[0] == 403
    assert _json(sent)["error"] == "local_only"


# ── the page ───────────────────────────────────────────────────────────────

def test_the_connectors_page_is_served_with_its_own_csp(connectors):
    sent = _get("/connectors")
    assert sent[0] == 200
    assert sent[2].startswith("text/html")
    headers = sent[3] or {}
    csp = headers["Content-Security-Policy"]
    for directive in ("default-src 'self'", "script-src 'self'", "object-src 'none'",
                      "base-uri 'none'", "form-action 'none'", "frame-ancestors 'none'"):
        assert directive in csp, directive
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp


def test_the_stylesheet_of_the_page_is_served(connectors):
    sent = _get("/connectors.css")
    assert sent[0] == 200
    assert sent[2].startswith("text/css")
    assert sent[1]


# ── the list of the connectors ─────────────────────────────────────────────

def test_the_connectors_are_listed(connectors):
    sent = _get("/api/connectors")
    assert sent[0] == 200
    assert sent[2].startswith("application/json")
    body = _json(sent)
    assert body["ok"] is True
    assert body["keychain"] is True
    ids = [c["id"] for c in body["connectors"]]
    assert "fakechat" in ids and "faketoken" in ids
    # The MCP servers are not connectors of this list: they have their own.
    assert "fakemcp" not in ids
    assert body["pending"] == 0
    assert body["legacy_token_connections"] == 0


def test_the_card_of_a_connector_tells_the_truth(connectors):
    body = _json(_get("/api/connectors"))
    card = next(c for c in body["connectors"] if c["id"] == "fakechat")
    assert card["status"] == "disconnected"
    assert card["permission"] == "read"
    assert card["client_id"] == "" and card["client_id_set"] is False
    assert card["credential"]["connected"] is False


# ── the client id (BYOK) ───────────────────────────────────────────────────

def test_the_client_id_is_saved_and_cleared(connectors):
    sent = _post("/api/connectors/fakechat/client", {"client_id": "my-cid"})
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True
    assert body["connector"]["client_id"] == "my-cid"
    assert body["connector"]["client_id_set"] is True
    # And it can be cleared again.
    sent = _post("/api/connectors/fakechat/client", {"client_id": ""})
    assert sent[0] == 200
    assert _json(sent)["connector"]["client_id"] == ""


def test_the_client_id_is_audited(connectors):
    _post("/api/connectors/fakechat/client", {"client_id": "my-cid"})
    events = [e["event"] for e in _json(_get("/api/connectors/audit"))["events"]]
    assert "client_saved" in events
    _post("/api/connectors/fakechat/client", {"client_id": ""})
    events = [e["event"] for e in _json(_get("/api/connectors/audit"))["events"]]
    assert "client_cleared" in events


def test_a_client_id_that_is_not_printable_is_a_400(connectors):
    sent = _post("/api/connectors/fakechat/client", {"client_id": "bad id with spaces"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_client_id"


def test_a_client_secret_that_is_not_printable_is_a_400(connectors):
    sent = _post("/api/connectors/fakechat/client",
                 {"client_id": "my-cid", "client_secret": "bad secret"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_client_secret"


def test_the_client_secret_goes_to_the_keychain(connectors, keychain):
    sent = _post("/api/connectors/fakechat/client",
                 {"client_id": "my-cid", "client_secret": "s3cret"})
    assert sent[0] == 200
    assert keychain.get("connector-client-secret:fakechat") == "s3cret"
    # The secret is never in the answer.
    assert "s3cret" not in sent[1].decode()


def test_an_unknown_connector_is_a_404(connectors):
    sent = _post("/api/connectors/northwind/client", {"client_id": "x"})
    assert sent[0] == 404
    assert _json(sent)["error"] == "unknown_connector"


# ── connecting ────────────────────────────────────────────────────────────

def test_connecting_without_a_client_id_is_refused(connectors):
    """A BYOK connector needs the user's own client id first."""
    sent = _post("/api/connectors/fakechat/connect", {"permission": "read"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "client_id_required"


def test_a_permission_the_registry_does_not_know_is_refused(connectors):
    sent = _post("/api/connectors/fakechat/connect", {"permission": "admin"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_permission"


def test_connecting_answers_the_flow(connectors, monkeypatch):
    from ops_dashboard import connector_oauth as oauth
    monkeypatch.setattr(oauth, "start", lambda cid, permission: {
        "state": "northwind", "authorize_url": "https://auth.fake.test/authorize?x=1",
        "redirect_uri": "http://127.0.0.1:1/cb", "expires_at": 0})
    sent = _post("/api/connectors/fakechat/connect", {"permission": "read"})
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True and body["state"] == "northwind"


def test_a_token_connector_is_not_connected_with_oauth(connectors):
    """A token connector connects through the token kit, never with OAuth."""
    sent = _post("/api/connectors/faketoken/connect", {"permission": "read"})
    assert sent[0] == 400
    body = _json(sent)
    assert body["error"] == "token_connector"
    assert "/api/connectors/token/faketoken/token" in body["message"]


def test_connecting_with_a_token_needs_a_token(connectors):
    sent = _post("/api/connectors/fakechat/connect-token", {})
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_token"


def test_a_token_with_spaces_is_refused(connectors):
    sent = _post("/api/connectors/fakechat/connect-token", {"token": "abc def"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_token"


def test_a_connector_that_does_not_take_a_token_refuses_it(connectors):
    sent = _post("/api/connectors/fakechat/connect-token", {"token": "abc123"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "token_not_supported"


def test_the_flow_of_an_unknown_state_is_a_404(connectors):
    sent = _get("/api/connectors/flows/northwind")
    assert sent[0] == 404
    assert _json(sent)["error"] == "unknown_state"


def test_the_flow_of_a_started_connection_is_answered(connectors):
    """The page polls the flow after the consent: the state answers it."""
    import time

    from ops_dashboard import connector_oauth as oauth
    flow = oauth.Flow(state="northwind", connector_id="fakechat", permission="read",
                      verifier="v", redirect_uri="http://127.0.0.1:1/cb", client_id="my-cid",
                      scopes=["fake.read"], created=time.time())
    oauth._FLOWS[flow.state] = flow
    try:
        sent = _get("/api/connectors/flows/northwind")
        assert sent[0] == 200
        body = _json(sent)
        assert body["ok"] is True
        assert body["state"] == "northwind" and body["status"] == "pending"
        assert body["connector_id"] == "fakechat"
    finally:
        oauth._FLOWS.pop(flow.state, None)


# ── the connection: disconnect and permission ──────────────────────────────

def test_disconnecting_answers_the_connector(connectors):
    sent = _post("/api/connectors/fakechat/disconnect", {})
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True
    assert body["connector"]["status"] == "disconnected"


def test_the_permission_can_be_downgraded_to_read(connectors):
    sent = _post("/api/connectors/fakechat/permission", {"permission": "read"})
    assert sent[0] == 200
    assert _json(sent)["connector"]["permission"] == "read"


def test_granting_write_needs_a_new_consent(connectors):
    """Downgrading is local; upgrading needs the user to consent again."""
    sent = _post("/api/connectors/fakechat/permission", {"permission": "write"})
    assert sent[0] == 409
    assert _json(sent)["error"] == "reconnect_required"


# ── the pending writes ─────────────────────────────────────────────────────

def test_the_pending_actions_are_listed(connectors):
    sent = _get("/api/connectors/actions")
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True and body["actions"] == []


def test_a_status_the_actions_do_not_have_is_a_400(connectors):
    sent = _get("/api/connectors/actions?status=northwind")
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_status"


def test_the_status_all_lists_every_action(connectors):
    sent = _get("/api/connectors/actions?status=all")
    assert sent[0] == 200
    assert _json(sent)["actions"] == []


def test_an_action_id_that_is_not_a_number_is_a_404(connectors):
    sent = _post("/api/connectors/actions/northwind/confirm", {})
    assert sent[0] == 404
    assert _json(sent)["error"] == "unknown_action_id"


def test_a_rejected_action_id_that_is_not_a_number_is_a_404(connectors):
    sent = _post("/api/connectors/actions/northwind/reject", {})
    assert sent[0] == 404
    assert _json(sent)["error"] == "unknown_action_id"


def test_an_action_that_does_not_exist_is_a_404(connectors):
    sent = _post("/api/connectors/actions/424242/confirm", {})
    assert sent[0] == 404
    assert _json(sent)["error"] == "unknown_action_id"


def _pending_write(connector_id: str = "fakechat") -> dict:
    """A write waiting for the user: the card shows its payload hash."""
    from ops_dashboard import connector_actions as actions
    from ops_dashboard import connector_store as store
    from ops_dashboard import connector_tokens as tokens
    tokens.save_token(connector_id, {"access_token": "tok", "refresh_token": None,
                                     "token_type": "Bearer", "scope": None, "expires_at": None})
    store.upsert_account(connector_id, status="connected", permission="write",
                          granted_scopes=["fake.read", "fake.write"])
    return actions.request_write(connector_id, "post_message",
                                 {"channel": "ops", "text": "ship it"})


def test_a_confirm_with_the_wrong_hash_is_refused(connectors):
    """The card shows the hash of the payload: another one cannot run it."""
    queued = _pending_write()
    sent = _post("/api/connectors/actions/" + str(queued["action_id"]) + "/confirm",
                 {"payload_hash": "0" * 64})
    assert sent[0] == 409
    assert _json(sent)["error"] == "hash_mismatch"


def test_a_pending_write_can_be_rejected(connectors):
    queued = _pending_write()
    sent = _post("/api/connectors/actions/" + str(queued["action_id"]) + "/reject", {})
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True and body["status"] == "rejected"
    # And it is not pending any more.
    pending = _json(_get("/api/connectors/actions"))["actions"]
    assert [a["id"] for a in pending] == []


# ── the expiry and the audit ──────────────────────────────────────────────

def test_the_expiring_credentials_are_listed(connectors):
    sent = _get("/api/connectors/expiring")
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True and body["expiring"] == []


def test_the_audit_is_listed(connectors):
    _post("/api/connectors/fakechat/client", {"client_id": "my-cid"})
    sent = _get("/api/connectors/audit")
    assert sent[0] == 200
    events = [e["event"] for e in _json(sent)["events"]]
    assert "client_saved" in events


def test_the_audit_honours_its_limit(connectors):
    for i in range(3):
        _post("/api/connectors/fakechat/client", {"client_id": "cid-" + str(i)})
    sent = _get("/api/connectors/audit?limit=2")
    assert sent[0] == 200
    assert len(_json(sent)["events"]) == 2


def test_a_limit_that_is_not_a_number_is_the_default(connectors):
    _post("/api/connectors/fakechat/client", {"client_id": "my-cid"})
    sent = _get("/api/connectors/audit?limit=northwind")
    assert sent[0] == 200
    assert len(_json(sent)["events"]) == 1


# ── the bodies ─────────────────────────────────────────────────────────────

def test_a_body_that_is_not_json_is_refused(connectors):
    sent = _call("POST", "/api/connectors/fakechat/client", body=b"not json")
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_json"


def test_a_body_that_is_not_an_object_is_refused(connectors):
    sent = _call("POST", "/api/connectors/fakechat/client", body=b"[1, 2]")
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_json"


def test_a_body_that_is_too_big_is_refused(connectors):
    sent = _call("POST", "/api/connectors/fakechat/client", body=b"x" * (128 * 1024 + 1))
    assert sent[0] == 413
    assert _json(sent)["error"] == "body_too_large"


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

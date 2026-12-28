"""The connectors routes over the wire (task #131).

The Conectores page and its API live in ``ops_dashboard/routes_connectors.py``:
the page, the list of the connectors, the client id (BYOK), the OAuth flow, the
personal token, the flows, the permission, the pending writes, the expiry and
the audit.

Every route of the group is asked here over HTTP — the real handler on an
ephemeral port — with the bodies a request can carry: the good ones, the empty
ones, the broken ones and the names that are not there. Every answer must be a
status of its own (200, 400, 404), never a 500 with the traceback of the
server: the page of the connectors asks these answers on every visit.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``).
"""
from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest
from connectors_fake import fake_spec
from fake_home import fake_home

# The routes of the module, as they are registered on the shared registry.
CONNECTOR_ROUTES = (
    ("GET", "/connectors"), ("GET", "/connectors.css"), ("GET", "/api/connectors"),
    ("POST", "/api/connectors/<connector_id>/client"),
    ("POST", "/api/connectors/<connector_id>/connect"),
    ("POST", "/api/connectors/<connector_id>/connect-token"),
    ("GET", "/api/connectors/flows/<state>"),
    ("POST", "/api/connectors/<connector_id>/disconnect"),
    ("POST", "/api/connectors/<connector_id>/permission"),
    ("GET", "/api/connectors/actions"),
    ("POST", "/api/connectors/actions/<action_id>/confirm"),
    ("POST", "/api/connectors/actions/<action_id>/reject"),
    ("GET", "/api/connectors/expiring"), ("GET", "/api/connectors/audit"),
    ("GET", "/api/connectors/health"),
)

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error", "jinja2.exceptions")

# The connectors of the fixtures: one OAuth (with a BYOK app of its own), one
# that takes a personal token and one that is an MCP server (the last one is
# not in the list of the page).
ALEX = "fakechat"
TOKEN = "faketoken"
MCP = "fakemcp"
NORTHWIND = "northwind"        # the connector that is not there
API = "/api/connectors"


def _req(base: str, path: str, method: str = "GET", *, raw: bytes | None = None,
         headers: dict | None = None):
    """(status, the body, the content type) of a request.

    A 400, a 404 or a 500 is a status and not an exception: the tests are
    about them. ``raw`` is the body of the request as it goes on the wire.
    """
    req = urllib.request.Request(f"{base}{path}", data=raw, method=method)
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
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

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "connectors.db")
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
        return "http://127.0.0.1:" + str(port)

    yield start
    for httpd in servers:
        httpd.shutdown()


@pytest.fixture()
def secrets():
    """The credentials live in memory (a test never writes to the keychain of
    the machine that runs it)."""
    from ops_dashboard import connector_tokens as tokens

    prev = tokens.use_backend(tokens.MemoryBackend())
    yield tokens.backend()
    tokens.use_backend(prev)


@pytest.fixture()
def connectors(secrets):
    """The three connectors of the fixtures, registered for the length of the
    test and gone after it."""
    from ops_dashboard import connector_registry as registry

    oauth_spec = fake_spec(ALEX, default_client_id="alex-app")
    token_spec = registry.ConnectorSpec(id=TOKEN, name="FakeToken", auth="token",
                                        allowed_hosts=("api.fake.test",), token_auth=True)
    mcp_spec = registry.ConnectorSpec(id=MCP, name="FakeMcp", auth="mcp", allowed_hosts=())
    for spec in (oauth_spec, token_spec, mcp_spec):
        registry.register(spec, replace=True)
    try:
        yield oauth_spec, token_spec, mcp_spec
    finally:
        for spec in (oauth_spec, token_spec, mcp_spec):
            registry.unregister(spec.id)


# ── the group is registered, and it is this machine's own ─────────────────

def test_the_connectors_routes_are_registered():
    """The group left the if/elif chain: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = set(router.registered())
    for method, path in CONNECTOR_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_group_is_local_only_and_same_origin(server, connectors):
    """The connectors of the machine are the machine's own: the gate of the
    server answers a request that comes from another machine, and the guard of
    the group refuses a foreign Host (DNS rebinding), a cross-site fetch and a
    form post."""
    from ops_dashboard import routes_connectors as rc

    st, body, _ = _req(server(peer="192.168.50.7"), API)
    assert st == 401 and json.loads(body)["error"] == "authentication required"
    # The guard of the group says so too, when it is the one that answers.
    class _Fake:
        command = "GET"
        headers = dict(Host="127.0.0.1:7777")

        def _is_local(self) -> bool:
            return False

    assert rc.guard_failure(_Fake()) == (403, "local_only")
    st, body, _ = _req(server(), API, headers=dict(Host="evil.example"))
    assert st == 421 and json.loads(body)["error"] == "invalid_host"
    headers = dict()
    headers["Sec-Fetch-Site"] = "cross-site"
    st, body, _ = _req(server(), API, headers=headers)
    assert st == 403
    assert json.loads(body)["error"] in ("forbidden_origin", "cross_site")
    headers = dict()
    headers["Content-Type"] = "text/plain"
    st, body, _ = _req(server(), f"{API}/{ALEX}/client", method="POST", raw=b"client_id=x",
                        headers=headers)
    assert st == 415 and json.loads(body)["error"] == "json_required"


def test_the_page_the_stylesheet_and_the_list(server, connectors):
    st, body, ctype = _req(server(), "/connectors")
    assert st == 200 and "html" in ctype and b"<html" in body.lower()
    st, body, ctype = _req(server(), "/connectors.css")
    assert st == 200 and "css" in ctype and body.strip()
    st, body, ctype = _req(server(), API)
    assert st == 200 and "json" in ctype
    data = json.loads(body)
    assert data["ok"] is True and data["pending"] == 0
    ids = [c["id"] for c in data["connectors"]]
    # The MCP servers are not connectors of this list: they have their own.
    assert ALEX in ids and TOKEN in ids and MCP not in ids


def _pending_write() -> dict:
    """A write waiting for the user: the card shows the hash of its payload."""
    from ops_dashboard import connector_actions as actions
    from ops_dashboard import connector_store as store
    from ops_dashboard import connector_tokens as tokens

    tokens.save_token(ALEX, dict(access_token="alex-token", refresh_token=None,
                                 token_type="Bearer", scope=None, expires_at=None))
    store.upsert_account(ALEX, status="connected", permission="write",
                          granted_scopes=["fake.read", "fake.write"])
    return actions.request_write(ALEX, "post_message", dict(channel="ops", text="ship it"))


def test_a_pending_write_needs_its_hash_and_can_be_rejected(server, connectors):
    """The card shows the hash of the payload: another one cannot run it."""
    queued = _pending_write()
    st, body, _ = _req(server(), f"{API}/actions/{queued['action_id']}/confirm", method="POST",
                       raw=_body(dict(payload_hash="0" * 64)))
    assert st == 409 and json.loads(body)["error"] == "hash_mismatch"
    st, body, _ = _req(server(), f"{API}/actions/{queued['action_id']}/reject", method="POST",
                       raw=b"{}")
    assert st == 200 and json.loads(body)["status"] == "rejected"
    # And it is not pending any more.
    st, body, _ = _req(server(), f"{API}/actions")
    assert json.loads(body)["actions"] == []


def test_a_database_that_cannot_be_read_is_not_a_500(server, connectors, monkeypatch):
    """A local database that cannot be read is an empty list: the page shows
    nothing and keeps working."""
    from ops_dashboard import connector_actions as actions
    from ops_dashboard import connector_store as store

    def _boom(*args, **kwargs):
        raise RuntimeError("the database of northwind cannot be read")

    monkeypatch.setattr(store, "get_account", _boom)
    monkeypatch.setattr(actions, "list_actions", _boom)
    st, body, ctype = _req(server(), API)
    assert st == 200 and "json" in ctype
    data = json.loads(body)
    assert data["ok"] is True and data["pending"] == 0
    assert all(c["status"] == "disconnected" for c in data["connectors"])
    # The panel of the pending writes is empty too.
    st, body, _ = _req(server(), f"{API}/actions")
    assert st == 200 and json.loads(body)["actions"] == []


def test_a_failure_nobody_expected_is_not_a_500(server, connectors, monkeypatch):
    """A dependency that breaks answers with a status of its own: the reason
    stays in the log of the server, not in the body of the answer."""
    from ops_dashboard import connector_oauth as oauth

    def _boom(*args, **kwargs):
        raise RuntimeError("the provider of northwind answered with nonsense")

    monkeypatch.setattr(oauth, "start", _boom)
    st, body, ctype = _req(server(), f"{API}/{ALEX}/connect", method="POST", raw=b"{}")
    assert st == 503 and "json" in ctype
    assert json.loads(body)["error"] == "unavailable"
    assert "northwind" not in body.decode("utf-8")


# ── the sweep: every route of the group, with every body ──────────────────

def _case(label, method, path, raw=None, status=200, error=None):
    """One case of the sweep: what is asked, and what it must answer."""
    return (label, method, path, raw, status, error)


# Every route of the group with the bodies a request can carry: the good ones,
# the empty ones, the broken ones and the names that are not there. The answer
# of each of them is a status of its own, never the traceback of the server.
SWEEP = (
    _case("the page", "GET", "/connectors"),
    _case("the stylesheet", "GET", "/connectors.css"),
    _case("the list", "GET", API),
    _case("the pending writes", "GET", f"{API}/actions"),
    _case("every action", "GET", f"{API}/actions?status=all"),
    _case("a status they do not have", "GET", f"{API}/actions?status=northwind", status=400, error="bad_status"),
    _case("the expiring ones", "GET", f"{API}/expiring"),
    _case("the audit", "GET", f"{API}/audit"),
    _case("a limit that is not a number", "GET", f"{API}/audit?limit=northwind"),
    _case("a flow that is not there", "GET", f"{API}/flows/northwind", status=404, error="unknown_state"),
    _case("the client id", "POST", f"{API}/{ALEX}/client", _body(dict(client_id="alex-cid"))),
    _case("the client id cleared", "POST", f"{API}/{ALEX}/client", _body(dict(client_id=""))),
    _case("a connector that is not there", "POST", f"{API}/{NORTHWIND}/client", b"{}", status=404, error="unknown_connector"),
    _case("a body that is not json", "POST", f"{API}/{ALEX}/client", b"{not json", status=400, error="bad_json"),
    _case("a body that is not an object", "POST", f"{API}/{ALEX}/client", b"[1, 2]", status=400,
          error="body must be a JSON object"),
    _case("an empty body", "POST", f"{API}/{ALEX}/client", b"{}", status=400, error="bad_client_id"),
    _case("a client id that is not printable", "POST", f"{API}/{ALEX}/client",
          _body(dict(client_id="a b")), status=400, error="bad_client_id"),
    _case("the connect", "POST", f"{API}/{ALEX}/connect", _body(dict(permission="read"))),
    _case("a permission they do not know", "POST", f"{API}/{ALEX}/connect",
          _body(dict(permission="admin")), status=400, error="bad_permission"),
    _case("the connect of a stranger", "POST", f"{API}/{NORTHWIND}/connect", b"{}", status=404, error="unknown_connector"),
    _case("the connect of a token connector", "POST", f"{API}/{TOKEN}/connect", b"{}", status=400, error="token_connector"),
    _case("the connect with a token", "POST", f"{API}/{ALEX}/connect-token", b"{}", status=400, error="bad_token"),
    _case("a token with spaces", "POST", f"{API}/{ALEX}/connect-token",
          _body(dict(token="a b")), status=400, error="bad_token"),
    _case("a connector without a token", "POST", f"{API}/{ALEX}/connect-token",
          _body(dict(token="alex-token")), status=400, error="token_not_supported"),
    _case("the connect of a stranger", "POST", f"{API}/{NORTHWIND}/connect-token",
          _body(dict(token="alex-token")), status=404, error="unknown_connector"),
    _case("the disconnect", "POST", f"{API}/{ALEX}/disconnect", b"{}"),
    _case("the disconnect of a stranger", "POST", f"{API}/{NORTHWIND}/disconnect", b"{}", status=404, error="unknown_connector"),
    _case("the permission", "POST", f"{API}/{ALEX}/permission", _body(dict(permission="read"))),
    _case("a grant of write needs a consent", "POST", f"{API}/{ALEX}/permission",
          _body(dict(permission="write")), status=409, error="reconnect_required"),
    _case("an id that is not a number", "POST", f"{API}/actions/northwind/confirm", b"{}", status=404, error="unknown_action_id"),
    _case("an action that is not there", "POST", f"{API}/actions/424242/confirm", b"{}", status=404, error="unknown_action_id"),
    _case("an id too big to be a row", "POST", f"{API}/actions/99999999999999999999/confirm",
          b"{}", status=404, error="unknown_action_id"),
    _case("an id that is not a number", "POST", f"{API}/actions/northwind/reject", b"{}", status=404, error="unknown_action_id"),
    _case("an action that is not there", "POST", f"{API}/actions/424242/reject", b"{}", status=404, error="unknown_action_id"),
    _case("a delete", "DELETE", f"{API}/{ALEX}", status=404, error="not_found"),
    _case("a put", "PUT", f"{API}/{ALEX}/client", b"{}", status=404, error="not_found"),
    _case("a patch", "PATCH", f"{API}/{ALEX}", b"{}", status=404, error="not_found"),
)



@pytest.mark.parametrize("label,method,path,raw,status,error", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_route_of_the_group_answers_with_a_server_error(server, connectors,
                                                            label, method, path, raw, status, error):
    """Every route of the group answers with a status and never with the
    traceback of the server: a 500 in the group is a broken page of the
    connectors, and the panel asks for these answers on every visit."""
    st, body, ctype = _req(server(), path, method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st == status, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert st < 500
    assert not any(m in text for m in _ERROR_MARKERS), f"{method} {path} ({label}) leaked a traceback"
    assert ctype is not None, f"{method} {path} ({label}) answered without a content type"
    if path.startswith(API):
        assert "json" in ctype, f"{method} {path} ({label}) answered {ctype}"
        data = json.loads(text)
        assert data is not None, f"{method} {path} ({label}) answered {text[:300]}"
        if error is not None:
            assert data["error"] == error, f"{method} {path} ({label}) answered {text[:300]}"

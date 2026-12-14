"""The connectors and MCP APIs never answer with a 500 (task #256).

Two groups of paths are asked here over HTTP — the real handler on an
ephemeral port — with the bodies a request can carry:

* ``/api/connectors/*`` — the page of the Conectores: the connectors, their
  client id, their consent, their personal token, the catalogue of MCP
  servers, the servers of the MCP section and the pending writes;
* ``/api/mcp/servers*`` — the old MCP API the dashboard still drives.

Every answer must be a status of its own (200, 400, 404, 409) and a JSON
body: a body that is not JSON, a body that is not an object, a field that is
of the wrong kind, a field that is missing, a slug that is not there and an
id that cannot exist are all **4xx of their own**. A failure nobody expected
is a clean answer too: the reason stays in the log of the server and the
traceback never leaves the machine.

The two groups do not answer with the same shape, and that is on purpose:
the old API keeps the shape the dashboard has always read (its answers are
pinned by the tests of the old chain), while the API of the Conectores page
answers ``{"ok": false, "error": ..., "message": ...}``.

The people in the fixtures are fictional on purpose (``fakechat``,
``northwind``) and the tokens are words, not keys: nothing here looks like
a credential of a real provider.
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

API = "/api/connectors"
OLD = "/api/mcp/servers"
SECTION = "/api/connectors/mcp"

ALEX = "fakechat"           # the OAuth connector of the fixtures
TOKEN = "faketoken"         # the connector that takes a personal token
GITHUB = "github"           # a token connector of the kit (its own connections)
NORTHWIND = "northwind"     # the slug that is not there
SERVER = "fake-server"      # the MCP server of the fixtures

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error", "jinja2.exceptions")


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
    database, its own home and its own secrets."""
    from ops_dashboard import db as _db
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "hardening.db")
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
        threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                         daemon=True).start()
        return "http://127.0.0.1:" + str(port)

    yield start
    for httpd in servers:
        httpd.shutdown()


@pytest.fixture()
def secrets():
    """The secrets live in memory (a test never writes to the keychain of the
    machine that runs it)."""
    from ops_dashboard import connector_tokens as tokens

    prev = tokens.use_backend(tokens.MemoryBackend())
    yield tokens.backend()
    tokens.use_backend(prev)


@pytest.fixture()
def connectors(secrets):
    """The connectors of the fixtures, registered for the length of the test
    and gone after it."""
    from ops_dashboard import connector_registry as registry

    oauth_spec = fake_spec(ALEX, default_client_id="alex-app")
    token_spec = registry.ConnectorSpec(id=TOKEN, name="FakeToken", auth="token",
                                        allowed_hosts=("api.fake.test",), token_auth=True)
    for spec in (oauth_spec, token_spec):
        registry.register(spec, replace=True)
    try:
        yield oauth_spec, token_spec
    finally:
        for spec in (oauth_spec, token_spec):
            registry.unregister(spec.id)


# A body that is not JSON at all: the request layer and the route each say
# what they need of it, and neither of them breaks.
BROKEN_JSON = b"{" + b"not json"


# ── the sweep: every endpoint of the two groups, with the bodies a request
# can carry. The answer of each of them is a 4xx of its own, never a 500.

def _case(label, method, path, raw=None, status=200, error=None):
    """One case of the sweep: what is asked, and what it must answer."""
    return (label, method, path, raw, status, error)


SWEEP = (
    # ── the catalogue of MCP servers ──
    _case("the install of a broken body", "POST", f"{API}/mcp-catalog/install", BROKEN_JSON,
          400, "bad_json"),
    _case("the install of a body that is not an object", "POST", f"{API}/mcp-catalog/install",
          b"[1, 2]", 400, "body must be a JSON object"),
    _case("the install without an id", "POST", f"{API}/mcp-catalog/install", b"{}", 400, "missing_id"),
    _case("the install of an empty id", "POST", f"{API}/mcp-catalog/install",
          _body(dict(id="   ")), 400, "missing_id"),
    _case("the install of an id that is not text", "POST", f"{API}/mcp-catalog/install",
          _body(dict(id=5)), 400, "bad_id"),
    _case("the install of an id that is a list", "POST", f"{API}/mcp-catalog/install",
          _body(dict(id=["postgres"])), 400, "bad_id"),
    _case("the install of an id that is null", "POST", f"{API}/mcp-catalog/install",
          _body(dict(id=None)), 400, "missing_id"),
    _case("the install of a server that is not there", "POST", f"{API}/mcp-catalog/install",
          _body(dict(id=NORTHWIND)), 404, "unknown_catalog_id"),
    _case("the uninstall without an id", "POST", f"{API}/mcp-catalog/uninstall", b"{}", 400, "missing_id"),
    _case("the uninstall of an id that is not text", "POST", f"{API}/mcp-catalog/uninstall",
          _body(dict(id=5)), 400, "bad_id"),
    _case("the uninstall of a server that is not there", "POST", f"{API}/mcp-catalog/uninstall",
          _body(dict(id=NORTHWIND)), 404, "unknown_catalog_id"),
    _case("the catalogue", "GET", f"{API}/mcp-catalog"),

    # ── the connectors themselves ──
    _case("a connector that is not there", "POST", f"{API}/{NORTHWIND}/client", b"{}", 404,
          "unknown_connector"),
    _case("a connector that is not there (connect)", "POST", f"{API}/{NORTHWIND}/connect", b"{}",
          404, "unknown_connector"),
    _case("a connector that is not there (connect-token)", "POST",
          f"{API}/{NORTHWIND}/connect-token", b"{}", 404, "unknown_connector"),
    _case("a connector that is not there (disconnect)", "POST", f"{API}/{NORTHWIND}/disconnect",
          b"{}", 404, "unknown_connector"),
    _case("a connector that is not there (permission)", "POST", f"{API}/{NORTHWIND}/permission",
          b"{}", 404, "unknown_connector"),
    _case("a client id that is not text", "POST", f"{API}/{ALEX}/client", _body(dict(client_id=5)),
          400, "bad_client_id"),
    _case("a client id that is a list", "POST", f"{API}/{ALEX}/client",
          _body(dict(client_id=["alex"])), 400, "bad_client_id"),
    _case("a client secret that is not text", "POST", f"{API}/{ALEX}/client",
          _body(dict(client_id="alex-cid", client_secret=5)), 400, "bad_client_secret"),
    _case("a permission that is not text", "POST", f"{API}/{ALEX}/connect",
          _body(dict(permission=5)), 400, "bad_permission"),
    _case("a permission that is a list", "POST", f"{API}/{ALEX}/connect",
          _body(dict(permission=["read"])), 400, "bad_permission"),
    _case("a token that is not text", "POST", f"{API}/{ALEX}/connect-token",
          _body(dict(token=5)), 400, "bad_token"),
    _case("a token that is an object", "POST", f"{API}/{ALEX}/connect-token",
          _body(dict(token=dict(a=1))), 400, "bad_token"),
    _case("a flow that is not there", "GET", f"{API}/flows/{NORTHWIND}", None, 404, "unknown_state"),
    _case("a status they do not have", "GET", f"{API}/actions?status={NORTHWIND}", None, 400,
          "bad_status"),
    _case("an id that is not a number", "POST", f"{API}/actions/{NORTHWIND}/confirm", b"{}",
          404, "unknown_action_id"),
    _case("an id that is not a number (reject)", "POST", f"{API}/actions/{NORTHWIND}/reject",
          b"{}", 404, "unknown_action_id"),
    _case("an id too big to be a row", "POST", f"{API}/actions/99999999999999999999/confirm",
          b"{}", 404, "unknown_action_id"),
    _case("a hash that is not text", "POST", f"{API}/actions/1/confirm",
          _body(dict(payload_hash=dict(a=1))), 400, "bad_payload_hash"),

    # ── the token connectors ──
    _case("a token connector that is not there", "POST", f"{API}/token/{NORTHWIND}/token", b"{}",
          404, "unknown_connector"),
    _case("a token connector that is not there (sync)", "POST", f"{API}/token/{NORTHWIND}/sync",
          b"{}", 404, "unknown_connector"),
    _case("a token connector that is not there (config)", "POST", f"{API}/token/{NORTHWIND}/config",
          b"{}", 404, "unknown_connector"),
    _case("a token connector that is not there (forget)", "POST", f"{API}/token/{NORTHWIND}/forget",
          b"{}", 404, "unknown_connector"),
    _case("a token that is not text", "POST", f"{API}/token/{GITHUB}/token", _body(dict(token=5)),
          400, "bad_token"),
    _case("a token connector without a token", "POST", f"{API}/token/{TOKEN}/token", b"{}", 400,
          "token_required"),
    _case("a connection that is not a number", "POST", f"{API}/token/{GITHUB}/token",
          _body(dict(connection_id="one")), 400, "bad_connection"),
    _case("a connection that is a bool", "POST", f"{API}/token/{GITHUB}/token",
          _body(dict(connection_id=True)), 400, "bad_connection"),
    _case("a connection too big to be a row", "POST", f"{API}/token/{GITHUB}/token",
          _body(dict(connection_id=99999999999999999999)), 400, "bad_connection"),
    _case("a config that is not an object", "POST", f"{API}/token/{GITHUB}/config",
          _body(dict(config="not-an-object")), 400, "bad_config"),
    _case("a config that is a list", "POST", f"{API}/token/{GITHUB}/config",
          _body(dict(config=["not-an-object"])), 400, "bad_config"),
    _case("a permission that is not text (token)", "POST", f"{API}/token/{GITHUB}/permission",
          _body(dict(permission=5)), 400, "bad_permission"),

    # ── the MCP section of the page ──
    _case("a server without a name", "POST", f"{SECTION}/servers", b"{}", 400, "bad_name"),
    _case("a name that is not text", "POST", f"{SECTION}/servers", _body(dict(name=5)), 400,
          "bad_name"),
    _case("a name that is a list", "POST", f"{SECTION}/servers", _body(dict(name=["fake"])), 400,
          "bad_name"),
    _case("a transport that is not text", "POST", f"{SECTION}/servers",
          _body(dict(name=SERVER, transport=5)), 400, "bad_transport"),
    _case("a transport they do not know", "POST", f"{SECTION}/servers",
          _body(dict(name=SERVER, transport="carrier-pigeon")), 400, "bad_transport"),
    _case("an address that is not text", "POST", f"{SECTION}/servers",
          _body(dict(name=SERVER, transport="http", url=5)), 400, "bad_url"),
    _case("an environment that is not an object", "POST", f"{SECTION}/servers",
          _body(dict(name=SERVER, transport="stdio", env="not-an-object")), 400, "bad_env"),
    _case("a secret environment that is not an object", "POST", f"{SECTION}/servers",
          _body(dict(name=SERVER, transport="stdio", secret_env=["not-an-object"])), 400,
          "bad_env"),
    _case("a token that is not text (mcp)", "POST", f"{SECTION}/servers",
          _body(dict(name=SERVER, transport="stdio", token=5)), 400, "bad_token"),
    _case("a server that is not there (refresh)", "POST", f"{SECTION}/servers/{NORTHWIND}/refresh",
          b"{}", 404, "unknown_server"),
    _case("a server that is not there (remove)", "POST", f"{SECTION}/servers/{NORTHWIND}/remove",
          b"{}", 404, "unknown_server"),
    _case("a permission that is not text (mcp)", "POST",
          f"{SECTION}/servers/{NORTHWIND}/permission", _body(dict(permission=5)), 400, "bad_permission"),
    _case("a mode that is not text", "POST", f"{SECTION}/servers/{NORTHWIND}/tools/tool/mode",
          _body(dict(mode=5)), 400, "bad_mode"),
    _case("arguments that are not an object", "POST",
          f"{SECTION}/servers/{NORTHWIND}/tools/tool/call", _body(dict(arguments=[])), 400,
          "bad_arguments"),

    # ── the old API of the MCP servers (it keeps the shape of the old chain) ──
    _case("the old create without a name", "POST", OLD, b"{}", 400,
          "name required, transport in {stdio,http,sse}"),
    _case("the old create of a body that is not an object", "POST", OLD, b"[1, 2]", 400,
          "body must be a JSON object"),
    _case("the old create with a command that is not a list", "POST", OLD,
          _body(dict(name=SERVER, transport="stdio", command=dict(a=1))), 400,
          "command must be a list of strings"),
    _case("the old create with an address that is not text", "POST", OLD,
          _body(dict(name=SERVER, transport="stdio", url=5)), 400, "url must be a string"),
    _case("the old create with an environment that is not an object", "POST", OLD,
          _body(dict(name=SERVER, transport="stdio", env="not-an-object")), 400,
          "env must be an object"),
    _case("the old update with a transport they do not know", "PUT", f"{OLD}/{SERVER}",
          _body(dict(transport="carrier-pigeon")), 400, "transport in {stdio,http,sse}"),
    _case("the old update with an address that is not text", "PUT", f"{OLD}/{SERVER}",
          _body(dict(url=5)), 400, "url must be a string"),
    _case("the old server that is not there", "GET", f"{OLD}/{NORTHWIND}", None, 404, "not found"),
    _case("the old discovery of a server that is not there", "POST", f"{OLD}/{NORTHWIND}/discover",
          b"{}", 404, "not found"),
    _case("the old delete of a server that is not there", "DELETE", f"{OLD}/{NORTHWIND}", None,
          404, "not found"),
)


def _is_legacy(path: str) -> bool:
    """The old API keeps the shape the dashboard has always read."""
    return path.startswith(OLD)


@pytest.mark.parametrize("label,method,path,raw,status,error", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_endpoint_of_the_groups_answers_with_a_server_error(server, connectors,
                                                               label, method, path, raw, status, error):
    """Every endpoint of the two groups answers with a status of its own and
    never with the traceback of the server: a 500 in the group is a broken
    page, and the panel asks these answers on every visit."""
    st, body, ctype = _req(server(), path, method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st == status, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert st < 500, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert not any(m in text for m in _ERROR_MARKERS), f"{method} {path} ({label}) leaked a traceback"
    assert ctype is not None and "json" in ctype, f"{method} {path} ({label}) answered {ctype}"
    data = json.loads(text)
    assert data is not None, f"{method} {path} ({label}) answered {text[:300]}"
    if error is not None:
        assert data.get("error") == error, f"{method} {path} ({label}) answered {text[:300]}"
    if not _is_legacy(path) and status >= 400:
        # The API of the Conectores page says that it did not work.
        assert data.get("ok") is False, f"{method} {path} ({label}) answered {text[:300]}"
        assert isinstance(data.get("error"), str), f"{method} {path} ({label}) answered {text[:300]}"


# ── every endpoint of the groups, with a body that is broken ──────────────

# The paths that take a body. Every one of them is asked with a body that is
# not JSON, with a body that is not an object and with an empty body: the
# answer is a 400 of its own, never a 500.
POST_PATHS = (
    f"{API}/mcp-catalog/install",
    f"{API}/mcp-catalog/uninstall",
    f"{API}/{ALEX}/client",
    f"{API}/{ALEX}/connect",
    f"{API}/{ALEX}/connect-token",
    f"{API}/{ALEX}/disconnect",
    f"{API}/{ALEX}/permission",
    f"{API}/actions/1/confirm",
    f"{API}/actions/1/reject",
    f"{API}/token/{GITHUB}/token",
    f"{API}/token/{GITHUB}/permission",
    f"{API}/token/{GITHUB}/config",
    f"{API}/token/{GITHUB}/sync",
    f"{API}/token/{GITHUB}/forget",
    f"{SECTION}/servers",
    f"{SECTION}/servers/{NORTHWIND}/refresh",
    f"{SECTION}/servers/{NORTHWIND}/permission",
    f"{SECTION}/servers/{NORTHWIND}/tools/tool/mode",
    f"{SECTION}/servers/{NORTHWIND}/tools/tool/call",
    f"{SECTION}/servers/{NORTHWIND}/remove",
    OLD,
)


@pytest.mark.parametrize("path", POST_PATHS)
@pytest.mark.parametrize("raw", (BROKEN_JSON, b"[1, 2]", b'"a string"', b"null", b"7"))
def test_a_broken_body_is_a_400_and_never_a_500(server, connectors, path, raw):
    """A body that is broken or of another kind is a 400 of its own: the
    request layer refuses what is not an object, and the route refuses what
    it cannot read."""
    st, body, ctype = _req(server(), path, method="POST", raw=raw)
    text = body.decode("utf-8", "replace")
    assert st == 400, f"POST {path} with {raw!r} answered {st}: {text[:300]}"
    assert not any(m in text for m in _ERROR_MARKERS), f"POST {path} leaked a traceback"
    assert ctype is not None and "json" in ctype, f"POST {path} answered {ctype}"
    data = json.loads(text)
    assert isinstance(data, dict) and data.get("error"), f"POST {path} answered {text[:300]}"


@pytest.mark.parametrize("path", POST_PATHS)
def test_an_empty_body_is_never_a_500(server, connectors, path):
    """An empty body is a body the route can read: the answer is the status
    of the route (200, 400, 404, 409), never a 500."""
    st, body, ctype = _req(server(), path, method="POST", raw=b"{}")
    text = body.decode("utf-8", "replace")
    assert st < 500, f"POST {path} answered {st}: {text[:300]}"
    assert not any(m in text for m in _ERROR_MARKERS), f"POST {path} leaked a traceback"
    assert ctype is not None and "json" in ctype, f"POST {path} answered {ctype}"
    assert isinstance(json.loads(text), dict)


# ── the edges: what the routes refuse on their own ───────────────────────

def test_an_address_that_is_not_text_is_a_400_not_a_failure(server, connectors):
    """The address of an MCP server is text: a number there used to break the
    parser of the URLs, and the answer was a 503 of the whole group."""
    st, body, ctype = _req(server(), f"{SECTION}/servers", method="POST",
                           raw=_body(dict(name=SERVER, transport="http", url=5)))
    text = body.decode("utf-8", "replace")
    assert st == 400, text[:300]
    assert json.loads(text)["error"] == "bad_url"
    assert json.loads(text)["ok"] is False


def test_a_connection_that_the_database_cannot_hold_is_a_400(server, connectors):
    """A number too big for SQLite cannot name a connection: the overflow of
    the driver is not a failure of the server."""
    st, body, ctype = _req(server(), f"{API}/token/{GITHUB}/token", method="POST",
                           raw=_body(dict(connection_id=99999999999999999999)))
    text = body.decode("utf-8", "replace")
    assert st == 400, text[:300]
    assert json.loads(text)["error"] == "bad_connection"


def test_a_group_that_is_not_there_is_a_404(server, connectors):
    """A group of connectors that does not exist is a 404 of its own."""
    st, body, ctype = _req(server(), f"{API}-client-group/{NORTHWIND}", method="POST", raw=b"{}")
    text = body.decode("utf-8", "replace")
    assert st == 404, text[:300]
    assert json.loads(text)["error"] == "unknown_group"


def test_the_connector_that_shares_its_client_needs_to_be_named(server, connectors):
    """Without the connector that shares its client, the body says nothing."""
    st, body, ctype = _req(server(), f"{API}-client-group/google", method="POST", raw=b"{}")
    text = body.decode("utf-8", "replace")
    assert st == 400, text[:300]
    assert json.loads(text)["error"] == "missing_from"


def test_a_failure_nobody_expected_is_not_a_500(server, connectors, monkeypatch):
    """A dependency that breaks answers with a status of its own: the reason
    stays in the log of the server, not in the body of the answer."""
    from ops_dashboard import mcp_hub as hub

    def _boom(*args, **kwargs):
        raise RuntimeError("the provider of northwind answered with nonsense")

    monkeypatch.setattr(hub, "save_server", _boom)
    st, body, ctype = _req(server(), f"{SECTION}/servers", method="POST",
                           raw=_body(dict(name=SERVER, transport="stdio", command=["fake"])))
    text = body.decode("utf-8", "replace")
    assert st == 503, text[:300]
    assert "json" in (ctype or "")
    assert json.loads(text)["ok"] is False
    assert "northwind" not in text
    assert not any(m in text for m in _ERROR_MARKERS)


def test_the_old_api_keeps_its_shape(server, connectors):
    """The old MCP API answers with the shape the dashboard reads: the error
    is there, and the flag that says it did not work is not (the old chain
    never had one, and its clients never looked for it)."""
    st, body, ctype = _req(server(), OLD, method="POST", raw=b"{}")
    text = body.decode("utf-8", "replace")
    assert st == 400 and "json" in (ctype or "")
    data = json.loads(text)
    assert "error" in data and "ok" not in data


def test_the_groups_answer_with_json_even_when_the_method_is_wrong(server, connectors):
    """A method the group does not serve is a 404 in JSON, not a page of
    text: the page of the connectors asks these answers with fetch()."""
    for method, path in (("PUT", f"{API}/{ALEX}/client"), ("DELETE", f"{API}/{ALEX}"),
                         ("PATCH", f"{API}/{ALEX}")):
        st, body, ctype = _req(server(), path, method=method, raw=b"{}")
        text = body.decode("utf-8", "replace")
        assert st == 404, f"{method} {path} answered {st}: {text[:200]}"
        assert "json" in (ctype or ""), f"{method} {path} answered {ctype}"
        assert json.loads(text)["ok"] is False

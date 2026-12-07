"""The settings of the app, over HTTP (task #123).

``/api/connections`` and the routes around it live in
``ops_dashboard/routes_settings.py``: the connections the app holds (its own
configuration of an outside service), the catalog of the providers they come
from and the credentials that go with them.

This file drives the real ``DashboardHandler`` over a real socket (the
ephemeral in-process server of the fixture) and pins what the group must
never do:

* it never answers with a 500: every route, with every method and with the
  bodies a request can carry (the good ones, the empty ones, the broken
  ones, the ones that are not an object at all and the ones of a connection
  that does not exist) answers with a status and never with the traceback of
  the server;
* it never answers with a secret in the clear: the values of the credentials
  stay in the vault of the machine, and every answer of the group says at
  most which keys a connection holds;
* it keeps its gate: the group is not public — from another machine a read
  and a write both need a session.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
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

pytest.importorskip("cryptography")

# The routes of the module, as they are registered on the shared registry.
SETTINGS_ROUTES = (
    # the catalog of the providers
    ("GET", "/api/connections/catalog"),
    # the connections
    ("GET", "/api/connections"),
    ("POST", "/api/connections"),
    ("PUT", "/api/connections"),
    ("GET", "/api/connections/<conn_id>"),
    ("PUT", "/api/connections/<conn_id>"),
    ("DELETE", "/api/connections/<conn_id>"),
    # the check of a connection and its tools
    ("GET", "/api/connections/<conn_id>/test"),
    ("POST", "/api/connections/<conn_id>/test"),
    ("GET", "/api/connections/<conn_id>/tools"),
    # the tails: a tail the group does not know is refused, never a crash
    ("GET", "/api/connections/<rest...>"),
    ("POST", "/api/connections/<rest...>"),
    ("PUT", "/api/connections/<rest...>"),
    ("DELETE", "/api/connections/<rest...>"),
)

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = (
    "Traceback (most recent call last)",
    "internal server error",
    "TemplateNotFound",
    "jinja2.exceptions",
)

# The secret of the fixtures. It is fake on purpose, and it must never come
# back in the clear.
NORTHWIND_TOKEN = "northwind-token-never-real"


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture()
def db(tmp_path, monkeypatch):
    """A throwaway database with the connections table.

    The Fernet key that protects the credentials stays in the throwaway
    directory too: a test never touches the real keychain or the real home.
    """
    import ops_dashboard.db_connections as _conn
    from ops_dashboard import db as _db

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "settings.db")
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(_conn.Path, "home", staticmethod(lambda: home))
    _db.init_db()
    return _db


@pytest.fixture()
def connection(db):
    """A connection of Alex: the GitHub account of the northwind team."""
    return db.add_connection("github", "northwind", {"token": NORTHWIND_TOKEN},
                             config={"org": "northwind"})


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
        # A short poll interval: the server of a test is stopped at the end
        # of it, and the wait of the stop is the wait of the poll.
        threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02},
                         daemon=True).start()
        return f"http://127.0.0.1:{port}"

    yield start
    for httpd in servers:
        httpd.shutdown()


def _req(base: str, path: str, method: str = "GET", body: dict | None = None, *,
         raw: bytes | None = None):
    """(status, the body, the content type) of a request.

    A 400 or a 500 is a status and not an exception: the tests are about
    them. ``raw`` is the body of the request as it goes on the wire, for the
    bodies that are not JSON at all.
    """
    data = raw
    if data is None and body is not None:
        data = json.dumps(body).encode()
    req = urllib.request.Request(f"{base}{path}", data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _json(body: bytes):
    return json.loads(body or b"{}")


def _looks_like_a_server_error(text: str) -> bool:
    """True when the body of the answer carries the traceback of the server."""
    return any(marker in text for marker in _ERROR_MARKERS)


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_settings_routes_are_registered():
    """The group left the if/elif chain: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = set(router.registered())
    for method, path in SETTINGS_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_settings_group_back():
    """The point of the move: server.py does not answer the group any more."""
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    for gone in ('path == "/api/connections"',
                 'path == "/api/connections/catalog"',
                 'path.startswith("/api/connections/")',
                 "def _connections(",
                 "def _connection_action(",
                 "def _connection_test(",
                 "def _connection_tools("):
        assert gone not in src, gone


# ── the same security: the group is not public ────────────────────────────

def test_the_group_is_not_public(server, db):
    """The group keeps the gate of the server.

    A read from another machine needs a session, and a write needs one too
    (with the CSRF token on top of it). The connections hold the credentials
    of the app: they are nobody else's business.
    """
    base = server(peer="192.168.50.7")
    for path in ("/api/connections", "/api/connections/catalog",
                 "/api/connections/1", "/api/connections/1/tools"):
        st, body, ctype = _req(base, path)
        assert st == 401, (path, st)
        assert ctype == "application/json", (path, ctype)
    for method, path in (("POST", "/api/connections"), ("PUT", "/api/connections/1"),
                         ("PATCH", "/api/connections/1"), ("DELETE", "/api/connections/1")):
        st, body, ctype = _req(base, path, method=method, body={})
        assert st == 401, (method, path, st)
        assert ctype == "application/json", (method, path, ctype)


def test_the_group_answers_the_machine_itself(server, db, connection):
    """From the machine itself there is nothing to ask for."""
    base = server()
    for path in ("/api/connections", "/api/connections/catalog",
                 f"/api/connections/{connection}", f"/api/connections/{connection}/tools"):
        st, _, _ = _req(base, path)
        assert st == 200, (path, st)


# ── the catalog of the providers ─────────────────────────────────────────

def test_the_catalog_answers_with_the_providers(server, db):
    st, body, ctype = _req(server(), "/api/connections/catalog")
    assert st == 200
    assert ctype == "application/json"
    providers = _json(body)
    ids = [p["id"] for p in providers]
    assert "github" in ids
    for provider in providers:
        assert provider["name"]
        assert isinstance(provider["fields"], list)


def test_the_catalog_is_the_same_every_time(server, db):
    """The catalog is static: it does not change with what is stored."""
    base = server()
    first = _req(base, "/api/connections/catalog")[1]
    second = _req(base, "/api/connections/catalog")[1]
    assert first == second


# ── the list of the connections ──────────────────────────────────────────

def test_the_list_is_empty_when_there_is_nothing(server, db):
    st, body, ctype = _req(server(), "/api/connections")
    assert st == 200
    assert ctype == "application/json"
    assert _json(body) == {"rows": []}


def test_the_list_shows_the_connection_without_its_value(server, db, connection):
    """The list says which keys a connection holds, never what they are."""
    st, body, _ = _req(server(), "/api/connections")
    assert st == 200
    rows = _json(body)["rows"]
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == connection
    assert row["provider"] == "github"
    assert row["name"] == "northwind"
    assert row["enabled"] is True
    assert row["encrypted"] is True
    assert NORTHWIND_TOKEN not in body.decode()


def test_the_list_can_be_filtered_by_provider(server, db, connection):
    db.add_connection("notion", "northwind-notes", {"token": NORTHWIND_TOKEN})
    base = server()
    st, body, _ = _req(base, "/api/connections?provider=github")
    assert [r["provider"] for r in _json(body)["rows"]] == ["github"]
    st, body, _ = _req(base, "/api/connections?provider=notion")
    assert [r["provider"] for r in _json(body)["rows"]] == ["notion"]
    st, body, _ = _req(base, "/api/connections")
    assert len(_json(body)["rows"]) == 2


# ── adding a connection ──────────────────────────────────────────────────

def test_a_connection_without_a_provider_or_a_name_is_refused(server, db):
    base = server()
    st, body, _ = _req(base, "/api/connections", method="POST", body={"name": "northwind"})
    assert st == 400
    assert _json(body)["error"] == "provider and name required"
    st, body, _ = _req(base, "/api/connections", method="POST", body={"provider": "github"})
    assert st == 400
    assert _json(body)["error"] == "provider and name required"


def test_the_credentials_must_be_an_object(server, db):
    st, body, _ = _req(server(), "/api/connections", method="POST",
                       body={"provider": "github", "name": "northwind",
                             "credentials": "not-an-object"})
    assert st == 400
    assert _json(body)["error"] == "credentials must be object"


def test_a_connection_is_added(server, db):
    st, body, ctype = _req(server(), "/api/connections", method="POST",
                           body={"provider": "github", "name": "northwind",
                                 "credentials": {"token": NORTHWIND_TOKEN},
                                 "config": {"org": "northwind"}})
    assert st == 200
    assert ctype == "application/json"
    answer = _json(body)
    assert answer["ok"] is True
    row = db.get_connection_by_id(answer["id"])
    assert row["provider"] == "github"
    assert row["name"] == "northwind"
    assert row["credentials"] == {"token": NORTHWIND_TOKEN}
    assert row["config"] == {"org": "northwind"}


def test_the_credentials_are_encrypted_at_rest(server, db, connection):
    """The secret is never written in the clear next to the database."""
    with db.get_connection() as conn:
        raw = conn.execute("SELECT credentials FROM connections WHERE id = ?",
                           (connection,)).fetchone()[0]
    assert raw.startswith("enc:")
    assert NORTHWIND_TOKEN not in raw


# ── one connection ───────────────────────────────────────────────────────

def test_one_connection_answers_with_its_keys_and_never_with_its_values(server, db, connection):
    """The answer says which keys the connection holds, never what they are.

    A secret that comes back in the clear is a secret in every log of every
    proxy between the machine and the browser.
    """
    st, body, ctype = _req(server(), f"/api/connections/{connection}")
    assert st == 200
    assert ctype == "application/json"
    answer = _json(body)
    assert answer["name"] == "northwind"
    assert answer["provider"] == "github"
    assert answer["credential_keys"] == ["token"]
    assert "credentials" not in answer
    assert NORTHWIND_TOKEN not in body.decode()


def test_a_connection_that_does_not_exist_is_not_found(server, db):
    st, body, _ = _req(server(), "/api/connections/4242")
    assert st == 404
    assert _json(body)["error"] == "not found"


def test_an_id_that_is_not_a_number_is_refused(server, db):
    st, body, _ = _req(server(), "/api/connections/northwind")
    assert st == 400
    assert _json(body)["error"] == "bad id"


def test_an_id_that_is_too_big_for_the_database_is_refused(server, db):
    """A number too big for an id is a bad id, not a crash of the server."""
    base = server()
    for method in ("GET", "PUT", "DELETE", "POST"):
        st, body, ctype = _req(base, "/api/connections/99999999999999999999",
                               method=method, body={})
        assert st == 400, (method, st, body[:200])
        assert ctype == "application/json", (method, ctype)
        assert _json(body)["error"] == "bad id"


# ── changing a connection ────────────────────────────────────────────────

def test_a_connection_is_changed(server, db, connection):
    st, body, _ = _req(server(), f"/api/connections/{connection}", method="PUT",
                       body={"name": "northwind-renamed"})
    assert st == 200
    assert _json(body) == {"ok": True}
    assert db.get_connection_by_id(connection)["name"] == "northwind-renamed"


def test_a_change_with_nothing_to_change_is_refused(server, db, connection):
    st, body, _ = _req(server(), f"/api/connections/{connection}", method="PUT",
                       body={"nothing": "northwind"})
    assert st == 400
    assert _json(body)["error"] == "bad update"


def test_a_change_cannot_write_another_column(server, db, connection):
    """Only the known columns are written: a field key is never spliced in."""
    st, body, _ = _req(server(), f"/api/connections/{connection}", method="PUT",
                       body={"name": "northwind",
                             "id = 1; DROP TABLE connections; --": "boom"})
    assert st == 200
    # The table is still there, and the row still is.
    assert db.get_connection_by_id(connection)["name"] == "northwind"
    assert len(db.list_connections()) == 1


def test_the_credentials_are_encrypted_again_after_a_change(server, db, connection):
    st, _, _ = _req(server(), f"/api/connections/{connection}", method="PUT",
                    body={"credentials": {"token": "northwind-new"}})
    assert st == 200
    with db.get_connection() as conn:
        raw = conn.execute("SELECT credentials FROM connections WHERE id = ?",
                           (connection,)).fetchone()[0]
    assert raw.startswith("enc:")
    assert "northwind-new" not in raw


def test_credentials_that_are_not_an_object_are_refused(server, db, connection):
    """A value that is not an object would be written in the clear: refused."""
    st, body, _ = _req(server(), f"/api/connections/{connection}", method="PUT",
                       body={"credentials": NORTHWIND_TOKEN})
    assert st == 400
    assert _json(body)["error"] == "credentials must be object"
    with db.get_connection() as conn:
        raw = conn.execute("SELECT credentials FROM connections WHERE id = ?",
                           (connection,)).fetchone()[0]
    assert raw.startswith("enc:")
    assert NORTHWIND_TOKEN not in raw


def test_a_change_of_a_connection_that_does_not_exist_is_refused(server, db):
    st, body, _ = _req(server(), "/api/connections/4242", method="PUT",
                       body={"name": "northwind"})
    assert st == 400
    assert _json(body)["error"] == "bad update"


# ── taking a connection out ──────────────────────────────────────────────

def test_a_connection_is_taken_out(server, db, connection):
    st, body, _ = _req(server(), f"/api/connections/{connection}", method="DELETE")
    assert st == 200
    assert _json(body) == {"ok": True}
    assert db.get_connection_by_id(connection) is None


def test_taking_out_a_connection_that_is_not_there_is_not_found(server, db):
    st, body, _ = _req(server(), "/api/connections/4242", method="DELETE")
    assert st == 404
    assert _json(body)["error"] == "not found"


# ── the check of a connection ────────────────────────────────────────────

def test_the_check_of_a_connection_is_not_a_get(server, db, connection):
    """The check is a POST: a GET is refused, as it always was."""
    st, body, _ = _req(server(), f"/api/connections/{connection}/test")
    assert st == 405
    assert _json(body)["error"] == "method not allowed"


def test_the_check_reaches_the_provider(server, db, connection, monkeypatch):
    from ops_dashboard import connectors

    monkeypatch.setitem(connectors.TESTERS, "github",
                        lambda creds: (True, None, {"user": "alex"}))
    st, body, ctype = _req(server(), f"/api/connections/{connection}/test", method="POST")
    assert st == 200
    assert ctype == "application/json"
    answer = _json(body)
    assert answer["ok"] is True
    assert answer["info"] == {"user": "alex"}
    # The check is remembered: the connection is marked as working.
    assert db.get_connection_by_id(connection)["status"] == "ok"


def test_a_check_that_fails_is_answered_too(server, db, connection, monkeypatch):
    from ops_dashboard import connectors

    monkeypatch.setitem(connectors.TESTERS, "github",
                        lambda creds: (False, "northwind says no", {}))
    st, body, _ = _req(server(), f"/api/connections/{connection}/test", method="POST")
    assert st == 200
    answer = _json(body)
    assert answer["ok"] is False
    assert answer["error"] == "northwind says no"
    assert db.get_connection_by_id(connection)["status"] == "fail"


def test_a_provider_that_cannot_be_reached_is_answered_too(server, db, connection):
    """A provider the app does not know is a failed check, not a crash."""
    st, body, _ = _req(server(), f"/api/connections/{connection}/test", method="POST")
    assert st == 200
    answer = _json(body)
    assert answer["ok"] is False
    assert answer["error"]


def test_the_check_of_a_connection_that_is_not_there_is_not_found(server, db):
    st, body, _ = _req(server(), "/api/connections/4242/test", method="POST")
    assert st == 404
    assert _json(body)["error"] == "not found"


# ── the tools of a connection ────────────────────────────────────────────

def test_the_tools_of_a_connection_are_answered(server, db, connection):
    st, body, ctype = _req(server(), f"/api/connections/{connection}/tools")
    assert st == 200
    assert ctype == "application/json"
    tools = _json(body)["tools"]
    assert isinstance(tools, list)
    # The catalog says how many tools the provider has; the route agrees.
    from ops_dashboard import connectors

    catalog = {p["id"]: p for p in connectors.list_provider_catalog()}
    assert len(tools) == catalog["github"]["tools_count"]


def test_the_tools_of_a_provider_without_any_are_empty(server, db):
    cid = db.add_connection("northwind", "northwind-home", {"token": NORTHWIND_TOKEN})
    st, body, _ = _req(server(), f"/api/connections/{cid}/tools")
    assert st == 200
    assert _json(body) == {"tools": []}


def test_the_tools_of_a_connection_that_is_not_there_is_not_found(server, db):
    st, body, _ = _req(server(), "/api/connections/4242/tools")
    assert st == 404
    assert _json(body)["error"] == "not found"


# ── the tails the legacy chain answered ──────────────────────────────────

def test_a_tail_with_a_bad_id_is_refused(server, db):
    st, body, _ = _req(server(), "/api/connections/northwind/tools")
    assert st == 400
    assert _json(body)["error"] == "bad id"


def test_an_unknown_subpath_is_refused(server, db, connection):
    st, body, _ = _req(server(), f"/api/connections/{connection}/northwind")
    assert st == 404
    assert _json(body)["error"] == "unknown subpath"


def test_a_post_on_a_connection_itself_is_refused(server, db, connection):
    """Only a POST on the collection adds a connection."""
    st, body, _ = _req(server(), f"/api/connections/{connection}", method="POST")
    assert st == 404
    assert _json(body)["error"] == "unknown subpath"


def test_a_put_on_the_collection_is_refused(server, db, connection):
    """The collection is read and added to: a PUT on it is refused.

    The answer is JSON (the legacy chain answered 405 here too): a client of
    the API can read it.
    """
    st, body, ctype = _req(server(), "/api/connections", method="PUT", body={})
    assert st == 405
    assert ctype == "application/json"
    assert _json(body) == {"error": "method not allowed"}


def test_the_group_has_no_patch(server, db, connection):
    """The group writes with a POST, a PUT and a DELETE: a PATCH is a 404.

    The answer is JSON: a client of the API can read it.
    """
    base = server()
    for path in ("/api/connections", f"/api/connections/{connection}",
                 f"/api/connections/{connection}/tools"):
        st, body, ctype = _req(base, path, method="PATCH", body={"name": "northwind"})
        assert st == 404, (path, st)
        assert ctype == "application/json", (path, ctype)
        assert _json(body) == {"error": "not found"}


# ── the secrets of the group ─────────────────────────────────────────────

def test_no_read_of_the_group_answers_with_a_secret_in_the_clear(server, db, connection):
    """No read of the group answers with the value of a credential.

    The values live in the vault of the machine; the answers say which keys
    a connection holds, never what they are.
    """
    base = server()
    for path in ("/api/connections", "/api/connections/catalog",
                 f"/api/connections/{connection}", f"/api/connections/{connection}/tools"):
        st, body, _ = _req(base, path)
        assert st == 200, (path, st)
        assert NORTHWIND_TOKEN not in body.decode(), path


def test_no_answer_of_the_group_leaks_a_secret(server, db, connection):
    """Not even an error, not even a refused write: the value never comes back."""
    base = server()
    answers = [
        _req(base, "/api/connections/northwind")[1],
        _req(base, "/api/connections/4242")[1],
        _req(base, "/api/connections/4242/tools")[1],
        _req(base, "/api/connections", method="POST", raw=b"{not json")[1],
        _req(base, "/api/connections", method="POST",
             body={"provider": "github", "name": "northwind",
                   "credentials": "not-an-object"})[1],
        _req(base, f"/api/connections/{connection}", method="PUT",
             body={"credentials": NORTHWIND_TOKEN})[1],
        _req(base, f"/api/connections/{connection}/test", method="POST")[1],
    ]
    for body in answers:
        assert NORTHWIND_TOKEN not in body.decode(), body[:200]


def test_a_connection_that_is_added_is_not_echoed_with_its_secret(server, db):
    """The answer of a creation says the id of the new connection, nothing else."""
    st, body, _ = _req(server(), "/api/connections", method="POST",
                       body={"provider": "github", "name": "northwind",
                             "credentials": {"token": NORTHWIND_TOKEN}})
    assert st == 200
    answer = _json(body)
    assert set(answer) == {"ok", "id"}
    assert NORTHWIND_TOKEN not in body.decode()


# ── the bodies a request can carry ───────────────────────────────────────

@pytest.mark.parametrize("raw", [b"{}", b'{"provider": "github"}', b"{not json",
                                 b"[1, 2]", b"null", b'"northwind"', b"", b"\xff\xfe",
                                 b'{"provider": 7, "name": "northwind"}',
                                 b'{"provider": "github", "name": "northwind",'
                                 b' "credentials": [1]}'])
def test_a_body_the_group_cannot_read_is_refused_the_same_way(server, db, raw):
    """A body that is not an object of the right shape is a clean 400.

    The group never answers with the traceback of the server: a body is
    data, and data that is not what the route expects is refused.
    """
    st, body, ctype = _req(server(), "/api/connections", method="POST", raw=raw)
    assert st == 400, (raw, st, body[:200])
    assert ctype == "application/json", (raw, ctype)
    assert _json(body)["error"]
    assert not _looks_like_a_server_error(body.decode("utf-8", "replace"))


@pytest.mark.parametrize("raw", [b"{}", b"{not json", b"[1, 2]", b"null", b'"northwind"', b""])
def test_a_body_a_change_cannot_read_is_refused_the_same_way(server, db, connection, raw):
    """A change whose body is not an object is a clean 400, never a 500."""
    st, body, ctype = _req(server(), f"/api/connections/{connection}", method="PUT", raw=raw)
    assert st == 400, (raw, st, body[:200])
    assert ctype == "application/json", (raw, ctype)
    assert _json(body)["error"]
    assert not _looks_like_a_server_error(body.decode("utf-8", "replace"))


# ── the answers of the group are always JSON ─────────────────────────────

def test_every_answer_of_the_group_is_json(server, db, connection):
    """Whatever the request carries, the answer of the group is JSON.

    A caller of an API parses the body of every answer: a plain text on
    one path is a parse error in the client, and the client does not know
    what happened.
    """
    base = server()
    paths = ("/api/connections", "/api/connections/", "/api/connections/catalog",
             f"/api/connections/{connection}", f"/api/connections/{connection}/tools",
             f"/api/connections/{connection}/test", "/api/connections/4242",
             "/api/connections/northwind", "/api/connections/1/unknown")
    for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        for path in paths:
            st, body, ctype = _req(base, path, method=method, body={"name": "northwind"})
            assert ctype == "application/json", (method, path, ctype)
            assert _json(body) is not None, (method, path, body[:200])
            assert st < 500, (method, path, st, body[:200])


# ── the sweep: no route of the group answers with a server error ──────────

# Every route of the group, with every method and with the bodies a request
# can carry: the good ones, the empty ones, the broken ones and the ones of
# a connection that does not exist. The answer of each of them is a status
# and never a traceback.
SWEEP = (
    ("the catalog", "GET", "/api/connections/catalog", None),
    ("the catalog with a post", "POST", "/api/connections/catalog", b"{}"),
    ("the catalog with a put", "PUT", "/api/connections/catalog", b"{}"),
    ("the catalog with a patch", "PATCH", "/api/connections/catalog", b"{}"),
    ("the catalog with a delete", "DELETE", "/api/connections/catalog", None),
    ("the list", "GET", "/api/connections", None),
    ("the list with a filter", "GET", "/api/connections?provider=github", None),
    ("the list with an empty filter", "GET", "/api/connections?provider=", None),
    ("the list with a put", "PUT", "/api/connections", b"{}"),
    ("the list with a patch", "PATCH", "/api/connections", b"{}"),
    ("the list with a delete", "DELETE", "/api/connections", None),
    ("a new connection", "POST", "/api/connections",
     b'{"provider": "github", "name": "northwind", "credentials": {"token": "northwind"}}'),
    ("a new connection empty", "POST", "/api/connections", b"{}"),
    ("a new connection broken", "POST", "/api/connections", b"{not json"),
    ("a new connection list", "POST", "/api/connections", b"[1, 2]"),
    ("a new connection null", "POST", "/api/connections", b"null"),
    ("a new connection text", "POST", "/api/connections", b'"northwind"'),
    ("a new connection no body", "POST", "/api/connections", b""),
    ("a new connection binary", "POST", "/api/connections", b"\xff\xfe"),
    ("a new connection with a number", "POST", "/api/connections",
     b'{"provider": 7, "name": "northwind"}'),
    ("a new connection with a list of credentials", "POST", "/api/connections",
     b'{"provider": "github", "name": "northwind", "credentials": [1]}'),
    ("a new connection with unknown keys", "POST", "/api/connections",
     b'{"provider": "github", "name": "northwind", "northwind": true}'),
    ("one connection", "GET", "/api/connections/1", None),
    ("one connection with a patch", "PATCH", "/api/connections/1", b'{"name": "northwind"}'),
    ("one connection put", "PUT", "/api/connections/1", b'{"name": "northwind-renamed"}'),
    ("one connection put empty", "PUT", "/api/connections/1", b"{}"),
    ("one connection put broken", "PUT", "/api/connections/1", b"{not json"),
    ("one connection put list", "PUT", "/api/connections/1", b"[1, 2]"),
    ("one connection put null", "PUT", "/api/connections/1", b"null"),
    ("one connection put unknown keys", "PUT", "/api/connections/1", b'{"nothing": "northwind"}'),
    ("one connection put the id of the body", "PUT", "/api/connections/1",
     b'{"conn_id": 4242, "name": "northwind"}'),
    ("one connection delete", "DELETE", "/api/connections/1", None),
    ("a connection that is not there", "GET", "/api/connections/4242", None),
    ("a connection that is not there put", "PUT", "/api/connections/4242", b"{}"),
    ("a connection that is not there patch", "PATCH", "/api/connections/4242", b"{}"),
    ("a connection that is not there delete", "DELETE", "/api/connections/4242", None),
    ("a bad id", "GET", "/api/connections/northwind", None),
    ("a bad id put", "PUT", "/api/connections/northwind", b"{}"),
    ("a bad id patch", "PATCH", "/api/connections/northwind", b"{}"),
    ("a bad id delete", "DELETE", "/api/connections/northwind", None),
    ("an id too big for the database", "GET", "/api/connections/99999999999999999999", None),
    ("an id too big for the database put", "PUT", "/api/connections/99999999999999999999", b"{}"),
    ("an id too big for the database delete", "DELETE",
     "/api/connections/99999999999999999999", None),
    ("the check of a connection", "POST", "/api/connections/1/test", b"{}"),
    ("the check of a connection with a get", "GET", "/api/connections/1/test", None),
    ("the check of a connection with a bad id", "POST", "/api/connections/northwind/test", b"{}"),
    ("the check of a connection that is not there", "POST", "/api/connections/4242/test", b"{}"),
    ("the tools of a connection", "GET", "/api/connections/1/tools", None),
    ("the tools of a connection that is not there", "GET", "/api/connections/4242/tools", None),
    ("the tools of a connection with a bad id", "GET", "/api/connections/northwind/tools", None),
    ("an unknown subpath", "GET", "/api/connections/1/northwind", None),
    ("an unknown subpath post", "POST", "/api/connections/1/northwind", b"{}"),
    ("a post on a connection", "POST", "/api/connections/1", b"{}"),
    ("the group with a slash", "GET", "/api/connections/", None),
    ("the group with a slash post", "POST", "/api/connections/", b"{}"),
    ("a tail with a bad id", "GET", "/api/connections/northwind/northwind", None),
)


@pytest.mark.parametrize("label,method,path,raw", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_route_of_the_group_answers_with_a_server_error(server, db, connection,
                                                           label, method, path, raw):
    """Every route of the group answers with a status and never with the
    traceback of the server.

    A 500 in the group is invisible: the dashboard asks for the connections
    on every visit of the settings page, and a panel that cannot be read is
    a panel nobody can act on.
    """
    st, body, ctype = _req(server(), path, method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st < 500, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert not _looks_like_a_server_error(text), f"{method} {path} ({label}) leaked a traceback"
    assert ctype == "application/json", f"{method} {path} ({label}) answered {ctype}"
    assert json.loads(text) is not None, f"{method} {path} ({label}) answered {text[:300]}"

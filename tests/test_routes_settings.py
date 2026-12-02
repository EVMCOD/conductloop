"""The settings of the app, out of the monolith (task #43).

One group lives in ``ops_dashboard/routes_settings.py``, on the shared route
registry: the connections the app holds (its own configuration of an outside
service), the catalog of the providers they come from, and the credentials
that go with them.

This file pins what the extraction must not change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies;
* the same rules: a connection needs a provider and a name, the credentials
  must be an object, an id that is not a number is refused, an unknown
  subpath is refused, and the check of a connection is a POST;
* the same secrets: a value never comes back in the list, and the
  credentials stay encrypted at rest;
* the same security: the group is not public — it keeps the gate of the
  server (a session from outside the machine, the origin guard for
  everybody).

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

# The routes of the module, as they are registered on the shared registry.
SETTINGS_ROUTES = (
    # the catalog of the providers
    ("GET", "/api/connections/catalog"),
    # the connections
    ("GET", "/api/connections"),
    ("POST", "/api/connections"),
    ("GET", "/api/connections/<conn_id>"),
    ("PUT", "/api/connections/<conn_id>"),
    ("DELETE", "/api/connections/<conn_id>"),
    # the check of a connection and its tools
    ("GET", "/api/connections/<conn_id>/test"),
    ("POST", "/api/connections/<conn_id>/test"),
    ("GET", "/api/connections/<conn_id>/tools"),
)

# The secrets of the fixtures. They are fake on purpose.
NORTHWIND_TOKEN = "northwind-token-never-real"


class FakeHandler:
    """The part of ``DashboardHandler`` that the settings routes use.

    The routes are called through the shared registry, so the paths and their
    patterns are tested too; this object only stands in for the request.
    """

    def __init__(self, method: str = "GET", path: str = "/api/connections", *,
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
    """A throwaway database with the connections table."""
    from ops_dashboard import db as _db

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "settings.db")
    _db.init_db()
    return _db


@pytest.fixture()
def connection(db):
    """A connection of Alex: the GitHub account of the northwind team."""
    cid = db.add_connection("github", "northwind", {"token": NORTHWIND_TOKEN},
                            config={"org": "northwind"})
    return cid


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


def test_the_group_is_not_public():
    """The group is not in the public paths: it keeps the gate of the server.

    The whole group left server.py, so it cannot be in the list of the paths
    anybody may read without a session.
    """
    from ops_dashboard.server import DashboardHandler

    assert "/api/connections" not in DashboardHandler._PUBLIC_GET_PATHS


# ── the catalog of the providers ─────────────────────────────────────────

def test_the_catalog_answers_with_the_providers(db):
    sent = _get("/api/connections/catalog")
    assert sent[0] == 200
    body = json.loads(sent[1])
    ids = [p["id"] for p in body]
    assert "github" in ids
    for provider in body:
        assert provider["name"]
        assert isinstance(provider["fields"], list)


def test_the_catalog_is_the_same_every_time(db):
    """The catalog is static: it does not change with what is stored."""
    first = _get("/api/connections/catalog")[1]
    second = _get("/api/connections/catalog")[1]
    assert first == second


# ── the list of the connections ──────────────────────────────────────────

def test_the_list_is_empty_when_there_is_nothing(db):
    body = _json(_get("/api/connections"))
    assert body == {"rows": []}


def test_the_list_shows_the_connection_without_its_value(db, connection):
    """The list says which keys a connection holds, never what they are."""
    body = _json(_get("/api/connections"))
    assert len(body["rows"]) == 1
    row = body["rows"][0]
    assert row["id"] == connection
    assert row["provider"] == "github"
    assert row["name"] == "northwind"
    assert row["enabled"] is True
    assert row["encrypted"] is True
    assert NORTHWIND_TOKEN not in json.dumps(body)


def test_the_list_can_be_filtered_by_provider(db, connection):
    db.add_connection("notion", "northwind-notes", {"token": NORTHWIND_TOKEN})
    body = _json(_get("/api/connections?provider=github"))
    assert [r["provider"] for r in body["rows"]] == ["github"]
    body = _json(_get("/api/connections?provider=notion"))
    assert [r["provider"] for r in body["rows"]] == ["notion"]
    body = _json(_get("/api/connections"))
    assert len(body["rows"]) == 2


# ── adding a connection ──────────────────────────────────────────────────

def test_a_connection_without_a_provider_or_a_name_is_refused(db):
    sent = _post("/api/connections", {"name": "northwind"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "provider and name required"
    sent = _post("/api/connections", {"provider": "github"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "provider and name required"


def test_the_credentials_must_be_an_object(db):
    sent = _post("/api/connections", {"provider": "github", "name": "northwind",
                                      "credentials": "not-an-object"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "credentials must be object"


def test_a_connection_is_added(db):
    sent = _post("/api/connections", {"provider": "github", "name": "northwind",
                                      "credentials": {"token": NORTHWIND_TOKEN},
                                      "config": {"org": "northwind"}})
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True
    row = db.get_connection_by_id(body["id"])
    assert row["provider"] == "github"
    assert row["name"] == "northwind"
    assert row["credentials"] == {"token": NORTHWIND_TOKEN}
    assert row["config"] == {"org": "northwind"}


def test_the_credentials_are_encrypted_at_rest(db, connection):
    """The secret is never written in the clear next to the database."""
    with db.get_connection() as conn:
        raw = conn.execute("SELECT credentials FROM connections WHERE id = ?",
                           (connection,)).fetchone()[0]
    assert raw.startswith("enc:")
    assert NORTHWIND_TOKEN not in raw


# ── one connection ───────────────────────────────────────────────────────

def test_one_connection_answers_with_its_credentials(db, connection):
    """The UI needs the credentials to edit the connection."""
    sent = _get(f"/api/connections/{connection}")
    assert sent[0] == 200
    body = _json(sent)
    assert body["name"] == "northwind"
    assert body["credentials"] == {"token": NORTHWIND_TOKEN}


def test_a_connection_that_does_not_exist_is_not_found(db):
    sent = _get("/api/connections/4242")
    assert sent[0] == 404
    assert _json(sent)["error"] == "not found"


def test_an_id_that_is_not_a_number_is_refused(db):
    sent = _get("/api/connections/northwind")
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad id"


# ── changing a connection ────────────────────────────────────────────────

def test_a_connection_is_changed(db, connection):
    sent = _put(f"/api/connections/{connection}", {"name": "northwind-renamed"})
    assert sent[0] == 200
    assert _json(sent) == {"ok": True}
    assert db.get_connection_by_id(connection)["name"] == "northwind-renamed"


def test_a_change_with_nothing_to_change_is_refused(db, connection):
    sent = _put(f"/api/connections/{connection}", {"nothing": "northwind"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad update"


def test_a_change_cannot_write_another_column(db, connection):
    """Only the known columns are written: a field key is never spliced in."""
    sent = _put(f"/api/connections/{connection}",
                {"name": "northwind", "id = 1; DROP TABLE connections; --": "boom"})
    assert sent[0] == 200
    # The table is still there, and the row still is.
    assert db.get_connection_by_id(connection)["name"] == "northwind"
    assert len(db.list_connections()) == 1


def test_the_credentials_are_encrypted_again_after_a_change(db, connection):
    _put(f"/api/connections/{connection}", {"credentials": {"token": "northwind-new"}})
    with db.get_connection() as conn:
        raw = conn.execute("SELECT credentials FROM connections WHERE id = ?",
                           (connection,)).fetchone()[0]
    assert raw.startswith("enc:")
    assert "northwind-new" not in raw


def test_a_change_of_a_connection_that_does_not_exist_is_refused(db):
    sent = _put("/api/connections/4242", {"name": "northwind"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad update"


# ── taking a connection out ──────────────────────────────────────────────

def test_a_connection_is_taken_out(db, connection):
    sent = _delete(f"/api/connections/{connection}")
    assert sent[0] == 200
    assert _json(sent) == {"ok": True}
    assert db.get_connection_by_id(connection) is None


def test_taking_out_a_connection_that_is_not_there_is_not_found(db):
    sent = _delete("/api/connections/4242")
    assert sent[0] == 404
    assert _json(sent)["error"] == "not found"


# ── the check of a connection ────────────────────────────────────────────

def test_the_check_of_a_connection_is_not_a_get(db, connection):
    """The check is a POST: a GET is refused, as it always was."""
    sent = _get(f"/api/connections/{connection}/test")
    assert sent[0] == 405
    assert _json(sent)["error"] == "method not allowed"


def test_the_check_reaches_the_provider(db, connection, monkeypatch):
    from ops_dashboard import connectors

    monkeypatch.setitem(connectors.TESTERS, "github",
                        lambda creds: (True, None, {"user": "alex"}))
    sent = _post(f"/api/connections/{connection}/test")
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True
    assert body["info"] == {"user": "alex"}
    # The check is remembered: the connection is marked as working.
    assert db.get_connection_by_id(connection)["status"] == "ok"


def test_a_check_that_fails_is_answered_too(db, connection, monkeypatch):
    from ops_dashboard import connectors

    monkeypatch.setitem(connectors.TESTERS, "github",
                        lambda creds: (False, "northwind says no", {}))
    sent = _post(f"/api/connections/{connection}/test")
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is False
    assert body["error"] == "northwind says no"
    assert db.get_connection_by_id(connection)["status"] == "fail"


def test_the_check_of_a_connection_that_is_not_there_is_not_found(db):
    sent = _post("/api/connections/4242/test")
    assert sent[0] == 404
    assert _json(sent)["error"] == "not found"


# ── the tools of a connection ────────────────────────────────────────────

def test_the_tools_of_a_connection_are_answered(db, connection):
    sent = _get(f"/api/connections/{connection}/tools")
    assert sent[0] == 200
    body = _json(sent)
    assert isinstance(body["tools"], list)
    # The catalog says how many tools the provider has; the route agrees.
    from ops_dashboard import connectors

    catalog = {p["id"]: p for p in connectors.list_provider_catalog()}
    assert len(body["tools"]) == catalog["github"]["tools_count"]


def test_the_tools_of_a_provider_without_any_are_empty(db):
    cid = db.add_connection("northwind", "northwind-home", {"token": NORTHWIND_TOKEN})
    sent = _get(f"/api/connections/{cid}/tools")
    assert sent[0] == 200
    assert _json(sent) == {"tools": []}


def test_the_tools_of_a_connection_that_is_not_there_is_not_found(db):
    sent = _get("/api/connections/4242/tools")
    assert sent[0] == 404
    assert _json(sent)["error"] == "not found"


# ── the tails the legacy chain answered ──────────────────────────────────

def test_a_tail_with_a_bad_id_is_refused(db):
    sent = _get("/api/connections/northwind/tools")
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad id"


def test_an_unknown_subpath_is_refused(db, connection):
    sent = _get(f"/api/connections/{connection}/northwind")
    assert sent[0] == 404
    assert _json(sent)["error"] == "unknown subpath"


def test_a_post_on_a_connection_itself_is_refused(db, connection):
    """Only a POST on the collection adds a connection."""
    sent = _post(f"/api/connections/{connection}")
    assert sent[0] == 404
    assert _json(sent)["error"] == "unknown subpath"

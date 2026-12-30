"""The teams, the members and the organisation, out of the monolith (task #296).

``/api/teams``, ``/api/teams/<id>``, ``/api/members``, ``/api/members/<id>``,
the chat of a member, the report of a sub-agent, ``/api/orgchart``,
``/api/hierarchy`` and ``/api/hierarchy/balance-suggestions`` moved from
the if/elif chain of server.py onto the shared route registry
(``ops_dashboard/routes_teams_org.py``).

This file pins:

* the same routes, with the same methods, and the same answers (the rows
  of a list, the row of a team with its members, the row of a member with
  its mark, the chart of the organisation, the tree with its suggestions);
* the 500s the inline chain could answer with are gone: a root of the
  tree that was not a number, a team id that was not a number, a key or a
  name that was not a text, an optional field of the wrong type and an id
  the database cannot hold were all a crash of the server;
* the dead copies of the blocks of /api/teams and /api/members are gone
  too: the chain of the POST carried them three times and the chain of
  the GET twice;
* the zero-500 stability of the group: a broken body, a body that is not
  an object, a field of the wrong type, a missing field, an id that is
  not a number, a row that is not there and a method a path does not have
  are all a clean 400/404/405 in JSON — never a 500 and never a
  traceback;
* the log-out clears the two cookies of the session (the session and the
  CSRF token) and forgets the token: there was a second definition of
  ``_clear_session_cookie`` in server.py, and the last one is the one
  that runs.

The people in the fixtures are fictional on purpose (``alex``,
``northwind``): no name of the team is used here.
"""
from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

# The routes of the group, with the methods they have.
TEAMS_ORG_ROUTES = (
    ("GET", "/api/teams"),
    ("POST", "/api/teams"),
    ("GET", "/api/teams/<team_id>"),
    ("PUT", "/api/teams/<team_id>"),
    ("DELETE", "/api/teams/<team_id>"),
    ("GET", "/api/members"),
    ("POST", "/api/members"),
    ("GET", "/api/members/<member_id>"),
    ("PUT", "/api/members/<member_id>"),
    ("DELETE", "/api/members/<member_id>"),
    ("POST", "/api/members/<member_id>/chat"),
    ("POST", "/api/members/<member_id>/reports"),
    ("GET", "/api/orgchart"),
    ("GET", "/api/hierarchy"),
    ("GET", "/api/hierarchy/balance-suggestions"),
)

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = (
    "Traceback (most recent call last)",
    "internal server error",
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
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "teams.db")
    _db.init_db()
    return _db


@pytest.fixture()
def server(db, tmp_path, monkeypatch):
    """The real handler on a real port (loopback: no session is needed)."""
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path))
    servers: list[ThreadingHTTPServer] = []

    def start() -> str:
        class Handler(DashboardHandler):
            def log_message(self, *args):
                pass

        port = _free_port()
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        httpd.daemon_threads = True
        servers.append(httpd)
        threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02},
                         daemon=True).start()
        return f"http://127.0.0.1:{port}"

    yield start
    for httpd in servers:
        httpd.shutdown()


def _req(base: str, path: str, method: str = "GET", *, raw: bytes | None = None,
         headers: dict | None = None):
    """(status, the body, the headers of the answer) of a request.

    A 400, a 404 or a 500 is a status and not an exception: the tests are
    about them. ``raw`` is the body of the request as it goes on the wire,
    for the bodies that are not JSON at all.
    """
    req = urllib.request.Request(f"{base}{path}", data=raw, method=method)
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


def _json_body(body: bytes):
    return json.loads(body.decode("utf-8"))


def _post(base: str, path: str, payload) -> tuple:
    """A POST with a JSON body, as the dashboard sends it."""
    return _req(base, path, "POST", raw=json.dumps(payload).encode())


def _put(base: str, path: str, payload) -> tuple:
    """A PUT with a JSON body, as the dashboard sends it."""
    return _req(base, path, "PUT", raw=json.dumps(payload).encode())


def _team(base: str, key: str = "northwind", name: str = "Northwind") -> int:
    """A team of the test, and its id."""
    st, body, _ = _post(base, "/api/teams", {"key": key, "name": name})
    assert st == 200, body
    return _json_body(body)["id"]


def _member(base: str, team_id: int, name: str = "Ada", **fields) -> int:
    """A member of the test, and its id."""
    payload = {"team_id": team_id, "name": name}
    payload.update(fields)
    st, body, _ = _post(base, "/api/members", payload)
    assert st == 200, body
    return _json_body(body)["id"]


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_teams_routes_are_registered():
    """The group left the if/elif chain: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = set(router.registered())
    for method, path in TEAMS_ORG_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_teams_group_back():
    """The point of the move: server.py does not answer the teams any more."""
    from pathlib import Path

    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    for gone in ('path == "/api/teams"', 'path.startswith("/api/teams/")',
                 'path == "/api/members"', 'path.startswith("/api/members/")',
                 'path == "/api/orgchart"', 'path == "/api/hierarchy"',
                 'path == "/api/hierarchy/balance-suggestions"'):
        assert gone not in src, gone


def test_the_teams_module_is_in_the_desktop_build():
    """The frozen app has to carry the module: it registers the routes with
    a string import, so the analyser of PyInstaller cannot see it."""
    from pathlib import Path

    spec = (Path(__file__).resolve().parent.parent / "desktop"
            / "conductloop_server.spec").read_text(encoding="utf-8")
    assert '"ops_dashboard.routes_teams_org"' in spec


def test_the_monolith_has_only_one_clear_of_the_session_cookie():
    """There were two definitions of ``_clear_session_cookie`` in server.py,
    and the last one is the one that runs: it only cleared the cookie of
    the session and left the CSRF cookie alive."""
    from pathlib import Path

    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    assert src.count("def _clear_session_cookie") == 1


# ── the teams ─────────────────────────────────────────────────────────────

def test_the_teams_are_listed(server, db):
    """The teams of the first run are planted by the list, as they always were."""
    st, body, headers = _req(server(), "/api/teams")
    assert st == 200
    assert headers.get("Content-Type") == "application/json"
    rows = _json_body(body)
    assert isinstance(rows, list)
    assert [row["key"] for row in rows] == ["ai-squad"]
    assert rows[0]["member_count"] == 5


def test_a_team_is_written_and_read(server, db):
    base = server()
    team_id = _team(base, "northwind", "Northwind")
    st, body, _ = _req(base, f"/api/teams/{team_id}")
    assert st == 200
    team = _json_body(body)
    assert team["key"] == "northwind"
    assert team["name"] == "Northwind"
    assert team["members"] == []


def test_a_team_carries_its_optional_fields(server, db):
    base = server()
    st, body, _ = _post(base, "/api/teams", {
        "key": "acme", "name": "Acme", "description": "The team of acme",
        "type": "ai_squad", "color": "cyan", "icon": "🤖",
    })
    assert st == 200
    team_id = _json_body(body)["id"]
    st, body, _ = _req(base, f"/api/teams/{team_id}")
    team = _json_body(body)
    assert team["description"] == "The team of acme"
    assert team["type"] == "ai_squad"
    assert team["color"] == "cyan"
    assert team["icon"] == "🤖"


def test_a_team_is_changed(server, db):
    base = server()
    team_id = _team(base)
    st, body, _ = _put(base, f"/api/teams/{team_id}", {"name": "Northwind Inc"})
    assert st == 200
    assert _json_body(body) == {"ok": True}
    st, body, _ = _req(base, f"/api/teams/{team_id}")
    assert _json_body(body)["name"] == "Northwind Inc"


def test_a_team_is_deleted(server, db):
    base = server()
    team_id = _team(base)
    st, body, _ = _req(base, f"/api/teams/{team_id}", "DELETE")
    assert st == 200
    assert _json_body(body) == {"ok": True}
    st, body, _ = _req(base, f"/api/teams/{team_id}")
    assert st == 404


def test_a_team_that_is_not_there_is_a_404(server, db):
    base = server()
    for method, path in (("GET", "/api/teams/999999"), ("PUT", "/api/teams/999999"),
                         ("DELETE", "/api/teams/999999")):
        raw = json.dumps({"name": "Nobody"}).encode() if method == "PUT" else None
        st, body, headers = _req(base, path, method, raw=raw)
        assert st == 404, (method, path, body)
        assert headers.get("Content-Type") == "application/json"
        assert _json_body(body)["error"] == "not found"


# ── the members ───────────────────────────────────────────────────────────

def test_the_members_are_listed_with_the_mark_of_their_role(server, db):
    base = server()
    team_id = _team(base)
    _member(base, team_id, "Ada", role="cto")
    st, body, headers = _req(base, "/api/members")
    assert st == 200
    assert headers.get("Content-Type") == "application/json"
    rows = _json_body(body)
    ada = [row for row in rows if row["name"] == "Ada"]
    assert ada and ada[0]["mark"], "the member has no mark: the panel draws it"


def test_a_member_is_written_and_read(server, db):
    base = server()
    team_id = _team(base)
    member_id = _member(base, team_id, "Ada", role="cto", model="ollama:llama3.2")
    st, body, _ = _req(base, f"/api/members/{member_id}")
    assert st == 200
    member = _json_body(body)
    assert member["name"] == "Ada"
    assert member["role"] == "cto"
    assert member["model"] == "ollama:llama3.2"
    assert member["team_id"] == team_id


def test_a_member_may_report_to_somebody_from_the_start(server, db):
    base = server()
    team_id = _team(base)
    boss = _member(base, team_id, "Boss", role="ceo")
    lead = _member(base, team_id, "Lead", role="manager", manager_id=boss)
    st, body, _ = _req(base, f"/api/members/{lead}")
    assert st == 200
    assert _json_body(body)["manager_id"] == boss


def test_a_member_is_changed(server, db):
    base = server()
    team_id = _team(base)
    member_id = _member(base, team_id, "Ada")
    st, body, _ = _put(base, f"/api/members/{member_id}", {"name": "Ada Lovelace",
                                                          "notes": "the first one"})
    assert st == 200
    assert _json_body(body) == {"ok": True}
    st, body, _ = _req(base, f"/api/members/{member_id}")
    member = _json_body(body)
    assert member["name"] == "Ada Lovelace"
    assert member["notes"] == "the first one"


def test_the_manager_of_a_member_is_changed(server, db):
    base = server()
    team_id = _team(base)
    boss = _member(base, team_id, "Boss", role="ceo")
    lead = _member(base, team_id, "Lead", role="manager")
    st, body, _ = _put(base, f"/api/members/{lead}", {"manager_id": boss})
    assert st == 200
    st, body, _ = _req(base, f"/api/members/{lead}")
    assert _json_body(body)["manager_id"] == boss
    # And out of the line again (null takes the member out of it).
    st, body, _ = _put(base, f"/api/members/{lead}", {"manager_id": None})
    assert st == 200
    st, body, _ = _req(base, f"/api/members/{lead}")
    assert _json_body(body)["manager_id"] is None


def test_a_manager_that_would_close_a_loop_is_a_409(server, db):
    base = server()
    team_id = _team(base)
    boss = _member(base, team_id, "Boss", role="ceo")
    lead = _member(base, team_id, "Lead", role="manager", manager_id=boss)
    bot = _member(base, team_id, "Bot", role="agent", manager_id=lead)
    st, body, _ = _put(base, f"/api/members/{boss}", {"manager_id": bot})
    assert st == 409
    assert _json_body(body)["error"] == "that would make a loop"


def test_a_manager_that_is_not_there_is_a_400(server, db):
    base = server()
    team_id = _team(base)
    lead = _member(base, team_id, "Lead")
    st, body, _ = _put(base, f"/api/members/{lead}", {"manager_id": 999999})
    assert st == 400
    assert _json_body(body)["error"] == "manager not found"
    st, body, _ = _put(base, f"/api/members/{lead}", {"manager_id": "abc"})
    assert st == 400
    assert _json_body(body)["error"] == "bad manager_id"


def test_a_member_is_deleted(server, db):
    base = server()
    team_id = _team(base)
    member_id = _member(base, team_id, "Ada")
    st, body, _ = _req(base, f"/api/members/{member_id}", "DELETE")
    assert st == 200
    assert _json_body(body) == {"ok": True}
    st, body, _ = _req(base, f"/api/members/{member_id}")
    assert st == 404


def test_a_member_that_is_not_there_is_a_404(server, db):
    base = server()
    for method, path in (("GET", "/api/members/999999"), ("PUT", "/api/members/999999"),
                         ("DELETE", "/api/members/999999")):
        raw = json.dumps({"name": "Nobody"}).encode() if method == "PUT" else None
        st, body, headers = _req(base, path, method, raw=raw)
        assert st == 404, (method, path, body)
        assert headers.get("Content-Type") == "application/json"
        assert _json_body(body)["error"] == "not found"


# ── the organisation ──────────────────────────────────────────────────────

def test_the_org_chart_has_the_shape_the_panel_reads(server, db):
    base = server()
    team_id = _team(base, "acme", "Acme")
    _member(base, team_id, "Ada")
    st, body, headers = _req(base, "/api/orgchart")
    assert st == 200
    assert headers.get("Content-Type") == "application/json"
    chart = _json_body(body)
    assert set(chart) == {"stats", "projects", "orphans"}
    assert set(chart["stats"]) == {
        "total_projects", "total_teams", "total_members", "humans", "ai_agents",
        "systems", "active", "paused", "avg_workload", "max_workload",
    }
    assert chart["stats"]["total_teams"] >= 1
    assert chart["stats"]["total_members"] >= 1
    assert isinstance(chart["projects"], list)
    assert isinstance(chart["orphans"]["teams"], list)


def test_the_org_chart_of_an_organisation_with_nothing_in_it_is_not_an_error(server, db):
    st, body, _ = _req(server(), "/api/orgchart")
    assert st == 200
    chart = _json_body(body)
    assert chart["stats"]["total_teams"] == 0


def test_the_hierarchy_is_the_tree_with_its_suggestions(server, db):
    base = server()
    team_id = _team(base)
    boss = _member(base, team_id, "Boss", role="ceo")
    _member(base, team_id, "Lead", role="manager", manager_id=boss)
    st, body, headers = _req(base, "/api/hierarchy")
    assert st == 200
    assert headers.get("Content-Type") == "application/json"
    tree = _json_body(body)
    assert "balance_suggestions" in tree
    assert isinstance(tree["balance_suggestions"], list)


def test_the_hierarchy_can_hang_from_a_member(server, db):
    base = server()
    team_id = _team(base)
    boss = _member(base, team_id, "Boss", role="ceo")
    st, body, _ = _req(base, f"/api/hierarchy?root={boss}")
    assert st == 200


def test_the_balance_suggestions_are_read_on_their_own(server, db):
    st, body, headers = _req(server(), "/api/hierarchy/balance-suggestions")
    assert st == 200
    assert headers.get("Content-Type") == "application/json"
    assert isinstance(_json_body(body), list)


def test_a_root_that_is_not_a_number_is_a_clean_400(server, db):
    """``int(root)`` without a guard was a 500 of the server."""
    st, body, headers = _req(server(), "/api/hierarchy?root=abc")
    assert st == 400
    assert headers.get("Content-Type") == "application/json"
    assert _json_body(body)["error"] == "root must be a number"


def test_a_root_the_database_cannot_hold_is_a_clean_400(server, db):
    st, body, _ = _req(server(), "/api/hierarchy?root=99999999999999999999")
    assert st == 400
    assert _json_body(body)["error"] == "root must be a number"


# ── the broken bodies ─────────────────────────────────────────────────────

@pytest.mark.parametrize("payload,expected", [
    ({"name": "No key"}, "key and name required"),
    ({"key": "no-name"}, "key and name required"),
    ({}, "key and name required"),
    ({"key": 5, "name": "Acme"}, "key must be a string"),
    ({"key": "acme", "name": 5}, "name must be a string"),
    ({"key": "acme", "name": "Acme", "description": 5}, "description must be a string"),
    ({"key": "acme", "name": "Acme", "color": []}, "color must be a string"),
    ({"key": "acme", "name": "Acme", "icon": {"a": 1}}, "icon must be a string"),
    ({"key": "acme", "name": "Acme", "type": 3}, "type must be a string"),
])
def test_a_broken_body_of_a_team_is_a_clean_400(server, db, payload, expected):
    st, body, headers = _post(server(), "/api/teams", payload)
    assert st == 400
    assert headers.get("Content-Type") == "application/json"
    assert _json_body(body)["error"] == expected
    assert not any(marker in body.decode() for marker in _ERROR_MARKERS)


@pytest.mark.parametrize("payload,expected", [
    ({"team_id": 1}, "team_id and name required"),
    ({"name": "Ada"}, "team_id and name required"),
    ({"team_id": "abc", "name": "Ada"}, "team_id must be a number"),
    ({"team_id": {}, "name": "Ada"}, "team_id must be a number"),
    ({"team_id": 1, "name": 5}, "name must be a string"),
    ({"team_id": 1, "name": "Ada", "role": 5}, "role must be a string"),
    ({"team_id": 1, "name": "Ada", "contact": []}, "contact must be a string"),
    ({"team_id": 1, "name": "Ada", "capabilities": {}}, "capabilities must be a string"),
    ({"team_id": 1, "name": "Ada", "model": 7}, "model must be a string"),
    ({"team_id": 1, "name": "Ada", "notes": 7}, "notes must be a string"),
    ({"team_id": 1, "name": "Ada", "manager_id": "abc"}, "bad manager_id"),
])
def test_a_broken_body_of_a_member_is_a_clean_400(server, db, payload, expected):
    st, body, headers = _post(server(), "/api/members", payload)
    assert st == 400
    assert headers.get("Content-Type") == "application/json"
    assert _json_body(body)["error"] == expected
    assert not any(marker in body.decode() for marker in _ERROR_MARKERS)


def test_a_member_of_a_team_that_is_not_there_is_a_404(server, db):
    st, body, headers = _post(server(), "/api/members", {"team_id": 999999, "name": "Ada"})
    assert st == 404
    assert headers.get("Content-Type") == "application/json"
    assert _json_body(body)["error"] == "team not found"


def test_a_body_that_is_not_json_is_a_clean_400(server, db):
    for path in ("/api/teams", "/api/members"):
        st, body, headers = _req(server(), path, "POST", raw=b"not json")
        assert st == 400, (path, body)
        assert headers.get("Content-Type") == "application/json"
        assert _json_body(body)["error"] == "bad json"


def test_a_body_that_is_not_an_object_is_a_clean_400(server, db):
    """The guard of the request layer says it before the route sees it."""
    for path in ("/api/teams", "/api/members"):
        st, body, headers = _req(server(), path, "POST", raw=b"[1, 2]")
        assert st == 400, (path, body)
        assert headers.get("Content-Type") == "application/json"
        assert _json_body(body)["error"] == "body must be a JSON object"


def test_a_broken_body_of_a_change_is_a_clean_400(server, db):
    base = server()
    team_id = _team(base)
    member_id = _member(base, team_id, "Ada")
    for path in (f"/api/teams/{team_id}", f"/api/members/{member_id}"):
        st, body, headers = _req(base, path, "PUT", raw=b"not json")
        assert st == 400, (path, body)
        assert _json_body(body)["error"] == "bad json"
        st, body, headers = _req(base, path, "PUT", raw=b"[1, 2]")
        assert st == 400, (path, body)
        assert _json_body(body)["error"] == "body must be a JSON object"


def test_a_field_of_the_wrong_type_of_a_change_is_a_clean_400(server, db):
    base = server()
    team_id = _team(base)
    member_id = _member(base, team_id, "Ada")
    st, body, _ = _put(base, f"/api/teams/{team_id}", {"name": 5})
    assert st == 400
    assert _json_body(body)["error"] == "name must be a string"
    st, body, _ = _put(base, f"/api/members/{member_id}", {"role": 5})
    assert st == 400
    assert _json_body(body)["error"] == "role must be a string"


# ── the ids that are not ids ──────────────────────────────────────────────

@pytest.mark.parametrize("path", [
    "/api/teams/abc",
    "/api/teams/99999999999999999999",
    "/api/members/abc",
    "/api/members/99999999999999999999",
])
def test_an_id_that_is_not_an_id_is_a_clean_400(server, db, path):
    st, body, headers = _req(server(), path)
    assert st == 400, (path, body)
    assert headers.get("Content-Type") == "application/json"
    assert _json_body(body)["error"] == "bad id"
    assert not any(marker in body.decode() for marker in _ERROR_MARKERS)


@pytest.mark.parametrize("path", [
    "/api/teams/abc",
    "/api/members/abc",
])
def test_an_id_that_is_not_an_id_is_a_clean_400_of_a_change(server, db, path):
    st, body, _ = _req(server(), path, "PUT", raw=json.dumps({"name": "Nobody"}).encode())
    assert st == 400
    assert _json_body(body)["error"] == "bad id"
    st, body, _ = _req(server(), path, "DELETE")
    assert st == 400
    assert _json_body(body)["error"] == "bad id"


# ── the methods a path does not have ──────────────────────────────────────

@pytest.mark.parametrize("method,path", [
    ("PUT", "/api/teams"),
    ("DELETE", "/api/teams"),
    ("PATCH", "/api/teams"),
    ("POST", "/api/teams/1"),
    ("PUT", "/api/members"),
    ("DELETE", "/api/members"),
    ("POST", "/api/members/1"),
    ("PATCH", "/api/orgchart"),
    ("POST", "/api/orgchart"),
    ("POST", "/api/hierarchy"),
    ("PUT", "/api/hierarchy/balance-suggestions"),
    ("GET", "/api/members/1/chat"),
    ("GET", "/api/members/1/reports"),
])
def test_a_method_a_path_does_not_have_is_a_clean_405(server, db, method, path):
    st, body, headers = _req(server(), path, method)
    assert st == 405, (method, path, body)
    assert headers.get("Content-Type") == "application/json"
    assert _json_body(body)["error"] == "method not allowed"
    assert not any(marker in body.decode() for marker in _ERROR_MARKERS)


# ── the chat with a member ────────────────────────────────────────────────

def test_the_chat_of_a_member_still_answers(server, db):
    """The chat is the one of before: it asks for a message, and it says so."""
    base = server()
    team_id = _team(base)
    member_id = _member(base, team_id, "Ada")
    st, body, headers = _post(base, f"/api/members/{member_id}/chat", {})
    assert st == 400
    assert headers.get("Content-Type") == "application/json"
    assert _json_body(body)["error"] == "message is required"


def test_the_chat_of_a_member_that_is_not_there_is_a_404(server, db):
    st, body, headers = _post(server(), "/api/members/999999/chat", {"message": "hi"})
    assert st == 404
    assert headers.get("Content-Type") == "application/json"
    assert _json_body(body)["error"] == "member not found"


def test_the_chat_of_an_id_that_is_not_an_id_is_a_clean_400(server, db):
    st, body, headers = _post(server(), "/api/members/abc/chat", {"message": "hi"})
    assert st == 400
    assert headers.get("Content-Type") == "application/json"
    assert _json_body(body)["error"] == "bad id"


# ── the log-out clears the two cookies ────────────────────────────────────

def test_the_log_out_clears_the_two_cookies_of_the_session(server, db):
    """The log-out takes the session and the CSRF token away.

    There were two definitions of ``_clear_session_cookie`` in server.py and
    the last one (the one that ran) only cleared the cookie of the session:
    the cookie of the CSRF token stayed in the browser.
    """
    pytest.importorskip("bcrypt", reason="the password of the account is hashed with bcrypt")
    base = server()
    st, body, _ = _req(base, "/api/auth/signup", "POST",
                       raw=json.dumps({"email": "alex@example.com",
                                       "password": "northwind-secret"}).encode())
    assert st == 200, body
    st, body, headers = _req(base, "/api/auth/login", "POST",
                             raw=json.dumps({"email": "alex@example.com",
                                             "password": "northwind-secret"}).encode())
    assert st == 200, body
    cookies = headers.get_all("Set-Cookie") or []
    assert any("ops_session=" in c and "Max-Age=0" not in c for c in cookies)
    session_cookie = [c for c in cookies if c.startswith("ops_session=")][0]
    token = session_cookie.split("=", 1)[1].split(";")[0]

    from ops_dashboard import server as _server
    assert token in _server._CSRF_TOKENS, "the CSRF token was not issued"

    st, body, headers = _req(base, "/api/auth/logout", "POST",
                             headers={"Cookie": f"ops_session={token}"})
    assert st == 200, body
    cleared = headers.get_all("Set-Cookie") or []
    assert any(c.startswith("ops_session=") and "Max-Age=0" in c for c in cleared), cleared
    assert any(c.startswith("ops_csrf=") and "Max-Age=0" in c for c in cleared), cleared
    assert token not in _server._CSRF_TOKENS, "the CSRF token was not forgotten"


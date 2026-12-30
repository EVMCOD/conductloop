"""The ledger of the operations, out of the monolith (task #295).

``/api/code_todos``, ``/api/code_todos/done``, ``/api/decisions``,
``/api/decision``, ``/api/decision/<id>``, ``/api/costs``, ``/api/cost``,
``/api/cost/<id>``, ``/api/templates`` and
``/api/templates/<tail>/instantiate`` moved from the if/elif chain of
server.py onto the shared route registry
(``ops_dashboard/routes_ops_ledger.py``).

This file pins:

* the same routes, with the same methods, and the same answers (the rows
  and the summary of a list, the id of a row that was written, the flag of
  a row that was changed);
* the three 500s the inline chain could answer with are gone: the lookup of
  a template by its key called ``db.get_template_by_key`` (a function that
  does not exist), the instantiation of a template by its id looked the
  template up by key (so it was never found), and the SSE frames of the
  chat of a member were written with ``_json.dumps(...)`` while ``_json``
  is the *helper* of the answers of server.py and not the ``json`` module;
* the names of the functions of the database: the readers of the ledger
  take ``project=`` and not ``project_key=``, and the summary of the costs
  is ``cost_summary()``;
* the zero-500 stability of the group: a broken body, a body that is not
  an object, a field of the wrong type, a missing field, an id that is not
  a number, an id the database cannot hold, a row that is not there and a
  method a path does not have are all a clean 400/404/405 in JSON — never
  a 500 and never a traceback.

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
LEDGER_ROUTES = (
    ("GET", "/api/code_todos"),
    ("POST", "/api/code_todos/done"),
    ("GET", "/api/decisions"),
    ("POST", "/api/decision"),
    ("GET", "/api/decision/<decision_id>"),
    ("PUT", "/api/decision/<decision_id>"),
    ("DELETE", "/api/decision/<decision_id>"),
    ("GET", "/api/costs"),
    ("POST", "/api/cost"),
    ("DELETE", "/api/cost/<cost_id>"),
    ("GET", "/api/templates"),
    ("POST", "/api/templates/<tail...>/instantiate"),
)

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = (
    "Traceback (most recent call last)",
    "internal server error",
    "TemplateNotFound",
    "jinja2.exceptions",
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
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "ledger.db")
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
    """(status, the body, the content type) of a request.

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
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _json_body(body: bytes):
    return json.loads(body.decode("utf-8"))


def _seed_todos() -> list[dict]:
    """Four TODO of the code of two projects (one of them closed)."""
    from ops_dashboard import db_codetodos

    db_codetodos.replace_code_todos([
        {"project_key": "alex", "file_path": "alex/app.py", "line": 12, "kind": "todo",
         "priority": "urgent", "content": "fix the parser of alex"},
        {"project_key": "alex", "file_path": "alex/other.py", "line": 40, "kind": "fixme",
         "priority": "normal", "content": "the cache of alex"},
        {"project_key": "northwind", "file_path": "northwind/main.py", "line": 7, "kind": "hack",
         "priority": "normal", "content": "the shortcut of northwind"},
        {"project_key": "northwind", "file_path": "northwind/old.py", "line": 99, "kind": "note",
         "priority": "low", "content": "the note of northwind", "done": True},
    ])
    return db_codetodos.list_code_todos(project=None, only_open=False, limit=50)


def _seed_decisions() -> list[dict]:
    from ops_dashboard import db_decisions

    db_decisions.add_decision("The queue of alex", "One queue for everything",
                              project_key="alex", tags=["ops"])
    db_decisions.add_decision("The queue of northwind", "Another queue",
                              project_key="northwind")
    return db_decisions.list_decisions(project=None, limit=50)


def _seed_costs() -> list[dict]:
    from ops_dashboard import db_costs

    db_costs.add_cost("cloudflare", 500, period="2026-12", project_key="alex",
                      category="infra")
    db_costs.add_cost("openai", 1200, period="2026-12", project_key="northwind",
                      category="api")
    db_costs.add_cost("vercel", 2000, period="2026-11", project_key="alex",
                      category="infra")
    return db_costs.list_costs(period=None, project=None, limit=50)


def _seed_template() -> dict:
    from ops_dashboard import db_tasktemplates

    db_tasktemplates.upsert_template(
        "northwind_launch", "The launch of northwind",
        [{"title": "Pack the bags"}, {"title": "Say goodbye"}],
        description="The last checklist of northwind")
    return db_tasktemplates.get_template("northwind_launch")


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_ledger_routes_are_registered():
    """The group left the if/elif chain: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = set(router.registered())
    for method, path in LEDGER_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_ledger_group_back():
    """The point of the move: server.py does not answer the ledger any more."""
    from pathlib import Path

    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    for gone in ('path == "/api/code_todos"', 'path == "/api/code_todos/done"',
                 'path == "/api/decisions"', 'path == "/api/decision"',
                 'path.startswith("/api/decision/")', 'path == "/api/costs"',
                 'path == "/api/cost"', 'path.startswith("/api/cost/")',
                 'path == "/api/templates"', 'path.startswith("/api/templates/")'):
        assert gone not in src, gone


def test_the_ledger_module_is_in_the_desktop_build():
    """The frozen app has to carry the module: it registers the routes with
    a string import, so the analyser of PyInstaller cannot see it."""
    from pathlib import Path

    spec = (Path(__file__).resolve().parent.parent / "desktop"
            / "conductloop_server.spec").read_text(encoding="utf-8")
    assert '"ops_dashboard.routes_ops_ledger"' in spec


# ── the code TODOs ────────────────────────────────────────────────────────

def test_the_code_todos_are_listed_with_their_summary(server, db):
    _seed_todos()
    st, body, ctype = _req(server(), "/api/code_todos")
    assert st == 200
    assert ctype == "application/json"
    data = _json_body(body)
    # The three open ones (the fourth one is closed).
    assert len(data["rows"]) == 3
    assert {row["project_key"] for row in data["rows"]} == {"alex", "northwind"}
    assert data["summary"]["total"] == 4
    assert data["summary"]["by_priority"]["urgent"] == 1


def test_the_code_todos_are_filtered_by_the_project(server, db):
    _seed_todos()
    st, body, _ = _req(server(), "/api/code_todos?project=alex")
    assert st == 200
    rows = _json_body(body)["rows"]
    assert rows and all(row["project_key"] == "alex" for row in rows)


def test_the_code_todos_accept_the_project_under_both_names(server, db):
    """``?project=`` and ``?project_key=`` are the same filter."""
    _seed_todos()
    st_a, body_a, _ = _req(server(), "/api/code_todos?project=alex")
    st_b, body_b, _ = _req(server(), "/api/code_todos?project_key=alex")
    assert st_a == st_b == 200
    assert _json_body(body_a)["rows"] == _json_body(body_b)["rows"]


def test_the_code_todos_are_filtered_by_the_priority(server, db):
    _seed_todos()
    st, body, _ = _req(server(), "/api/code_todos?priority=urgent")
    assert st == 200
    rows = _json_body(body)["rows"]
    assert [row["content"] for row in rows] == ["fix the parser of alex"]


def test_the_code_todos_show_the_closed_ones_with_all(server, db):
    _seed_todos()
    st, body, _ = _req(server(), "/api/code_todos?all=1")
    assert st == 200
    assert len(_json_body(body)["rows"]) == 4


def test_the_code_todos_read_a_few_of_them(server, db):
    _seed_todos()
    st, body, _ = _req(server(), "/api/code_todos?all=1&limit=1")
    assert st == 200
    assert len(_json_body(body)["rows"]) == 1


def test_a_limit_that_is_not_a_number_is_a_clean_400(server, db):
    _seed_todos()
    st, body, ctype = _req(server(), "/api/code_todos?limit=many")
    assert st == 400
    assert ctype == "application/json"
    assert _json_body(body)["error"] == "limit must be a number"


def test_a_limit_of_zero_is_a_clean_400(server, db):
    st, body, _ = _req(server(), "/api/code_todos?limit=0")
    assert st == 400
    assert _json_body(body)["error"] == "limit must be >= 1"


def test_a_code_todo_is_closed_and_opened_again(server, db):
    rows = _seed_todos()
    todo_id = rows[0]["id"]
    st, body, ctype = _req(server(), "/api/code_todos/done", "POST",
                           raw=json.dumps({"id": todo_id, "done": True}).encode())
    assert st == 200
    assert ctype == "application/json"
    assert _json_body(body) == {"ok": True}
    st, body, _ = _req(server(), "/api/code_todos?all=1")
    closed = [r for r in _json_body(body)["rows"] if r["id"] == todo_id]
    assert closed and closed[0]["done"] == 1


def test_a_code_todo_that_is_not_there_is_a_404(server, db):
    st, body, ctype = _req(server(), "/api/code_todos/done", "POST",
                           raw=json.dumps({"id": 4242}).encode())
    assert st == 404
    assert ctype == "application/json"
    assert _json_body(body)["error"] == "not found"


@pytest.mark.parametrize("payload,expected", [
    ({}, "id required"),
    ({"id": "abc"}, "id must be an integer"),
    ({"id": 1.5}, "id must be an integer"),
    ({"id": True}, "id must be an integer"),
    ({"id": 99999999999999999999}, "id must be an integer"),
    ({"id": 1, "done": "yes"}, "done must be a boolean"),
])
def test_a_broken_body_of_the_code_todos_is_a_clean_400(server, db, payload, expected):
    st, body, ctype = _req(server(), "/api/code_todos/done", "POST",
                           raw=json.dumps(payload).encode())
    assert st == 400
    assert ctype == "application/json"
    assert _json_body(body)["error"] == expected


def test_a_body_that_is_not_json_is_a_clean_400(server, db):
    st, body, ctype = _req(server(), "/api/code_todos/done", "POST", raw=b"{not json")
    assert st == 400
    assert ctype == "application/json"
    assert _json_body(body)["error"] == "bad json"


def test_a_body_that_is_not_an_object_is_a_clean_400(server, db):
    st, body, ctype = _req(server(), "/api/code_todos/done", "POST", raw=b"[1, 2, 3]")
    assert st == 400
    assert ctype == "application/json"
    assert _json_body(body)["error"] == "body must be a JSON object"


# ── the decisions ─────────────────────────────────────────────────────────

def test_the_decisions_are_listed_with_their_summary(server, db):
    _seed_decisions()
    st, body, ctype = _req(server(), "/api/decisions")
    assert st == 200
    assert ctype == "application/json"
    data = _json_body(body)
    assert len(data["rows"]) == 2
    assert data["summary"]["total"] == 2


def test_the_decisions_are_filtered_by_the_project(server, db):
    _seed_decisions()
    st, body, _ = _req(server(), "/api/decisions?project=alex")
    assert st == 200
    rows = _json_body(body)["rows"]
    assert [row["title"] for row in rows] == ["The queue of alex"]


def test_the_decisions_are_searched(server, db):
    _seed_decisions()
    st, body, _ = _req(server(), "/api/decisions?q=northwind")
    assert st == 200
    rows = _json_body(body)["rows"]
    assert [row["title"] for row in rows] == ["The queue of northwind"]


def test_a_decision_is_written_and_read(server, db):
    st, body, ctype = _req(server(), "/api/decision", "POST", raw=json.dumps({
        "title": "The way of alex", "decision": "One way",
        "project_key": "alex", "tags": ["ops"],
    }).encode())
    assert st == 200
    assert ctype == "application/json"
    data = _json_body(body)
    assert data["ok"] is True
    assert isinstance(data["id"], int)

    st, body, ctype = _req(server(), f"/api/decision/{data['id']}")
    assert st == 200
    row = _json_body(body)
    assert row["title"] == "The way of alex"
    assert row["decision"] == "One way"
    assert row["project_key"] == "alex"
    assert row["tags"] == ["ops"]
    assert row["links"] == []


@pytest.mark.parametrize("payload,expected", [
    ({}, "title required"),
    ({"title": "  "}, "title required"),
    ({"title": "t"}, "decision required"),
    ({"title": 5, "decision": "d"}, "title must be a string"),
    ({"title": "t", "decision": None}, "decision required"),
    ({"title": "t", "decision": "d", "tags": "ops"}, "tags must be a list"),
    ({"title": "t", "decision": "d", "tags": [1]}, "tags must be a list of strings"),
    ({"title": "t", "decision": "d", "links": {}}, "links must be a list"),
    ({"title": "t", "decision": "d", "project_key": 7}, "project_key must be a string"),
])
def test_a_broken_body_of_a_decision_is_a_clean_400(server, db, payload, expected):
    st, body, ctype = _req(server(), "/api/decision", "POST",
                           raw=json.dumps(payload).encode())
    assert st == 400
    assert ctype == "application/json"
    assert _json_body(body)["error"] == expected


def test_a_decision_is_changed(server, db):
    rows = _seed_decisions()
    did = rows[0]["id"]
    st, body, ctype = _req(server(), f"/api/decision/{did}", "PUT",
                           raw=json.dumps({"title": "The queue of alex, again"}).encode())
    assert st == 200
    assert ctype == "application/json"
    assert _json_body(body) == {"ok": True}
    st, body, _ = _req(server(), f"/api/decision/{did}")
    assert _json_body(body)["title"] == "The queue of alex, again"


def test_a_decision_is_changed_with_nothing_is_a_clean_400(server, db):
    rows = _seed_decisions()
    st, body, ctype = _req(server(), f"/api/decision/{rows[0]['id']}", "PUT", raw=b"{}")
    assert st == 400
    assert ctype == "application/json"
    assert _json_body(body)["error"] == "nothing to update"


def test_a_decision_is_changed_with_a_field_of_the_wrong_type_is_a_clean_400(server, db):
    rows = _seed_decisions()
    st, body, _ = _req(server(), f"/api/decision/{rows[0]['id']}", "PUT",
                       raw=json.dumps({"title": 12}).encode())
    assert st == 400
    assert _json_body(body)["error"] == "title must be a string"


def test_a_decision_that_is_not_there_is_a_404(server, db):
    st, body, ctype = _req(server(), "/api/decision/4242")
    assert st == 404
    assert ctype == "application/json"
    assert _json_body(body)["error"] == "not found"


def test_a_decision_is_taken_out_of_the_log(server, db):
    rows = _seed_decisions()
    did = rows[0]["id"]
    st, body, ctype = _req(server(), f"/api/decision/{did}", "DELETE")
    assert st == 200
    assert ctype == "application/json"
    assert _json_body(body) == {"ok": True}
    st, _, _ = _req(server(), f"/api/decision/{did}")
    assert st == 404


def test_a_decision_that_is_not_there_is_not_taken_out(server, db):
    st, body, ctype = _req(server(), "/api/decision/4242", "DELETE")
    assert st == 404
    assert ctype == "application/json"
    assert _json_body(body)["error"] == "not found"


@pytest.mark.parametrize("bad", ["abc", "1.5", "-", "99999999999999999999", "%20"])
def test_an_id_that_is_not_an_id_is_a_clean_400(server, db, bad):
    st, body, ctype = _req(server(), f"/api/decision/{bad}")
    assert st == 400
    assert ctype == "application/json"
    assert _json_body(body)["error"] == "bad decision id"


# ── the costs ─────────────────────────────────────────────────────────────

def test_the_costs_are_listed_with_their_summary(server, db):
    _seed_costs()
    st, body, ctype = _req(server(), "/api/costs")
    assert st == 200
    assert ctype == "application/json"
    data = _json_body(body)
    assert len(data["rows"]) == 3
    assert data["summary"]["total_cents"] == 3700
    assert data["summary"]["periods"]


def test_the_costs_are_filtered_by_the_period(server, db):
    _seed_costs()
    st, body, _ = _req(server(), "/api/costs?period=2026-12")
    assert st == 200
    rows = _json_body(body)["rows"]
    assert len(rows) == 2
    assert all(row["period"] == "2026-12" for row in rows)


def test_the_costs_are_filtered_by_the_project_and_the_provider(server, db):
    _seed_costs()
    st, body, _ = _req(server(), "/api/costs?project=alex")
    assert st == 200
    assert {row["provider"] for row in _json_body(body)["rows"]} == {"cloudflare", "vercel"}
    st, body, _ = _req(server(), "/api/costs?provider=openai")
    assert st == 200
    assert [row["provider"] for row in _json_body(body)["rows"]] == ["openai"]


def test_the_costs_accept_the_project_under_both_names(server, db):
    _seed_costs()
    st_a, body_a, _ = _req(server(), "/api/costs?project=alex")
    st_b, body_b, _ = _req(server(), "/api/costs?project_key=alex")
    assert st_a == st_b == 200
    assert _json_body(body_a)["rows"] == _json_body(body_b)["rows"]


def test_a_cost_is_written_with_the_price_in_the_currency(server, db):
    st, body, ctype = _req(server(), "/api/cost", "POST", raw=json.dumps({
        "provider": "cloudflare", "amount": 12.5, "currency": "EUR",
        "description": "the workers of alex",
    }).encode())
    assert st == 200
    assert ctype == "application/json"
    data = _json_body(body)
    assert data["ok"] is True
    st, body, _ = _req(server(), "/api/costs")
    row = [r for r in _json_body(body)["rows"] if r["id"] == data["id"]][0]
    assert row["amount_cents"] == 1250
    assert row["provider"] == "cloudflare"


def test_a_cost_is_written_with_the_price_in_cents(server, db):
    st, body, _ = _req(server(), "/api/cost", "POST", raw=json.dumps({
        "provider": "openai", "amount_cents": 990,
    }).encode())
    assert st == 200
    cid = _json_body(body)["id"]
    st, body, _ = _req(server(), "/api/costs")
    row = [r for r in _json_body(body)["rows"] if r["id"] == cid][0]
    assert row["amount_cents"] == 990
    assert row["currency"] == "EUR"


@pytest.mark.parametrize("payload,expected", [
    ({}, "provider required"),
    ({"provider": "  "}, "provider required"),
    ({"provider": "cloudflare"}, "amount_cents or amount required"),
    ({"provider": "cloudflare", "amount": "abc"}, "amount must be a number"),
    ({"provider": "cloudflare", "amount": True}, "amount must be a number"),
    ({"provider": "cloudflare", "amount_cents": "10"}, "amount_cents must be an integer"),
    ({"provider": 5, "amount": 1}, "provider must be a string"),
    ({"provider": "x", "amount": 1, "currency": 5}, "currency must be a string"),
    ({"provider": "x", "amount": 1, "project_key": []}, "project_key must be a string"),
])
def test_a_broken_body_of_a_cost_is_a_clean_400(server, db, payload, expected):
    st, body, ctype = _req(server(), "/api/cost", "POST", raw=json.dumps(payload).encode())
    assert st == 400
    assert ctype == "application/json"
    assert _json_body(body)["error"] == expected


def test_a_cost_is_taken_out_of_the_tracker(server, db):
    rows = _seed_costs()
    cid = rows[0]["id"]
    st, body, ctype = _req(server(), f"/api/cost/{cid}", "DELETE")
    assert st == 200
    assert ctype == "application/json"
    assert _json_body(body) == {"ok": True}
    st, body, _ = _req(server(), "/api/costs")
    assert cid not in [r["id"] for r in _json_body(body)["rows"]]


def test_a_cost_that_is_not_there_is_a_404(server, db):
    st, body, ctype = _req(server(), "/api/cost/4242", "DELETE")
    assert st == 404
    assert ctype == "application/json"
    assert _json_body(body)["error"] == "not found"


@pytest.mark.parametrize("bad", ["abc", "1.5", "99999999999999999999"])
def test_a_cost_id_that_is_not_an_id_is_a_clean_400(server, db, bad):
    st, body, ctype = _req(server(), f"/api/cost/{bad}", "DELETE")
    assert st == 400
    assert ctype == "application/json"
    assert _json_body(body)["error"] == "bad cost id"


# ── the task templates ────────────────────────────────────────────────────

def test_the_templates_are_listed(server, db):
    st, body, ctype = _req(server(), "/api/templates")
    assert st == 200
    assert ctype == "application/json"
    rows = _json_body(body)["rows"]
    assert rows
    assert all("key" in row and "items" in row for row in rows)


def test_a_template_is_played_by_its_key(server, db):
    _seed_template()
    st, body, ctype = _req(server(), "/api/templates/by-key/northwind_launch/instantiate",
                           "POST", raw=json.dumps({"project_key": "northwind"}).encode())
    assert st == 200
    assert ctype == "application/json"
    data = _json_body(body)
    assert data["ok"] is True
    assert len(data["ids"]) == 2
    todos = db.list_user_todos()
    assert len(todos) == 2
    assert all("project:northwind" in (t.get("tags") or []) for t in todos)
    assert all(t["project_key"] == "northwind" for t in todos)


def test_a_template_is_played_by_its_id(server, db):
    """The id of a template is a way to find its key: the template itself is
    looked up by key (the old chain asked for a function that does not
    exist, and the answer was a 500)."""
    template = _seed_template()
    st, body, ctype = _req(server(), f"/api/templates/{template['id']}/instantiate",
                           "POST", raw=b"{}")
    assert st == 200
    assert ctype == "application/json"
    assert len(_json_body(body)["ids"]) == 2


def test_a_template_that_is_not_there_is_a_404(server, db):
    st, body, ctype = _req(server(), "/api/templates/by-key/nope/instantiate", "POST", raw=b"{}")
    assert st == 404
    assert ctype == "application/json"
    assert _json_body(body)["error"] == "not found"


def test_a_template_id_that_is_not_an_id_is_a_clean_400(server, db):
    st, body, ctype = _req(server(), "/api/templates/abc/instantiate", "POST", raw=b"{}")
    assert st == 400
    assert ctype == "application/json"
    assert _json_body(body)["error"] == "bad template id"


def test_the_instantiation_of_a_template_was_a_500_and_is_not_any_more(server, db):
    """The old chain answered this with an ``AttributeError``: the lookup of
    a template by its key called a function that does not exist."""
    _seed_template()
    st, body, ctype = _req(server(), "/api/templates/by-key/northwind_launch/instantiate")
    assert st in (404, 405), (st, body[:200])
    assert ctype == "application/json"
    assert "Traceback" not in body.decode("utf-8", "replace")


# ── the methods a path does not have ──────────────────────────────────────

@pytest.mark.parametrize("method,path", [
    ("POST", "/api/code_todos"),
    ("PUT", "/api/code_todos"),
    ("PATCH", "/api/code_todos"),
    ("DELETE", "/api/code_todos"),
    ("GET", "/api/code_todos/done"),
    ("PUT", "/api/code_todos/done"),
    ("DELETE", "/api/code_todos/done"),
    ("POST", "/api/decisions"),
    ("PUT", "/api/decisions"),
    ("DELETE", "/api/decisions"),
    ("GET", "/api/decision"),
    ("PUT", "/api/decision"),
    ("DELETE", "/api/decision"),
    ("POST", "/api/decision/1"),
    ("PATCH", "/api/decision/1"),
    ("POST", "/api/costs"),
    ("PUT", "/api/costs"),
    ("DELETE", "/api/costs"),
    ("GET", "/api/cost"),
    ("PUT", "/api/cost"),
    ("DELETE", "/api/cost"),
    ("POST", "/api/cost/1"),
    ("PUT", "/api/cost/1"),
    ("POST", "/api/templates"),
    ("PUT", "/api/templates"),
    ("DELETE", "/api/templates"),
    ("GET", "/api/templates/by-key/northwind_launch/instantiate"),
    ("PUT", "/api/templates/by-key/northwind_launch/instantiate"),
    ("DELETE", "/api/templates/by-key/northwind_launch/instantiate"),
])
def test_a_method_a_path_does_not_have_is_a_clean_405(server, db, method, path):
    """The method a path does not have is a 405 in JSON: the client reads
    the answer, not a page of text."""
    st, body, ctype = _req(server(), path, method, raw=b"{}")
    assert st == 405, (method, path, st, body[:200])
    assert ctype == "application/json", (method, path, ctype)
    assert _json_body(body)["error"] == "method not allowed"


# ── the sweep: no route of the group answers with a server error ──────────

SWEEP = (
    ("the code todos", "GET", "/api/code_todos", None),
    ("the code todos with a project", "GET", "/api/code_todos?project=alex", None),
    ("the code todos with a broken limit", "GET", "/api/code_todos?limit=x", None),
    ("the code todos with a body", "POST", "/api/code_todos", b"{}"),
    ("the code todos done", "POST", "/api/code_todos/done", b'{"id": 1}'),
    ("the code todos done broken", "POST", "/api/code_todos/done", b"{not json"),
    ("the code todos done empty", "POST", "/api/code_todos/done", b""),
    ("the code todos done with a list", "POST", "/api/code_todos/done", b"[1]"),
    ("the decisions", "GET", "/api/decisions", None),
    ("the decisions with a search", "GET", "/api/decisions?q=x", None),
    ("a decision", "POST", "/api/decision", b'{"title": "t", "decision": "d"}'),
    ("a decision without a title", "POST", "/api/decision", b"{}"),
    ("a decision broken", "POST", "/api/decision", b"{not json"),
    ("a decision read", "GET", "/api/decision/1", None),
    ("a decision read with a bad id", "GET", "/api/decision/abc", None),
    ("a decision changed", "PUT", "/api/decision/1", b'{"title": "t"}'),
    ("a decision changed with a list", "PUT", "/api/decision/1", b"[1]"),
    ("a decision taken out", "DELETE", "/api/decision/1", None),
    ("the costs", "GET", "/api/costs", None),
    ("the costs of a month", "GET", "/api/costs?period=2026-12", None),
    ("a cost", "POST", "/api/cost", b'{"provider": "x", "amount": 1}'),
    ("a cost without a price", "POST", "/api/cost", b'{"provider": "x"}'),
    ("a cost taken out", "DELETE", "/api/cost/1", None),
    ("a cost taken out with a bad id", "DELETE", "/api/cost/abc", None),
    ("the templates", "GET", "/api/templates", None),
    ("a template played", "POST", "/api/templates/by-key/northwind_launch/instantiate", b"{}"),
    ("a template played with a bad id", "POST", "/api/templates/abc/instantiate", b"{}"),
    ("a template played with a list", "POST", "/api/templates/1/instantiate", b"[1]"),
)


@pytest.mark.parametrize("label,method,path,raw", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_route_of_the_group_answers_with_a_server_error(server, db, label, method, path, raw):
    """Every route of the group answers with a status and never with the
    traceback of the server."""
    st, body, ctype = _req(server(), path, method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st < 500, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert not any(marker in text for marker in _ERROR_MARKERS), text[:300]
    assert ctype == "application/json", (method, path, ctype)
    assert _json_body(body) is not None


def test_the_group_survives_a_broken_database(server, db, monkeypatch):
    """A database that cannot be read is a 503 of the route, never a 500."""
    from ops_dashboard import db_costs

    def _boom():
        raise RuntimeError("the ledger of northwind cannot be read")

    monkeypatch.setattr(db_costs, "list_costs", _boom)
    st, body, ctype = _req(server(), "/api/costs")
    assert st == 503
    assert ctype == "application/json"
    assert _json_body(body)["error"] == "unavailable"
    assert "northwind" not in body.decode("utf-8", "replace")


# ── the streaming chat of a member (the ``_json.dumps`` bug) ──────────────

def test_the_streaming_chat_of_a_member_writes_its_frames(server, db):
    """The frames of the stream were written with ``_json.dumps(...)`` while
    ``_json`` is the helper of the answers of server.py: every frame of the
    stream was an ``AttributeError``."""
    team = db.create_team("t-ledger", "The team of the ledger")
    member = db.add_member(team, "Ada", type="agent", role="dev")

    st, body, ctype = _req(server(), f"/api/members/{member}/chat?stream=1&provider=mock",
                           "POST", raw=json.dumps({"message": "hello"}).encode())
    assert st == 200, body[:300]
    assert ctype and "text/event-stream" in ctype
    text = body.decode("utf-8", "replace")
    assert "Traceback" not in text
    frames = [json.loads(line[6:]) for line in text.split("\n\n") if line.startswith("data: ")]
    assert frames, text[:300]
    assert frames[0]["type"] == "meta"
    assert frames[-1]["type"] == "done"
    assert any(f["type"] == "delta" for f in frames)


def test_the_server_does_not_call_dumps_on_its_json_helper():
    """The guard of the bug: ``_json`` is a function, and a function has no
    ``dumps``.

    Only the chat of a member is checked: the stream of the tasks has its
    own ``import json as _json`` inside the function, and there ``_json``
    really is the module.
    """
    import inspect

    from ops_dashboard.server import DashboardHandler

    src = inspect.getsource(DashboardHandler._member_chat)
    assert "_json.dumps(" not in src
    assert "json.dumps(" in src

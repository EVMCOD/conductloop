"""The agents group, out of the monolith (task #31).

``/api/agents/*`` moved onto the shared route registry
(``ops_dashboard/routes_agents.py``). This file pins what the move must not
change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies (the agent,
  its memory, its triggers, its logs, its tools, the two local-only writes);
* the same corners of the old chain: a GET on a write path is a 405, an id
  that is not a number is a 400 "bad id", and a path that is not one of the
  group's is a 404 "unknown agent subpath";
* the same security: the reads need a session from outside the machine, the
  writes need one too, and the two local-only writes refuse anybody who is
  not at the machine.

It also pins the one thing a catch-all can break: the paths under
``/api/agents/`` that belong to the OTHER modules (the duties of
``routes_duty``, the skill packs of ``routes_agent_skills``) are still
answered by them.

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

import pytest

AGENT_ROUTES = (
    ("GET", "/api/agents/activity"),
    ("GET", "/api/agents/activity/stream"),
    ("GET", "/api/agents/<agent_id>"),
    ("GET", "/api/agents/<agent_id>/memory"),
    ("POST", "/api/agents/<agent_id>/memory"),
    ("GET", "/api/agents/<agent_id>/memory/<memory_id>"),
    ("POST", "/api/agents/<agent_id>/memory/<memory_id>"),
    ("PUT", "/api/agents/<agent_id>/memory/<memory_id>"),
    ("DELETE", "/api/agents/<agent_id>/memory/<memory_id>"),
    ("GET", "/api/agents/<agent_id>/triggers"),
    ("POST", "/api/agents/<agent_id>/triggers"),
    ("GET", "/api/agents/<agent_id>/triggers/<trigger_id>"),
    ("POST", "/api/agents/<agent_id>/triggers/<trigger_id>"),
    ("PUT", "/api/agents/<agent_id>/triggers/<trigger_id>"),
    ("DELETE", "/api/agents/<agent_id>/triggers/<trigger_id>"),
    ("GET", "/api/agents/<agent_id>/logs"),
    ("GET", "/api/agents/<agent_id>/stream"),
    ("GET", "/api/agents/<agent_id>/wake"),
    ("POST", "/api/agents/<agent_id>/wake"),
    ("GET", "/api/agents/<agent_id>/tools"),
    ("POST", "/api/agents/<agent_id>/tools"),
    ("DELETE", "/api/agents/<agent_id>/tools"),
    ("POST", "/api/agents/create"),
    ("POST", "/api/agents/run"),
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
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "agents.db")
    _db.init_db()
    return _db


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
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{port}"

    yield start
    for httpd in servers:
        httpd.shutdown()


def _req(base: str, path: str, method: str = "GET", body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{base}{path}", data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _agent(db, name: str = "alex", role: str = "agent") -> int:
    """One agent of the org (a member of its own team)."""
    tid = db.create_team(f"team-of-{name}", f"The team of {name}")
    return db.add_member(tid, name, type="ai_agent", role=role, model="mock")


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_agent_routes_are_registered():
    """The group left the if/elif chain: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in AGENT_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_agents_group_back():
    """The point of the move: server.py does not answer the agents group any
    more."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    assert 'path == "/api/agents/activity"' not in src
    assert 'path == "/api/agents/create"' not in src
    assert 'path == "/api/agents/run"' not in src
    assert 'path.startswith("/api/agents/")' not in src
    for gone in ("_agent_memory_handler", "_agent_memory_action", "_agent_trigger_handler",
                 "_agent_trigger_action", "_agent_logs_handler", "_agent_wake_handler",
                 "_agent_activity", "_agent_stream", "_activity_stream", "_agent_tools",
                 "_agent_tool_bind", "_agent_tool_unbind", "_agent_create", "_agent_run"):
        assert f"def {gone}" not in src, gone
        assert f"self.{gone}(" not in src, gone


# ── the agent itself ──────────────────────────────────────────────────────

def test_the_agent_answers_who_it_is(server, db):
    """GET /api/agents/<id> — the agent, the same row as /api/members/<id>."""
    mid = _agent(db)
    st, body, ctype = _req(server(), f"/api/agents/{mid}")
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["id"] == mid
    assert data["name"] == "alex"
    assert data["role"] == "agent"


def test_an_agent_that_does_not_exist_is_a_404(server, db):
    st, body, ctype = _req(server(), "/api/agents/424242")
    assert st == 404
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "not found"


def test_an_id_that_is_not_a_number_is_a_400(server, db):
    """The old chain read the id out of the path first: "bad id"."""
    st, body, ctype = _req(server(), "/api/agents/northwind")
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "bad id"


# ── what it remembers ─────────────────────────────────────────────────────

def test_the_memory_of_the_agent_is_listed(server, db):
    mid = _agent(db)
    db.add_agent_memory(mid, "northwind ships on friday")
    st, body, ctype = _req(server(), f"/api/agents/{mid}/memory")
    assert st == 200
    assert ctype == "application/json"
    rows = json.loads(body)["rows"]
    assert [r["content"] for r in rows] == ["northwind ships on friday"]


def test_the_memory_can_be_searched(server, db):
    mid = _agent(db)
    db.add_agent_memory(mid, "northwind ships on friday")
    db.add_agent_memory(mid, "alex prefers short answers")
    st, body, _ = _req(server(), f"/api/agents/{mid}/memory?q=northwind")
    assert st == 200
    rows = json.loads(body)["rows"]
    assert [r["content"] for r in rows] == ["northwind ships on friday"]


def test_a_memory_is_added_and_logged(server, db):
    """POST /api/agents/<id>/memory — and the log says it happened."""
    mid = _agent(db)
    st, body, ctype = _req(server(), f"/api/agents/{mid}/memory", "POST",
                            {"content": "alex remembers northwind", "importance": 9})
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["ok"] is True and data["id"]
    rows = db.list_agent_memory(mid)
    assert [r["content"] for r in rows] == ["alex remembers northwind"]
    logs = db.list_agent_logs(mid)
    assert any(r["action"] == "memory_add" for r in logs)


def test_a_memory_without_content_is_a_400(server, db):
    mid = _agent(db)
    st, body, ctype = _req(server(), f"/api/agents/{mid}/memory", "POST", {"content": "  "})
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "content is required"


def test_a_memory_is_edited_and_forgotten(server, db):
    mid = _agent(db)
    mem = db.add_agent_memory(mid, "the old note")
    st, body, _ = _req(server(), f"/api/agents/{mid}/memory/{mem}", "PUT",
                        {"content": "the new note"})
    assert st == 200
    assert json.loads(body)["ok"] is True
    assert db.get_agent_memory(mem)["content"] == "the new note"
    st, body, _ = _req(server(), f"/api/agents/{mid}/memory/{mem}", "DELETE")
    assert st == 200
    assert db.get_agent_memory(mem) is None


def test_the_memory_of_another_agent_is_not_writable(server, db):
    """The memory id is a global row id: the memory must belong to THIS
    agent (the fix of 2026-10-23)."""
    alex = _agent(db, "alex")
    northwind = _agent(db, "northwind")
    mem = db.add_agent_memory(northwind, "the secret of northwind")
    st, body, ctype = _req(server(), f"/api/agents/{alex}/memory/{mem}", "PUT",
                            {"content": "stolen"})
    assert st == 404
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "not found"
    # Northwind's memory is untouched.
    assert db.get_agent_memory(mem)["content"] == "the secret of northwind"
    # And it cannot be deleted either.
    st, _, _ = _req(server(), f"/api/agents/{alex}/memory/{mem}", "DELETE")
    assert st == 404
    assert db.get_agent_memory(mem) is not None


def test_a_memory_that_is_not_a_number_is_a_400(server, db):
    mid = _agent(db)
    st, body, ctype = _req(server(), f"/api/agents/{mid}/memory/northwind", "PUT", {"content": "x"})
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "bad memory id"


def test_a_read_on_the_memory_of_one_item_is_a_405(server, db):
    """Before the move the chain reached the writer and the writer refused
    the method."""
    mid = _agent(db)
    mem = db.add_agent_memory(mid, "a note")
    st, body, ctype = _req(server(), f"/api/agents/{mid}/memory/{mem}")
    assert st == 405
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "method not allowed"


# ── what wakes it up ──────────────────────────────────────────────────────

def test_the_triggers_of_the_agent_are_listed(server, db):
    mid = _agent(db)
    db.add_trigger(mid, "cron", "*/5 * * * *", prompt="check northwind")
    st, body, ctype = _req(server(), f"/api/agents/{mid}/triggers")
    assert st == 200
    assert ctype == "application/json"
    rows = json.loads(body)["rows"]
    assert [r["kind"] for r in rows] == ["cron"]


def test_a_trigger_is_added_edited_and_removed(server, db):
    mid = _agent(db)
    st, body, ctype = _req(server(), f"/api/agents/{mid}/triggers", "POST",
                            {"kind": "cron", "spec": "0 9 * * *", "prompt": "check northwind"})
    assert st == 200
    assert ctype == "application/json"
    tid = json.loads(body)["id"]
    st, body, _ = _req(server(), f"/api/agents/{mid}/triggers/{tid}", "PUT", {"enabled": False})
    assert st == 200
    assert json.loads(body)["ok"] is True
    assert db.list_triggers(agent_id=mid) == []
    st, _, _ = _req(server(), f"/api/agents/{mid}/triggers/{tid}", "DELETE")
    assert st == 200
    assert db.list_triggers(agent_id=mid) == []


def test_a_trigger_of_another_kind_is_a_400(server, db):
    mid = _agent(db)
    st, body, ctype = _req(server(), f"/api/agents/{mid}/triggers", "POST",
                            {"kind": "whenever", "spec": "* * * * *"})
    assert st == 400
    assert ctype == "application/json"
    assert "kind" in json.loads(body)["error"]


def test_a_trigger_that_is_not_a_number_is_a_400(server, db):
    mid = _agent(db)
    st, body, ctype = _req(server(), f"/api/agents/{mid}/triggers/northwind", "PUT", {"enabled": False})
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "bad trigger id"


def test_a_read_on_one_trigger_is_a_405(server, db):
    mid = _agent(db)
    tid = db.add_trigger(mid, "cron", "*/5 * * * *")
    st, body, ctype = _req(server(), f"/api/agents/{mid}/triggers/{tid}")
    assert st == 405
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "method not allowed"


# ── what it did ───────────────────────────────────────────────────────────

def test_the_logs_of_the_agent_are_listed(server, db):
    mid = _agent(db)
    db.log_agent_action(mid, "wake", summary="alex woke up")
    st, body, ctype = _req(server(), f"/api/agents/{mid}/logs")
    assert st == 200
    assert ctype == "application/json"
    rows = json.loads(body)["rows"]
    assert [r["summary"] for r in rows] == ["alex woke up"]


def test_the_logs_can_be_filtered_by_action(server, db):
    mid = _agent(db)
    db.log_agent_action(mid, "wake", summary="alex woke up")
    db.log_agent_action(mid, "memory_add", summary="alex remembered")
    st, body, _ = _req(server(), f"/api/agents/{mid}/logs?action=memory_add")
    assert st == 200
    rows = json.loads(body)["rows"]
    assert [r["action"] for r in rows] == ["memory_add"]


def test_the_activity_of_every_agent_is_listed(server, db):
    alex = _agent(db, "alex")
    northwind = _agent(db, "northwind")
    db.log_agent_action(alex, "wake", summary="alex woke up")
    db.log_agent_action(northwind, "wake", summary="northwind woke up")
    st, body, ctype = _req(server(), "/api/agents/activity")
    assert st == 200
    assert ctype == "application/json"
    rows = json.loads(body)["rows"]
    assert {r["agent_name"] for r in rows} == {"alex", "northwind"}


def test_the_activity_of_every_agent_is_not_a_number_of_hours(server, db):
    """A bad "hours" is the default, not an error."""
    st, body, _ = _req(server(), "/api/agents/activity?hours=northwind")
    assert st == 200
    assert json.loads(body)["rows"] == []


# ── the tools bound to it ─────────────────────────────────────────────────

def test_the_tools_of_the_agent_are_listed(server, db):
    mid = _agent(db)
    st, body, ctype = _req(server(), f"/api/agents/{mid}/tools")
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["bound"] == []
    assert data["available"] == []


def test_a_tool_is_bound_and_unbound(server, db):
    mid = _agent(db)
    st, body, ctype = _req(server(), f"/api/agents/{mid}/tools", "POST",
                            {"server": "northwind", "tool": "search"})
    assert st == 200
    assert ctype == "application/json"
    assert json.loads(body)["ok"] is True
    assert [t["tool_name"] for t in db.list_agent_tools(mid)] == ["search"]
    st, body, _ = _req(server(), f"/api/agents/{mid}/tools", "DELETE",
                        {"server": "northwind", "tool": "search"})
    assert st == 200
    assert db.list_agent_tools(mid) == []


def test_binding_a_tool_without_a_server_is_a_400(server, db):
    mid = _agent(db)
    st, body, ctype = _req(server(), f"/api/agents/{mid}/tools", "POST", {"tool": "search"})
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "server and tool required"


def test_unbinding_a_tool_that_is_not_bound_is_a_404(server, db):
    mid = _agent(db)
    st, body, ctype = _req(server(), f"/api/agents/{mid}/tools", "DELETE",
                            {"server": "northwind", "tool": "search"})
    assert st == 404
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "not bound"


# ── the two local-only writes ─────────────────────────────────────────────

def test_an_agent_is_created(server, db):
    st, body, ctype = _req(server(), "/api/agents/create", "POST", {"name": "northwind"})
    assert st == 200
    assert ctype == "application/json"
    new_id = json.loads(body)["id"]
    assert db.get_member(new_id)["name"] == "northwind"


def test_creating_an_agent_without_a_name_is_a_400(server, db):
    st, body, ctype = _req(server(), "/api/agents/create", "POST", {"name": " "})
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "name required"


def test_creating_an_agent_is_local_only(server, db):
    """It spends the provider's tokens: only the machine may do it."""
    st, body, ctype = _req(server(peer="192.168.50.7"), "/api/agents/create", "POST",
                            {"name": "northwind"})
    assert st == 403
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "local only"


def test_running_an_agent_is_local_only(server, db):
    mid = _agent(db)
    st, body, ctype = _req(server(peer="192.168.50.7"), "/api/agents/run", "POST", {"id": mid})
    assert st == 403
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "local only"


def test_running_an_agent_without_an_id_is_a_400(server, db):
    st, body, ctype = _req(server(), "/api/agents/run", "POST", {})
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "id required"


# ── the corners of the old chain ──────────────────────────────────────────

def test_a_read_on_the_wake_is_a_405(server, db):
    mid = _agent(db)
    st, body, ctype = _req(server(), f"/api/agents/{mid}/wake")
    assert st == 405
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "method not allowed"


def test_a_path_that_is_not_one_of_the_groups_is_a_404(server, db):
    """The words of the old chain: "unknown agent subpath" for the reads and
    the writes it dispatched itself, "unknown subpath" for the two it did
    not."""
    mid = _agent(db)
    st, body, ctype = _req(server(), f"/api/agents/{mid}/northwind")
    assert st == 404
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "unknown agent subpath"
    st, body, ctype = _req(server(), f"/api/agents/{mid}/northwind", "PUT", {"a": 1})
    assert st == 404
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "unknown subpath"
    st, body, ctype = _req(server(), f"/api/agents/{mid}/northwind", "DELETE")
    assert st == 404
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "unknown subpath"


def test_a_path_that_is_not_one_of_the_groups_still_reads_the_id(server, db):
    """The id comes first: a path that does not start with a number is a 400
    "bad id", not a 404."""
    st, body, ctype = _req(server(), "/api/agents/northwind/whatever")
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "bad id"


# ── the paths of the other modules under /api/agents/ ─────────────────────

def test_the_duties_of_the_agents_are_still_answered(server, db):
    """The duties live in their own module (routes_duty): the catch-all of
    the agents group must not swallow them."""
    st, body, ctype = _req(server(), "/api/agents/duties")
    assert st == 200
    assert ctype.startswith("application/json")
    assert "duties" in json.loads(body)


def test_the_skill_packs_of_an_agent_are_still_answered(server, db):
    """The skill packs live in their own module (routes_agent_skills)."""
    mid = _agent(db)
    st, body, ctype = _req(server(), f"/api/agents/{mid}/skills")
    assert st == 200
    assert ctype.startswith("application/json")
    assert json.loads(body)["agent_id"] == mid


def test_putting_an_agent_on_shift_is_still_answered(server, db):
    """The shift lives in its own module (routes_duty), under the same
    prefix."""
    mid = _agent(db, "alex", role="cto")
    st, body, ctype = _req(server(), f"/api/agents/{mid}/shift", "POST", {"enabled": True})
    assert st == 200
    assert ctype.startswith("application/json")
    assert json.loads(body)["ok"] is True


# ── the same security ─────────────────────────────────────────────────────

def test_the_reads_need_a_session_from_outside(server, db):
    """Before the move these were ordinary GETs: from another machine they
    need a session, and they still do."""
    mid = _agent(db)
    base = server(peer="192.168.50.7")
    for path in (f"/api/agents/{mid}", f"/api/agents/{mid}/memory", f"/api/agents/{mid}/triggers",
                 f"/api/agents/{mid}/logs", "/api/agents/activity"):
        st, _, _ = _req(base, path)
        assert st == 401, (path, st)
    # From the machine itself there is nothing to ask for.
    for path in (f"/api/agents/{mid}", f"/api/agents/{mid}/memory", "/api/agents/activity"):
        st, _, _ = _req(server(), path)
        assert st == 200, (path, st)


def test_the_writes_need_a_session_from_outside(server, db):
    """The writes keep the session + CSRF gate every write has."""
    mid = _agent(db)
    mem = db.add_agent_memory(mid, "a note")
    base = server(peer="192.168.50.7")
    st, _, _ = _req(base, f"/api/agents/{mid}/memory", "POST", {"content": "x"})
    assert st == 401
    st, _, _ = _req(base, f"/api/agents/{mid}/memory/{mem}", "PUT", {"content": "x"})
    assert st == 401
    st, _, _ = _req(base, f"/api/agents/{mid}/memory/{mem}", "DELETE")
    assert st == 401

"""The projects group, out of the monolith (task #21).

``/api/projects``, ``/api/project`` and ``/api/project_report`` moved from
server.py's if/elif onto the shared route registry
(``ops_dashboard/routes_projects.py``). This file pins what the move must not
change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies (the JSON is
  still the indented one, the errors are still the same bytes);
* the same security: a GET from outside the machine needs a session, exactly
  as before the move.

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

PROJECT_ROUTES = (
    ("GET", "/api/projects"),
    ("GET", "/api/project"),
    ("GET", "/api/project_report"),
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
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "projects.db")
    _db.init_db()
    return _db


@pytest.fixture()
def registry(tmp_path, monkeypatch):
    """Two fictional projects. The registry of the app ships empty, and the
    lookup of a repository by name must not reach the real home directory."""
    from ops_dashboard import projects
    from ops_dashboard.indexers import repos

    repo = tmp_path / "northwind"
    repo.mkdir()
    monkeypatch.setattr(repos, "HOME", tmp_path)
    monkeypatch.setattr(repos, "WORKSPACE", tmp_path / "workspace")
    monkeypatch.setattr(projects, "PROJECTS", [
        projects.Project(key="northwind", name="Northwind", aliases=["northwind"],
                         repo_paths=[str(repo)], url_names=["northwind"]),
        projects.Project(key="alex", name="Alex", aliases=["alex"]),
    ])
    return projects.PROJECTS


@pytest.fixture()
def server(db, registry, tmp_path, monkeypatch):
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


def _get(base: str, path: str):
    req = urllib.request.Request(f"{base}{path}", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_project_routes_are_registered():
    """The group left server.py: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in PROJECT_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_projects_group_back():
    """The point of the move: server.py does not answer the projects any more."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    assert 'path == "/api/projects"' not in src
    assert 'path == "/api/project"' not in src
    assert 'path == "/api/project_report"' not in src
    assert "projects.all_projects_summary()" not in src


# ── the same answers as before ────────────────────────────────────────────

def test_the_list_of_projects(server, registry):
    st, body, ctype = _get(server(), "/api/projects")
    assert st == 200
    assert ctype == "application/json"
    rows = json.loads(body)
    assert [r["key"] for r in rows] == ["northwind", "alex"]
    # The serialization is the one of before the move: indented, not compact.
    assert body == json.dumps(rows, ensure_ascii=False, default=str, indent=2).encode()


def test_the_rollup_of_one_project(server, registry):
    st, body, ctype = _get(server(), "/api/project?name=northwind")
    assert st == 200
    assert ctype == "application/json"
    roll = json.loads(body)
    assert roll["project"]["key"] == "northwind"
    assert roll["project"]["name"] == "Northwind"
    # The repository of the project is on disk, so the rollup knows about it.
    assert [r["name"] for r in roll["repos"]] == ["northwind"]
    assert body == json.dumps(roll, ensure_ascii=False, default=str, indent=2).encode()


def test_the_rollup_without_a_name_is_refused(server, registry):
    st, body, ctype = _get(server(), "/api/project")
    assert st == 400
    assert ctype == "application/json"
    assert body == b'{"error":"missing name"}'


def test_the_rollup_of_a_project_that_does_not_exist_is_not_found(server, registry):
    st, body, _ = _get(server(), "/api/project?name=nothing-here")
    assert st == 404
    assert body == b'{"error":"not found"}'


def test_the_report_of_a_project_is_markdown(server, registry):
    st, body, ctype = _get(server(), "/api/project_report?key=northwind")
    assert st == 200
    assert ctype == "text/markdown; charset=utf-8"
    text = body.decode("utf-8")
    assert text.startswith("# Northwind — Status report")
    assert "## URLs" in text and "## Repositories" in text
    assert "northwind" in text


def test_the_report_without_a_key_is_refused(server, registry):
    st, body, _ = _get(server(), "/api/project_report")
    assert st == 400
    assert body == b'{"error":"key required"}'


def test_the_report_of_a_project_that_does_not_exist_is_not_found(server, registry):
    st, body, _ = _get(server(), "/api/project_report?key=nothing-here")
    assert st == 404
    assert body == b'{"error":"not found"}'


# ── the same security: a GET needs a session from outside ─────────────────

def test_the_project_routes_are_not_public(server, registry):
    """Before the move these were ordinary GETs: from another machine they
    need a session, and they still do."""
    base = server(peer="192.168.50.7")
    for path in ("/api/projects", "/api/project?name=northwind",
                 "/api/project_report?key=northwind"):
        st, _, _ = _get(base, path)
        assert st == 401, (path, st)
    # From the machine itself there is nothing to ask for.
    for path in ("/api/projects", "/api/project?name=northwind",
                 "/api/project_report?key=northwind"):
        st, _, _ = _get(server(), path)
        assert st == 200, (path, st)

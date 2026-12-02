"""The health and the stats group, out of the monolith (task #30).

``/api/health`` (and its alias ``/health``), ``/api/stats``,
``/api/status.json`` and ``/status`` moved onto the shared route registry
(``ops_dashboard/routes_health.py``). This file pins what the move must not
change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies (the health
  check still answers 503 when the database cannot be reached, the stats are
  still the compact JSON the dashboard reads, and the status JSON still
  publishes itself with ``Access-Control-Allow-Origin: *``);
* the same security: the health check is still a public GET that may be read
  from anywhere, and the rest still needs a session from outside the machine.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

HEALTH_ROUTES = (
    ("GET", "/api/health"),
    ("GET", "/health"),
    ("GET", "/api/stats"),
    ("GET", "/api/status.json"),
    ("GET", "/status"),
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
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "health.db")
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


def _req(base: str, path: str, method: str = "GET"):
    req = urllib.request.Request(f"{base}{path}", method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type"), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type"), e.headers


def _cache_control(headers) -> str:
    """Every Cache-Control the answer carries: the server writes one of its
    own and the route may add another."""
    return "; ".join(headers.get_all("Cache-Control") or [])


def _seed_url(db, name: str, *, ok: int = 1, checked_at: int | None = None) -> None:
    """One URL the app watches, with its last check."""
    from ops_dashboard.indexers import live_urls

    live_urls.ensure_schema()
    now = int(time.time())
    checked_at = checked_at if checked_at is not None else now
    with db.db() as conn:
        conn.execute(
            "INSERT INTO live_urls (name, url, project, kind, checked_at, status_code, ok, latency_ms)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (name, f"https://{name}.example", name, "site", checked_at,
             200 if ok else 0, ok, 120))
        conn.execute(
            "INSERT INTO live_url_checks (name, url, project, kind, checked_at, status_code, ok,"
            " latency_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (name, f"https://{name}.example", name, "site", checked_at,
             200 if ok else 0, ok, 120))


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_health_routes_are_registered():
    """The group left the if/elif chain: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in HEALTH_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_health_group_back():
    """The point of the move: server.py does not answer the health group any
    more."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    assert 'path == "/api/status.json"' not in src
    assert 'path == "/status"' not in src
    assert "def _status_json" not in src
    assert "def _status_page" not in src
    assert "self._status_json()" not in src
    assert "self._status_page()" not in src


# ── the health check ──────────────────────────────────────────────────────

def test_the_health_check_answers_the_state_of_the_app(server, db):
    st, body, ctype, _ = _req(server(), "/api/health")
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["ok"] is True
    assert data["db"] is True
    assert data["service"] == "conductloop"
    # The version of the code and the version of the schema, for observability.
    assert isinstance(data["version"], str) and data["version"]
    assert isinstance(data["schema_version"], int)
    assert isinstance(data["ts"], int)


def test_the_health_check_answers_the_same_under_its_alias(server, db):
    """/health is the same answer as /api/health: the health checks of the
    outside world ask for one and the other."""
    base = server()
    st_a, body_a, ctype_a, _ = _req(base, "/api/health")
    st_b, body_b, ctype_b, _ = _req(base, "/health")
    assert st_a == st_b == 200
    assert ctype_a == ctype_b == "application/json"
    data_a, data_b = json.loads(body_a), json.loads(body_b)
    assert set(data_a) == set(data_b)
    assert data_a["service"] == data_b["service"] == "conductloop"


def test_the_health_check_is_a_503_when_the_database_is_dead(server, db, monkeypatch):
    """A server stuck with a dead database must not look 'up': the same 503
    as before the move."""
    def _boom():
        raise RuntimeError("the database of northwind is not there")

    monkeypatch.setattr(db, "get_connection", _boom)
    st, body, ctype, _ = _req(server(), "/api/health")
    assert st == 503
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["ok"] is False
    assert data["db"] is False
    assert data["schema_version"] is None
    # The rest of the answer is still there: the version does not need the DB.
    assert data["service"] == "conductloop"
    assert isinstance(data["version"], str)


def test_the_health_check_echoes_the_instance_of_the_desktop_app(server, db, monkeypatch):
    """The desktop shell waits for its instance id in the body of the health
    check: it is echoed in full, and only when the app token is there."""
    instance = "ab" * 32
    monkeypatch.setenv("CONDUCTLOOP_INSTANCE_ID", instance)
    monkeypatch.setenv("CONDUCTLOOP_APP_TOKEN", "t" * 64)
    st, body, _, _ = _req(server(), "/api/health")
    assert st == 200
    assert json.loads(body)["instance"] == instance


def test_the_health_check_hides_the_instance_without_the_app_token(server, db, monkeypatch):
    """Without the app token there is no privileged origin to protect, so the
    instance is not published."""
    monkeypatch.setenv("CONDUCTLOOP_INSTANCE_ID", "ab" * 32)
    monkeypatch.delenv("CONDUCTLOOP_APP_TOKEN", raising=False)
    st, body, _, _ = _req(server(), "/api/health")
    assert st == 200
    assert "instance" not in json.loads(body)


# ── the stats ─────────────────────────────────────────────────────────────

def test_the_stats_are_the_counters_of_the_library(server, db):
    """What the library holds: the documents, by source, and the last runs."""
    db.upsert_document(source="alex", path="alex/plan.md", title="The plan of alex",
                       content="the plan of northwind", metadata=None, mtime=1796000000, size=42)
    db.upsert_document(source="northwind", path="northwind/notes.md", title="Notes of northwind",
                       content="notes", metadata=None, mtime=1796000100, size=7)
    st, body, ctype, _ = _req(server(), "/api/stats")
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["total"] == 2
    sources = {row["source"] for row in data["per_source"]}
    assert sources == {"alex", "northwind"}
    assert "last_runs" in data


def test_the_stats_are_empty_when_the_library_is_empty(server, db):
    """Nothing indexed yet: the counters are zero, not an error."""
    st, body, _, _ = _req(server(), "/api/stats")
    assert st == 200
    data = json.loads(body)
    assert data["total"] == 0
    assert data["per_source"] == []


def test_the_stats_are_the_compact_json_of_before(server, db, monkeypatch):
    """The bytes do not change: the compact JSON the dashboard reads."""
    monkeypatch.setattr(db, "stats", lambda: {"total": 1, "per_source": [], "last_runs": []})
    st, body, ctype, _ = _req(server(), "/api/stats")
    assert st == 200 and ctype == "application/json"
    assert body == json.dumps({"total": 1, "per_source": [], "last_runs": []}).encode()
    assert body != json.dumps(
        {"total": 1, "per_source": [], "last_runs": []}, default=str, indent=2).encode()


# ── the published status ──────────────────────────────────────────────────

def test_the_status_json_publishes_the_last_check_of_every_url(server, db):
    """The status the app publishes for the outside world: the last check of
    every URL it watches."""
    _seed_url(db, "northwind", ok=1, checked_at=1796000000)
    _seed_url(db, "alex", ok=0, checked_at=1796000500)
    st, body, ctype, headers = _req(server(), "/api/status.json")
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    names = [r["name"] for r in data["rows"]]
    assert sorted(names) == ["alex", "northwind"]
    # The newest check of the two is the one the page shows.
    assert data["checked_at"] == 1796000500
    # Published for the status aggregators, as before the move.
    assert headers.get("Access-Control-Allow-Origin") == "*"
    assert "no-cache" in _cache_control(headers)


def test_the_status_json_is_empty_when_nothing_is_watched(server, db):
    """No URL watched yet: an empty list, not an error."""
    st, body, _, _ = _req(server(), "/api/status.json")
    assert st == 200
    data = json.loads(body)
    assert data["rows"] == []
    assert data["checked_at"] == 0


def test_the_status_page_is_served(server, db):
    """The page that reads that JSON for a human."""
    st, body, ctype, headers = _req(server(), "/status")
    assert st == 200
    assert ctype == "text/html"
    assert b"<html" in body.lower()
    assert "no-cache" in _cache_control(headers)


def test_the_status_page_is_a_404_when_it_is_not_there(server, db, monkeypatch, tmp_path):
    """A build without the page answers 404, as before the move."""
    from ops_dashboard import routes_health

    monkeypatch.setattr(routes_health, "STATIC_DIR", tmp_path / "empty")
    st, body, ctype, _ = _req(server(), "/status")
    assert st == 404
    assert ctype == "text/plain"
    assert body == b"status page not found"


# ── the same methods: only GETs here ─────────────────────────────────────

def test_the_group_does_not_answer_a_write(server, db):
    """Before the move only a GET was answered here: a POST is a 404, and it
    still is."""
    for path in ("/api/health", "/health", "/api/stats", "/api/status.json"):
        st, _, _, _ = _req(server(), path, method="POST")
        assert st == 404, (path, st)


# ── the same security ─────────────────────────────────────────────────────

def test_the_health_check_may_be_read_from_anywhere(server, db):
    """Before the move these two were public GETs: the health checks of the
    outside world read them without a session, and they still do."""
    base = server(peer="192.168.50.7")
    for path in ("/api/health", "/health"):
        st, body, _, _ = _req(base, path)
        assert st == 200, (path, st)
        assert json.loads(body)["service"] == "conductloop"


def test_the_stats_need_a_session_from_outside(server, db):
    """Before the move this was an ordinary GET: from another machine it
    needs a session, and it still does."""
    base = server(peer="192.168.50.7")
    for path in ("/api/stats", "/api/status.json", "/status"):
        st, _, _, _ = _req(base, path)
        assert st == 401, (path, st)
    # From the machine itself there is nothing to ask for.
    for path in ("/api/stats", "/api/status.json", "/status"):
        st, _, _, _ = _req(server(), path)
        assert st == 200, (path, st)

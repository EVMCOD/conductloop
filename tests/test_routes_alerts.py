"""The alerts group, out of the monolith (task #28).

``/api/alerts`` and ``/api/anomalies`` moved from server.py's if/elif onto the
shared route registry (``ops_dashboard/routes_alerts.py``). This file pins
what the move must not change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies (the JSON is
  still the compact one, not the indented one of the other groups);
* the same security: a GET from outside the machine needs a session, exactly
  as before the move.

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

ALERT_ROUTES = (
    ("GET", "/api/alerts"),
    ("GET", "/api/anomalies"),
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
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "alerts.db")
    _db.init_db()
    return _db


@pytest.fixture()
def registry(monkeypatch):
    """Two fictional projects. The registry of the app is read from the disk
    of the machine, so the detector must not see the real one here."""
    from ops_dashboard import projects
    monkeypatch.setattr(projects, "PROJECTS", [
        projects.Project(key="northwind", name="Northwind", aliases=["northwind"]),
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


def _req(base: str, path: str, method: str = "GET"):
    req = urllib.request.Request(f"{base}{path}", method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _seed_down_url(db) -> None:
    """One URL that stopped answering: the last two checks failed."""
    from ops_dashboard.indexers import live_urls

    live_urls.ensure_schema()
    now = int(time.time())
    with db.db() as conn:
        conn.execute(
            "INSERT INTO live_urls (name, url, project, kind, checked_at, status_code, ok, latency_ms)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("northwind", "https://northwind.example", "northwind", "site", now, 0, 0, 0))
        for offset in (600, 60):
            conn.execute(
                "INSERT INTO live_url_checks (name, url, project, kind, checked_at, status_code, ok,"
                " latency_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("northwind", "https://northwind.example", "northwind", "site",
                 now - offset, 0, 0, 0))


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_alert_routes_are_registered():
    """The group left server.py: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in ALERT_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_alerts_group_back():
    """The point of the move: server.py does not answer the alerts any more."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    assert 'path == "/api/anomalies"' not in src
    assert 'path == "/api/alerts"' not in src
    assert "def _anomalies_api" not in src
    assert "self._anomalies_api()" not in src


# ── the same answers as before ────────────────────────────────────────────

def test_the_alerts_are_the_ones_the_detector_found(server, db):
    _seed_down_url(db)
    st, body, ctype = _req(server(), "/api/alerts")
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    # The URL that stopped answering is an alert, and it is a serious one.
    names = [a.get("name") for a in data["anomalies"]]
    assert "northwind" in names
    alert = next(a for a in data["anomalies"] if a.get("name") == "northwind")
    assert alert["severity"] == "high"
    assert alert["kind"] == "url_health"
    assert "northwind" in alert["message"]
    # The counts of the answer are the counts of the alerts.
    assert data["count"] == len(data["anomalies"])
    assert data["by_severity"]["high"] >= 1
    assert isinstance(data["checked_at"], int)


def test_the_alerts_are_answered_under_the_old_name_too(server, db):
    """The dashboard has always read /api/anomalies: it still answers, with
    the same thing."""
    _seed_down_url(db)
    st, body, ctype = _req(server(), "/api/anomalies")
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert [a.get("name") for a in data["anomalies"]] == ["northwind"]
    assert data["count"] == 1


def test_the_two_names_answer_the_same(server, db):
    """Both names are the same answer: the same keys, the same alerts."""
    _seed_down_url(db)
    base = server()
    st_a, body_a, _ = _req(base, "/api/alerts")
    st_b, body_b, _ = _req(base, "/api/anomalies")
    assert st_a == st_b == 200
    data_a, data_b = json.loads(body_a), json.loads(body_b)
    assert set(data_a) == set(data_b)
    assert data_a["anomalies"] == data_b["anomalies"]
    assert data_a["count"] == data_b["count"]


def test_the_answer_is_the_json_of_before(server, db, monkeypatch):
    """The bytes do not change: the compact JSON the dashboard reads, not the
    indented one of the other groups."""
    from ops_dashboard.indexers import anomalies

    payload = dict(
        checked_at=1796000000,
        anomalies=[dict(kind="url_health", severity="high", name="northwind",
                        message="URL northwind unhealthy: no response")],
        count=1,
        by_severity=dict(high=1, medium=0, info=0),
    )
    monkeypatch.setattr(anomalies, "detect_recent_anomalies", lambda: payload)
    st, body, ctype = _req(server(), "/api/alerts")
    assert st == 200 and ctype == "application/json"
    assert body == json.dumps(payload, default=str).encode()
    # Not the indented serialization of the other groups.
    assert body != json.dumps(payload, default=str, indent=2).encode()


def test_there_are_no_alerts_when_everything_is_fine(server, db):
    """Nothing wrong, nothing to say: an empty list, not an error."""
    st, body, _ = _req(server(), "/api/alerts")
    assert st == 200
    data = json.loads(body)
    assert data["anomalies"] == []
    assert data["count"] == 0


def test_the_alerts_do_not_answer_a_write(server, db):
    """Before the move only a GET was answered here: a POST was a 404, and
    it still is."""
    st, _, _ = _req(server(), "/api/alerts", method="POST")
    assert st == 404
    st, _, _ = _req(server(), "/api/anomalies", method="POST")
    assert st == 404


# ── the same security: a GET needs a session from outside ─────────────────

def test_the_alert_routes_are_not_public(server, db):
    """Before the move these were ordinary GETs: from another machine they
    need a session, and they still do."""
    base = server(peer="192.168.50.7")
    for path in ("/api/alerts", "/api/anomalies"):
        st, _, _ = _req(base, path)
        assert st == 401, (path, st)
    # From the machine itself there is nothing to ask for.
    for path in ("/api/alerts", "/api/anomalies"):
        st, _, _ = _req(server(), path)
        assert st == 200, (path, st)

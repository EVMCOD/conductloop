"""The URL-health group, out of the monolith (task #20).

``/api/urls``, ``/api/urls/changes``, ``/api/url_changes`` and the SSE of
``/api/urls/stream`` moved from server.py's if/elif onto the shared route
registry (``ops_dashboard/routes_urls.py``). This file pins what the move must
not change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies;
* the same security: a GET from outside the machine needs a session, exactly
  as before the move.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import io
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

URL_ROUTES = (
    ("GET", "/api/urls"),
    ("GET", "/api/urls/changes"),
    ("GET", "/api/urls/stream"),
    ("GET", "/api/url_changes"),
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
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "urls.db")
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


def _get(base: str, path: str):
    req = urllib.request.Request(f"{base}{path}", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _seed(db) -> None:
    """One URL that was down and came back, with its history."""
    from ops_dashboard.indexers import live_urls

    live_urls.ensure_schema()
    now = int(time.time())
    with db.db() as conn:
        conn.execute(
            "INSERT INTO live_urls (name, url, project, kind, checked_at, status_code, ok, latency_ms)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("northwind", "https://northwind.example", "northwind", "site", now, 200, 1, 42))
        # The history: it was down, then it answered again.
        for offset, ok, code in ((600, 0, 500), (60, 1, 200)):
            conn.execute(
                "INSERT INTO live_url_checks (name, url, project, kind, checked_at, status_code, ok,"
                " latency_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("northwind", "https://northwind.example", "northwind", "site",
                 now - offset, code, ok, 900 if not ok else 40))
        # A change of today and one of ten days ago.
        conn.execute(
            "INSERT INTO url_changes (url_name, from_status, to_status, status_code, latency_ms,"
            " changed_at, notified) VALUES (?, ?, ?, ?, ?, ?, 0)",
            ("northwind", "ok", "fail", 500, 900, now - 10 * 24 * 3600))
    db.record_url_change("northwind", "fail", "ok", status_code=200, latency_ms=42)


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_url_routes_are_registered():
    """The group left server.py: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in URL_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_url_group_back():
    """The point of the move: server.py does not answer the URLs any more."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    assert 'path == "/api/urls"' not in src
    assert 'path == "/api/urls/changes"' not in src
    assert 'path == "/api/urls/stream"' not in src
    assert 'path == "/api/url_changes"' not in src
    assert "def _live_urls_stream" not in src


# ── the same answers as before ────────────────────────────────────────────

def test_the_live_snapshot_of_the_urls(server, db):
    _seed(db)
    st, body = _get(server(), "/api/urls")
    assert st == 200
    rows = json.loads(body)
    assert [r["name"] for r in rows] == ["northwind"]
    assert rows[0]["ok"] == 1 and rows[0]["status_code"] == 200


def test_the_change_of_every_url_since_its_last_check(server, db):
    _seed(db)
    st, body = _get(server(), "/api/urls/changes")
    assert st == 200
    rows = json.loads(body)
    assert [r["name"] for r in rows] == ["northwind"]
    # It was down a minute ago and answers now: it recovered.
    assert rows[0]["delta"] == "recovered"
    assert rows[0]["prev_ok"] is False and rows[0]["ok"] is True


def test_the_changes_of_the_last_days_are_listed(server, db):
    _seed(db)
    st, body = _get(server(), "/api/url_changes")
    assert st == 200
    data = json.loads(body)
    # The default window is a week: the change of ten days ago is outside it.
    assert [r["url_name"] for r in data["rows"]] == ["northwind"]
    assert data["rows"][0]["to_status"] == "ok"


def test_the_changes_honour_the_hours_and_the_limit(server, db):
    _seed(db)
    # A wider window brings the old change back.
    st, body = _get(server(), "/api/url_changes?hours=720")
    assert st == 200 and len(json.loads(body)["rows"]) == 2
    # A broken number falls back to the default instead of failing.
    st, body = _get(server(), "/api/url_changes?hours=abc&limit=abc")
    assert st == 200 and len(json.loads(body)["rows"]) == 1


# ── the stream ────────────────────────────────────────────────────────────

class _FakeHandler:
    """Just enough of the request handler to read the SSE it writes."""

    command = "GET"

    def __init__(self) -> None:
        self.status: int | None = None
        self.headers: list[tuple[str, str]] = []
        self.wfile = io.BytesIO()

    def send_response(self, code: int) -> None:
        self.status = code

    def send_header(self, key: str, value: str) -> None:
        self.headers.append((key, value))

    def end_headers(self) -> None:
        pass

    def _send(self, status, body, content_type="text/html", headers=None) -> None:
        self.status = status
        self.wfile = io.BytesIO(body)


def test_the_stream_sends_the_snapshot_and_keeps_going(monkeypatch, db):
    """The first event is the state of the URLs; then it waits for the next
    check. The wait is cut short here: the test does not wait five minutes."""
    from ops_dashboard import routes_urls

    _seed(db)
    slept: list[float] = []

    class _Time:
        @staticmethod
        def sleep(seconds: float) -> None:
            slept.append(seconds)
            raise RuntimeError("the test does not wait for the next check")

    monkeypatch.setattr(routes_urls, "time", _Time)
    handler = _FakeHandler()
    routes_urls.urls_stream(handler)
    assert handler.status == 200
    assert ("Content-Type", "text/event-stream") in handler.headers
    body = handler.wfile.getvalue().decode()
    assert body.startswith("event: snapshot\ndata: ")
    assert "northwind" in body
    assert slept == [5.0]


# ── the same security: a GET needs a session from outside ─────────────────

def test_the_url_routes_are_not_public(server, db):
    """Before the move these were ordinary GETs: from another machine they
    need a session, and they still do."""
    _seed(db)
    base = server(peer="192.168.50.7")
    for path in ("/api/urls", "/api/urls/changes", "/api/url_changes"):
        st, _ = _get(base, path)
        assert st == 401, (path, st)
    # From the machine itself there is nothing to ask for.
    for path in ("/api/urls", "/api/urls/changes", "/api/url_changes"):
        st, _ = _get(server(), path)
        assert st == 200, (path, st)

"""The health and the stats group, out of the monolith (task #30, task #127).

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

On top of that (task #127), the group never answers with the traceback of the
server: every route of it, with every method and with the bodies a request
can carry (the good ones, the empty ones, the broken ones and the ones of a
path that is not a route of the group), answers with a status of its own —
200, 401, 403, 404, 503 — and never with a 500.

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

# The paths of the group: the ones that answer and the ones that do not.
GROUP_PATHS = ("/api/health", "/health", "/api/stats", "/api/status.json", "/status")

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error",
                   "TemplateNotFound", "jinja2.exceptions")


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
        httpd.daemon_threads = True
        servers.append(httpd)
        # A short poll interval: the shutdown of the server waits for it, and
        # the tests of the group are many.
        threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02},
                         daemon=True).start()
        return f"http://127.0.0.1:{port}"

    yield start
    for httpd in servers:
        httpd.shutdown()


def _req(base: str, path: str, method: str = "GET", *, raw: bytes | None = None,
         headers: dict | None = None):
    """(status, the body, the content type, the headers) of a request.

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
            return r.status, r.read(), r.headers.get("Content-Type"), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type"), e.headers


def _cache_control(headers) -> str:
    """Every Cache-Control the answer carries: the server writes one of its
    own and the route may add another."""
    return "; ".join(headers.get_all("Cache-Control") or [])


def _looks_like_a_server_error(text: str) -> bool:
    """True when the body of the answer carries the traceback of the server."""
    return any(marker in text for marker in _ERROR_MARKERS)


def _seed_url(db, name: str, *, ok: int = 1, checked_at=None) -> None:
    """One URL the app watches, with its last check."""
    from ops_dashboard.indexers import live_urls

    live_urls.ensure_schema()
    now = int(time.time())
    checked_at = now if checked_at is None else checked_at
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


# ── the same methods: only GETs here ─────────────────────────────────────

def test_the_group_does_not_answer_a_write(server, db):
    """Before the move only a GET was answered here: a write is a 404, and it
    still is — in JSON, like every answer of the group."""
    for path in GROUP_PATHS:
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            st, body, ctype, _ = _req(server(), path, method=method, raw=b"{}")
            assert st == 404, (method, path, st)
            assert ctype == "application/json", (method, path, ctype)
            assert json.loads(body) == dict(error="not found")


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


def test_a_page_of_another_origin_cannot_read_the_stats(server, db):
    """A GET of the API from a page of another origin is refused (403): the
    counters and the status of the machine are not for a foreign page."""
    st, body, ctype, _ = _req(server(), "/api/stats",
                              headers={"Origin": "https://example.invalid"})
    assert st == 403
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "forbidden_origin"
    # The health check is public: it is on the list of the public reads.
    st, _, _, _ = _req(server(), "/api/health",
                       headers={"Origin": "https://example.invalid"})
    assert st == 200


# ── the database that cannot be read is not a crash of the server ─────────

def test_the_stats_are_empty_when_the_database_cannot_be_read(server, db, monkeypatch):
    """A database that cannot be read is the empty library, not a 500: the
    sidebar asks for these counters on every visit of the dashboard."""
    def _boom():
        raise RuntimeError("the database of northwind is not there")

    monkeypatch.setattr(db, "stats", _boom)
    st, body, ctype, _ = _req(server(), "/api/stats")
    assert st == 200, (st, body[:200])
    assert ctype == "application/json"
    assert json.loads(body) == dict(total=0, per_source=[], last_runs=[])
    # The text of the failure never reaches the client.
    assert "northwind" not in body.decode("utf-8", "replace")


def test_the_status_json_is_empty_when_the_database_cannot_be_read(server, db, monkeypatch):
    """The same for the published status: a database that cannot be read is
    an empty list of watched URLs (nothing is known to be down), not a 500."""
    from ops_dashboard.indexers import live_urls

    def _boom():
        raise RuntimeError("the database of northwind is not there")

    monkeypatch.setattr(live_urls, "latest", _boom)
    st, body, ctype, _ = _req(server(), "/api/status.json")
    assert st == 200, (st, body[:200])
    assert ctype == "application/json"
    assert json.loads(body) == dict(rows=[], checked_at=0)
    assert "northwind" not in body.decode("utf-8", "replace")


def test_the_health_check_stays_up_when_the_schema_version_cannot_be_read(server, db, monkeypatch):
    """The database is alive but the version of the schema cannot be read:
    the server is alive, so it answers 200 (with no version of the schema).

    Answering 503 here would tell the desktop shell that the server is
    dead, and it would recycle a healthy one.
    """
    from ops_dashboard import migrations

    def _boom(conn):
        raise RuntimeError("the schema of northwind cannot be read")

    monkeypatch.setattr(migrations, "current_version", _boom)
    st, body, ctype, _ = _req(server(), "/api/health")
    assert st == 200, (st, body[:200])
    data = json.loads(body)
    assert data["ok"] is True
    assert data["db"] is True
    assert data["schema_version"] is None


def test_the_status_json_answers_a_row_with_a_broken_timestamp(server, db):
    """A row whose moment of the last check is not a number is not a crash of
    the server: the status still answers, and it shows the row without a
    date."""
    _seed_url(db, "northwind", ok=1, checked_at="not-a-moment")
    st, body, ctype, _ = _req(server(), "/api/status.json")
    assert st == 200, (st, body[:200])
    assert ctype == "application/json"
    data = json.loads(body)
    assert [r["name"] for r in data["rows"]] == ["northwind"]
    assert data["checked_at"] == 0


# ── the page that cannot be read ──────────────────────────────────────────

def test_the_status_page_is_a_404_when_it_cannot_be_read(server, db, monkeypatch, tmp_path):
    """A build without the page answers 404, as before the move — and so does
    a page that cannot be read (here it is a directory, not a file)."""
    from ops_dashboard import routes_health

    monkeypatch.setattr(routes_health, "STATIC_DIR", tmp_path / "empty")
    st, body, ctype, _ = _req(server(), "/status")
    assert st == 404
    assert ctype == "text/plain"
    assert body == b"status page not found"

    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "status.html").mkdir()
    monkeypatch.setattr(routes_health, "STATIC_DIR", broken)
    st, body, ctype, _ = _req(server(), "/status")
    assert st == 404, (st, body[:200])
    assert ctype == "text/plain"
    assert body == b"status page not found"


# ── the paths of the group that are not a route of it ─────────────────────

@pytest.mark.parametrize("method,path", [
    ("GET", "/api/health/extra"),
    ("GET", "/health/extra"),
    ("GET", "/api/stats/extra"),
    ("GET", "/api/status.json/extra"),
    ("GET", "/status/extra"),
    ("GET", "/api/health/1"),
    ("GET", "/api/health/../../etc/passwd"),
    ("POST", "/api/health/extra"),
    ("POST", "/api/stats/extra"),
    ("POST", "/api/status.json/extra"),
    ("POST", "/status/extra"),
    ("PUT", "/api/health/extra"),
    ("DELETE", "/api/stats/extra"),
])
def test_a_path_of_the_group_that_is_not_a_route_is_a_clean_404(server, db, method, path):
    """A path of the group that is not a route of it is a 404 in JSON.

    There is no second route under the health group, and a path that tries
    to walk out of it (a "..", a file name) is refused the same way.
    """
    st, body, ctype, _ = _req(server(), path, method=method, raw=b"{not json")
    assert st == 404, (method, path, st, body[:200])
    assert ctype == "application/json", (method, path, ctype)
    assert json.loads(body) == dict(error="not found")
    assert not _looks_like_a_server_error(body.decode("utf-8", "replace"))


# ── the bodies a request can carry ────────────────────────────────────────

@pytest.mark.parametrize("raw", [b"{}", b"", b"{not json", b'{"ok": "yes"}'])
def test_a_body_on_a_path_of_the_group_is_a_clean_answer(server, db, raw):
    """A body (a good one, an empty one, a broken one) never breaks the
    group: the routes of it only read, so a body is a clean 404 — never a
    500 and never a traceback."""
    for path in GROUP_PATHS:
        st, body, ctype, _ = _req(server(), path, method="POST", raw=raw)
        assert st == 404, (path, st)
        assert ctype == "application/json", (path, ctype)
        assert json.loads(body) == dict(error="not found")


def test_a_body_that_is_not_an_object_is_refused_before_the_group_answers(server, db):
    """A body that is not an object is refused by the guard of the request
    layer, before any route of the group runs: a clean 400, never a 500 and
    never a traceback."""
    for path in GROUP_PATHS:
        st, body, ctype, _ = _req(server(), path, method="POST", raw=b"[1, 2, 3]")
        assert st == 400, (path, st)
        assert ctype == "application/json", (path, ctype)
        assert json.loads(body)["error"] == "body must be a JSON object"


def test_the_reads_of_the_group_ignore_the_parameters_they_do_not_know(server, db):
    """A parameter the route does not know (and an empty one) is ignored:
    the answer is the same answer, not an error."""
    for path in ("/api/health", "/health", "/api/stats", "/api/status.json"):
        st, body, ctype, _ = _req(server(), f"{path}?unknown=1&also_unknown=")
        assert st == 200, (path, st, body[:200])
        assert ctype == "application/json", (path, ctype)
        assert json.loads(body) is not None


# ── the sweep: no route of the group answers with a server error ──────────

# Every route of the group, with every method and with the bodies a request
# can carry: the good ones, the empty ones, the broken ones and the ones of
# a path that is not a route of the group. The answer of each of them is a
# status and never a traceback.
SWEEP = (
    ("the health check", "GET", "/api/health", None),
    ("the health check under its alias", "GET", "/health", None),
    ("the health check with parameters", "GET", "/api/health?unknown=1", None),
    ("the stats", "GET", "/api/stats", None),
    ("the published status", "GET", "/api/status.json", None),
    ("the status page", "GET", "/status", None),
    ("the health check with a body", "POST", "/api/health", b"{}"),
    ("the health check empty", "POST", "/api/health", b""),
    ("the health check broken", "POST", "/api/health", b"{not json"),
    ("the stats with a body", "POST", "/api/stats", b'{"total": 1}'),
    ("the published status with a body", "POST", "/api/status.json", b"{}"),
    ("the status page with a body", "POST", "/status", b"{}"),
    ("the health check put", "PUT", "/api/health", b"{}"),
    ("the health check patch", "PATCH", "/health", b"{}"),
    ("the health check delete", "DELETE", "/api/health", None),
    ("a path under the group", "GET", "/api/health/1/unknown", None),
    ("a path under the group", "POST", "/api/stats/1/unknown", b"{}"),
    ("a path under the group", "DELETE", "/status/unknown", None),
)


@pytest.mark.parametrize("label,method,path,raw", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_route_of_the_group_answers_with_a_server_error(server, db, label, method, path, raw):
    """Every route of the group answers with a status and never with the
    traceback of the server: a 500 in the group is invisible — the health
    checks of the outside world and the sidebar of the dashboard ask for
    these answers on every visit."""
    st, body, ctype, _ = _req(server(), path, method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st < 500, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert not _looks_like_a_server_error(text), f"{method} {path} ({label}) leaked a traceback"
    assert ctype is not None, f"{method} {path} ({label}) answered without a content type"
    if "json" not in ctype:
        # The only page of the group is HTML: it must be a document.
        assert method == "GET" and path == "/status", (method, path, ctype)
        assert b"<html" in body.lower()
    else:
        assert json.loads(text) is not None, f"{method} {path} ({label}) answered {text[:300]}"

"""The alerts group, out of the monolith (task #28).

``/api/alerts`` and ``/api/anomalies`` moved from server.py's if/elif onto the
shared route registry (``ops_dashboard/routes_alerts.py``). This file pins
what the move must not change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies (the JSON is
  still the compact one, not the indented one of the other groups);
* the same security: a GET from outside the machine needs a session, exactly
  as before the move.

On top of that it locks in the zero-500 stability of the group: every route
of it, with every method and with the bodies a request can carry (the good
ones, the empty ones, the broken ones and the ones of an alert that does not
exist), answers with a status and never with the traceback of the server.
Every answer of the group is JSON as well, the errors and the unknown paths
included: the plain text of the generic 404 of the server is not an answer a
client of an API can read.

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

# The paths of the group that are not a route of it: the group answers a
# clean 404 (in JSON) on them, so a client that asks for a path that does
# not exist reads an answer and not the traceback of the server.
UNKNOWN_ROUTES = (
    ("GET", "/api/alerts/<rest...>"),
    ("POST", "/api/alerts/<rest...>"),
    ("PUT", "/api/alerts/<rest...>"),
    ("PATCH", "/api/alerts/<rest...>"),
    ("DELETE", "/api/alerts/<rest...>"),
    ("GET", "/api/anomalies/<rest...>"),
    ("POST", "/api/anomalies/<rest...>"),
    ("PUT", "/api/anomalies/<rest...>"),
    ("PATCH", "/api/anomalies/<rest...>"),
    ("DELETE", "/api/anomalies/<rest...>"),
)

# The group does not write: a write on its paths is a clean 404.
WRITE_ROUTES = (
    ("POST", "/api/alerts"),
    ("PUT", "/api/alerts"),
    ("PATCH", "/api/alerts"),
    ("DELETE", "/api/alerts"),
    ("POST", "/api/anomalies"),
    ("PUT", "/api/anomalies"),
    ("PATCH", "/api/anomalies"),
    ("DELETE", "/api/anomalies"),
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


def _req(base: str, path: str, method: str = "GET", body: dict | None = None, *,
         raw: bytes | None = None):
    """(status, the body, the content type) of a request.

    A 400 or a 500 is a status and not an exception: the tests are about
    them. ``raw`` is the body of the request as it goes on the wire, for
    the bodies that are not JSON at all.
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


def _looks_like_a_server_error(text: str) -> bool:
    """True when the body of the answer carries the traceback of the server."""
    return any(marker in text for marker in _ERROR_MARKERS)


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
    it still is.

    Every method that writes is a 404 now, and the 404 is JSON: the alerts
    are what the detector found, they are read and never written.
    """
    base = server()
    for method, path in WRITE_ROUTES:
        st, body, ctype = _req(base, path, method=method, body={})
        assert st == 404, (method, path, st)
        assert ctype == "application/json", (method, path, ctype)
        assert json.loads(body) == {"error": "not found"}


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


def test_the_writes_of_the_group_are_not_public_either(server, db):
    """Every method that writes answers 401 from another machine.

    The gate is the gate of every write of the app: a session (or the
    machine itself) and the CSRF token. A write of the group that is not
    refused here would write on the machine of somebody else.
    """
    base = server(peer="192.168.50.7")
    for method, path in WRITE_ROUTES:
        st, _, ctype = _req(base, path, method=method, body={})
        assert st == 401, (method, path, st)
        assert ctype == "application/json", (method, path, ctype)


# ── the paths of the group that are not a route of it ─────────────────────

def test_the_unknown_paths_of_the_group_are_registered():
    """The paths of the alerts that are not a route are on the registry too:
    they answer a clean 404 in JSON instead of falling through to the chain
    of the monolith (whose 404 is a plain text)."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = set(router.registered())
    for method, path in UNKNOWN_ROUTES:
        assert (method, path) in registered, (method, path)
    for method, path in WRITE_ROUTES:
        assert (method, path) in registered, (method, path)


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("path", [
    "/api/alerts/999999",
    "/api/alerts/northwind",
    "/api/alerts/1/unknown",
    "/api/alerts/",
    "/api/anomalies/999999",
    "/api/anomalies/northwind",
    "/api/anomalies/1/unknown",
    "/api/anomalies/",
])
def test_an_unknown_alert_is_a_clean_404(server, db, method, path):
    """An alert that does not exist is a 404 in JSON.

    The alerts are not rows a client can ask for one by one: the group
    answers the list of them and nothing else. The generic 404 of the
    server is a plain text, and a client of the API cannot read that.
    """
    st, body, ctype = _req(server(), path, method=method, body={})
    assert st == 404, (method, path, st, body[:200])
    assert ctype == "application/json", (method, path, ctype)
    assert json.loads(body) == {"error": "not found"}
    assert not _looks_like_a_server_error(body.decode("utf-8", "replace"))


# ── the bodies a request can carry ────────────────────────────────────────

@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("raw", [b"{}", b'{"severity": "high"}', b"{not json", b"", b"\xff\xfe"])
def test_a_body_the_group_does_not_read_is_refused_the_same_way(server, db, method, raw):
    """The group reads no body: a write is a 404 with any body at all.

    A broken body is not an exception here: the answer is the same clean
    404, in JSON, whatever the request carried.
    """
    st, body, ctype = _req(server(), "/api/alerts", method=method, raw=raw)
    assert st == 404, (method, raw, st, body[:200])
    assert ctype == "application/json", (method, raw, ctype)
    assert json.loads(body) == {"error": "not found"}
    assert not _looks_like_a_server_error(body.decode("utf-8", "replace"))


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("raw", [b"[1, 2]", b"null", b'"high"', b"5"])
def test_a_body_that_is_not_an_object_is_refused_by_the_guard(server, db, method, raw):
    """A body that is JSON but not an object is refused before the group runs.

    The shape of the body is the rule of the wire format, and the guard of
    the request layer says it once for every route (task #159): a 400 that
    says what is wrong, never the answer of a route that does not read the
    body at all.
    """
    st, body, ctype = _req(server(), "/api/alerts", method=method, raw=raw)
    assert st == 400, (method, raw, st, body[:200])
    assert ctype == "application/json", (method, raw, ctype)
    assert json.loads(body)["error"] == "body must be a JSON object"
    assert not _looks_like_a_server_error(body.decode("utf-8", "replace"))


def test_a_detector_that_fails_does_not_answer_with_a_server_error(server, db, monkeypatch):
    """A failure of the detector is the empty list of alerts, not a 500.

    The banner at the top of the dashboard reads this answer on every page
    load: a 500 there takes the whole dashboard down with it.
    """
    from ops_dashboard.indexers import anomalies

    def broken():
        raise RuntimeError("the detector is down")

    monkeypatch.setattr(anomalies, "detect_recent_anomalies", broken)
    for path in ("/api/alerts", "/api/anomalies"):
        st, body, ctype = _req(server(), path)
        assert st == 200, (path, st, body[:200])
        assert ctype == "application/json", (path, ctype)
        data = json.loads(body)
        assert data["anomalies"] == [] and data["count"] == 0
        assert data["by_severity"] == {"high": 0, "medium": 0, "info": 0}
        assert not _looks_like_a_server_error(body.decode("utf-8", "replace"))


# ── the answers of the group are always JSON ──────────────────────────────

def test_every_answer_of_the_group_is_json(server, db):
    """Whatever the request carries, the answer of the group is JSON.

    A caller of an API parses the body of every answer: a plain text on
    one path is a parse error in the client, and the client does not know
    what happened.
    """
    base = server()
    paths = ("/api/alerts", "/api/anomalies", "/api/alerts/", "/api/anomalies/",
             "/api/alerts/999999", "/api/anomalies/999999",
             "/api/alerts/1/unknown", "/api/anomalies/1/unknown")
    for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        for path in paths:
            st, body, ctype = _req(base, path, method=method, body={"severity": "high"})
            assert ctype == "application/json", (method, path, ctype)
            assert json.loads(body) is not None, (method, path, body[:200])
            assert st < 500, (method, path, st, body[:200])


# ── the sweep: no route of the group answers with a server error ──────────

# Every route of the group, with every method and with the bodies a request
# can carry: the good ones, the empty ones, the broken ones and the ones of
# an alert that does not exist. The answer of each of them is a status and
# never a traceback.
SWEEP = (
    ("the alerts", "GET", "/api/alerts", None),
    ("the alerts", "POST", "/api/alerts", b'{"severity": "high"}'),
    ("the alerts empty", "POST", "/api/alerts", b"{}"),
    ("the alerts broken", "POST", "/api/alerts", b"{not json"),
    ("the alerts list", "POST", "/api/alerts", b"[1, 2]"),
    ("the alerts null", "POST", "/api/alerts", b"null"),
    ("the alerts no body", "POST", "/api/alerts", b""),
    ("the alerts put", "PUT", "/api/alerts", b"{}"),
    ("the alerts patch", "PATCH", "/api/alerts", b'{"severity": "high"}'),
    ("the alerts delete", "DELETE", "/api/alerts", None),
    ("the anomalies", "GET", "/api/anomalies", None),
    ("the anomalies", "POST", "/api/anomalies", b'{"severity": "high"}'),
    ("the anomalies empty", "POST", "/api/anomalies", b"{}"),
    ("the anomalies broken", "POST", "/api/anomalies", b"{not json"),
    ("the anomalies list", "POST", "/api/anomalies", b"[1, 2]"),
    ("the anomalies null", "POST", "/api/anomalies", b"null"),
    ("the anomalies put", "PUT", "/api/anomalies", b"{}"),
    ("the anomalies patch", "PATCH", "/api/anomalies", b'{"severity": "high"}'),
    ("the anomalies delete", "DELETE", "/api/anomalies", None),
    ("an alert that is not there", "GET", "/api/alerts/999999", None),
    ("an alert that is not there", "POST", "/api/alerts/999999", b"{}"),
    ("an alert that is not there", "PUT", "/api/alerts/999999", b"{}"),
    ("an alert that is not there", "PATCH", "/api/alerts/999999", b"{}"),
    ("an alert that is not there", "DELETE", "/api/alerts/999999", None),
    ("an alert that is not there", "GET", "/api/anomalies/999999", None),
    ("an alert that is not there", "DELETE", "/api/anomalies/999999", None),
    ("the group with a slash", "GET", "/api/alerts/", None),
    ("the group with a slash", "POST", "/api/alerts/", b"{}"),
    ("a path under the group", "GET", "/api/alerts/1/unknown", None),
    ("a path under the group", "POST", "/api/alerts/1/unknown", b"{}"),
    ("a path under the group", "DELETE", "/api/alerts/1/unknown", None),
    ("a path under the old name", "GET", "/api/anomalies/1/unknown", None),
)


@pytest.mark.parametrize("label,method,path,raw", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_route_of_the_group_answers_with_a_server_error(server, db, label, method, path, raw):
    """Every route of the group answers with a status and never with the
    traceback of the server.

    A 500 in the group is invisible: the dashboard asks for the alerts on
    every page load, and a banner that cannot be read is a banner nobody
    can act on.
    """
    st, body, ctype = _req(server(), path, method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st < 500, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert not _looks_like_a_server_error(text), f"{method} {path} ({label}) leaked a traceback"
    assert ctype == "application/json", f"{method} {path} ({label}) answered {ctype}"
    assert json.loads(text) is not None, f"{method} {path} ({label}) answered {text[:300]}"

"""The jobs of the app, out of the monolith (task #34, task #128).

The group of the jobs and of the scheduler — the page of the jobs and
``/api/system-jobs*`` — answers on the shared route registry
(``ops_dashboard/routes_jobs.py``). This file pins the routes of the group,
the answers (the jobs and their state, the run of one job), the corners (a
body that is not JSON is a 400 ``bad_json``, a name that is not a job of the
app is a 404 ``unknown_job``) and the security (the group is local only).

On top of that (task #128), the group never answers with the traceback of
the server: every route of it, with every method and with the bodies a
request can carry, answers with a status of its own — 200, 400, 404 — and
never with a 500. The people in the fixtures are fictional on purpose
(``alex``, ``northwind``).
"""

from __future__ import annotations

import io
import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

# The group: the page of the jobs, its stylesheet and the API of the jobs.
JOBS_ROUTES = (
    ("GET", "/jobs"),
    ("GET", "/jobs.css"),
    ("GET", "/api/system-jobs"),
    ("POST", "/api/system-jobs/<name>/run"),
)

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error",
                   "TemplateNotFound", "jinja2.exceptions")


def _req(base: str, path: str, method: str = "GET", *, raw: bytes | None = None,
         headers: dict | None = None):
    """(status, the body, the content type, the headers) of a request.

    A 400, a 404 or a 500 is a status and not an exception: the tests are
    about them. ``raw`` is the body of the request as it goes on the wire.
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


def _looks_like_a_server_error(text: str) -> bool:
    """True when the body of the answer carries the traceback of the server."""
    return any(marker in text for marker in _ERROR_MARKERS)


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from ops_dashboard import db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "jobs.db")
    _db.init_db()
    return _db


@pytest.fixture()
def server(db, tmp_path, monkeypatch):
    """The real handler on an ephemeral port; ``peer`` fakes where the request
    came from (another machine on the LAN)."""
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

        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        httpd.daemon_threads = True
        servers.append(httpd)
        threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                         daemon=True).start()
        return f"http://127.0.0.1:{port}"

    yield start
    for httpd in servers:
        httpd.shutdown()


class _FakeHandler:
    """A handler that only records what it was told to answer: the gate of
    the group (local only, the size of the body) is what is under test."""

    def __init__(self, *, local: bool = True, body: bytes = b"{}", length: int | None = None):
        self.local = local
        self.sent: tuple = ()
        self.headers = {"Content-Length": str(len(body) if length is None else length)}
        self.rfile = io.BytesIO(body)

    def _is_local(self) -> bool:
        return self.local

    def _send(self, status, body, content_type="text/html", headers=None):
        self.sent = (status, body, content_type)


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_jobs_routes_are_registered():
    """The group answers on the shared registry now, and the monolith does
    not answer it any more."""
    import re
    from pathlib import Path

    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in JOBS_ROUTES:
        assert (method, path) in registered, (method, path)
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    assert not re.search(r'path == "/api/system-jobs', src)
    assert not re.search(r'path\.startswith\("/api/system-jobs', src)
    assert '"/jobs"' not in src


# ── the same answers as before ────────────────────────────────────────────

def test_the_page_of_the_jobs_is_served(server, db):
    """GET /jobs — the page (with the strict policy of the app) and its styles."""
    st, body, ctype, headers = _req(server(), "/jobs")
    assert st == 200
    assert ctype == "text/html; charset=utf-8"
    assert b"<html" in body.lower()
    csp = headers.get("Content-Security-Policy") or ""
    assert "script-src 'self'" in csp and "object-src 'none'" in csp
    st, body, ctype, _ = _req(server(), "/jobs.css")
    assert (st, ctype) == (200, "text/css; charset=utf-8")
    assert body


def test_the_jobs_are_listed(server, db):
    """GET /api/system-jobs — every job of the app and how it is doing."""
    from ops_dashboard import db_jobs, scheduler

    st, body, ctype, _ = _req(server(), "/api/system-jobs")
    assert st == 200 and ctype == "application/json; charset=utf-8"
    data = json.loads(body)
    assert data["ok"] is True
    names = set(job["name"] for job in data["jobs"])
    assert names == set(name for name, _spec in scheduler.system_job_specs())
    for job in data["jobs"]:
        # A job nobody ran yet is "never", not an alarm.
        assert job["state"] in ("ok", "error", "never", "overdue")
    assert set(data["counts"]) == set(("ok", "error", "never", "overdue"))

    # The state of a job is the state of its last run: a job that failed is
    # an error, and the reason it failed is kept.
    db_jobs.record_system_job_run("backup", "error", error="the disk is full")
    st, body, _, _ = _req(server(), "/api/system-jobs")
    data = json.loads(body)
    job = next(j for j in data["jobs"] if j["name"] == "backup")
    assert job["state"] == "error" and job["last"]["status"] == "error"
    assert job["failures_7d"] == 1
    assert "the disk is full" in job["message"]
    assert "backup" in data["needs_attention"]


def test_a_job_is_run_now(server, db, monkeypatch):
    """POST /api/system-jobs/<name>/run — the job runs and the answer says
    how it went."""
    from ops_dashboard import scheduler, system_jobs

    ran: list[str] = []

    def _run(name):
        ran.append(name)
        return dict(ok=True, job=name, summary="the note of alex was written")

    monkeypatch.setattr(scheduler, "run_system_job", _run)
    monkeypatch.setattr(system_jobs, "one", lambda name, **kw: dict(name=name, state="ok"))
    st, body, ctype, _ = _req(server(), "/api/system-jobs/backup/run", method="POST", raw=b"{}")
    assert st == 200 and ctype == "application/json; charset=utf-8"
    data = json.loads(body)
    assert data["ok"] is True
    assert data["result"]["summary"] == "the note of alex was written"
    assert data["job"]["name"] == "backup"
    assert ran == ["backup"]


def test_a_job_that_failed_to_run_says_so(server, db, monkeypatch):
    """A job that fails is not a 500: the answer says the run went wrong."""
    from ops_dashboard import scheduler

    monkeypatch.setattr(scheduler, "run_system_job", lambda name: dict(ok=False, error="boom"))
    st, body, _, _ = _req(server(), "/api/system-jobs/backup/run", method="POST", raw=b"{}")
    assert st == 200
    assert json.loads(body)["result"]["error"] == "boom"


# ── the same security ─────────────────────────────────────────────────────

def test_the_jobs_are_only_for_this_machine():
    """The gate of the group: from another machine the jobs are refused with
    a 403 ``local_only`` (the page and the run of a job too)."""
    from ops_dashboard import routes_jobs

    calls = (routes_jobs.system_jobs_get,
             lambda h: routes_jobs.system_job_run(h, "backup"),
             routes_jobs.jobs_page)
    for call in calls:
        handler = _FakeHandler(local=False)
        call(handler)
        status, body, ctype = handler.sent
        assert status == 403 and ctype == "application/json; charset=utf-8"
        assert json.loads(body)["error"] == "local_only"

    # A body bigger than the gate of the group is refused before it is read,
    # and no job runs.
    handler = _FakeHandler(length=300 * 1024)
    routes_jobs.system_job_run(handler, "backup")
    status, body, _ = handler.sent
    assert status == 413
    assert json.loads(body)["error"] == "body_too_large"


def test_the_reads_and_the_writes_need_a_session_from_outside(server, db):
    """Before the move these were ordinary GETs: from another machine they
    need a session, and they still do."""
    base = server(peer="192.168.50.7")
    for path in ("/api/system-jobs", "/jobs", "/jobs.css"):
        st, _, _, _ = _req(base, path)
        assert st == 401, (path, st)
    st, body, _, _ = _req(base, "/api/system-jobs/backup/run", method="POST", raw=b"{}")
    assert st == 401
    assert json.loads(body)["error"] == "authentication required"
    st, _, _, _ = _req(server(), "/api/system-jobs")
    assert st == 200


def test_the_answers_are_not_read_by_a_page_of_another_site(server, db):
    """A page of another site may not read the jobs of the machine."""
    st, body, ctype, _ = _req(server(), "/api/system-jobs",
                               headers=dict(Origin="http://evil.example"))
    assert st == 403 and ctype == "application/json"
    assert json.loads(body)["error"] == "forbidden_origin"


# ── what cannot be read is not a crash of the server ──────────────────────

def test_the_jobs_that_cannot_be_read_are_not_a_500(server, db, monkeypatch):
    """The state of the jobs lives in the database: a database that cannot
    be read is the empty panel (nothing is known to be broken), not a 500.

    The text of the failure (a path, a query of the machine) never reaches
    the client."""
    from ops_dashboard import db_jobs, scheduler

    def _boom():
        raise RuntimeError("the database of northwind cannot be read")

    monkeypatch.setattr(db_jobs, "last_system_job_runs", _boom)
    st, body, ctype, _ = _req(server(), "/api/system-jobs")
    assert st == 200, (st, body[:200])
    assert ctype == "application/json; charset=utf-8"
    data = json.loads(body)
    assert data["jobs"] == [] and data["needs_attention"] == []
    text = body.decode("utf-8", "replace")
    assert not _looks_like_a_server_error(text)
    assert "northwind" not in text

    # The state of the job after its run is a nicety: a state that cannot be
    # read is not a 500 either.
    monkeypatch.setattr(scheduler, "run_system_job", lambda name: dict(ok=True, job=name))
    st, body, _, _ = _req(server(), "/api/system-jobs/backup/run", method="POST", raw=b"{}")
    assert st == 200, (st, body[:200])
    data = json.loads(body)
    assert data["ok"] is True and "job" not in data
    assert "northwind" not in body.decode("utf-8", "replace")


def test_a_job_that_breaks_is_not_a_500(server, db, monkeypatch):
    """A job that raises is not a crash of the server: the run says it did
    not work, and the text of the failure stays in the log."""
    from ops_dashboard import scheduler

    def _boom(name):
        raise RuntimeError("the vault of northwind is not there")

    monkeypatch.setattr(scheduler, "run_system_job", _boom)
    st, body, ctype, _ = _req(server(), "/api/system-jobs/backup/run", method="POST", raw=b"{}")
    assert st == 200, (st, body[:200])
    assert ctype == "application/json; charset=utf-8"
    data = json.loads(body)
    assert data["ok"] is False
    assert data["result"]["error"] == "the job could not be run"
    assert "northwind" not in body.decode("utf-8", "replace")


def test_the_page_that_cannot_be_read_is_a_404(server, db, monkeypatch, tmp_path):
    """A build without the page answers 404, and so does a page that cannot
    be read (here it is a directory, not a file)."""
    from ops_dashboard import routes_jobs

    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "jobs.html").mkdir()
    monkeypatch.setattr(routes_jobs, "_WEB", str(broken))
    st, body, ctype, _ = _req(server(), "/jobs")
    assert st == 404, (st, body[:200])
    assert ctype == "text/plain"
    assert body == b"not found"


# ── the sweep: every route of the group, with every method ────────────────

# Every route of the group, with every method and with the bodies a request
# can carry: the good ones, the empty ones, the broken ones and the ones of
# a path that is not a route of the group. The answer of each of them is a
# status and never a traceback.
SWEEP = (
    ("the page of the jobs", "GET", "/jobs", None, 200, None),
    ("the stylesheet of the jobs", "GET", "/jobs.css", None, 200, None),
    ("the jobs", "GET", "/api/system-jobs", None, 200, None),
    ("the jobs with parameters", "GET", "/api/system-jobs?unknown=1", None, 200, None),
    ("the run of a job", "POST", "/api/system-jobs/backup/run", b"{}", 200, None),
    ("the run of a job empty", "POST", "/api/system-jobs/backup/run", b"", 200, None),
    ("the run of a job broken", "POST", "/api/system-jobs/backup/run", b"{not json", 400, "bad_json"),
    ("the run of a job that is not an object", "POST", "/api/system-jobs/backup/run", b"[1, 2]",
     400, "body must be a JSON object"),
    ("the run of a job that is not there", "POST", "/api/system-jobs/northwind/run", b"{}",
     404, "unknown_job"),
    ("the run of a job with an empty name", "POST", "/api/system-jobs//run", b"{}", 404, "not found"),
    ("the jobs with a body", "POST", "/api/system-jobs", b"{}", 404, "not found"),
    ("the jobs put", "PUT", "/api/system-jobs", b"{}", 404, "not found"),
    ("the jobs patch", "PATCH", "/api/system-jobs", b"{}", 404, "not found"),
    ("the jobs delete", "DELETE", "/api/system-jobs", None, 404, "not found"),
    ("the run of a job delete", "DELETE", "/api/system-jobs/backup/run", None, 404, "not found"),
    ("the run of a job read", "GET", "/api/system-jobs/backup/run", None, 404, "not found"),
    ("a path under the group", "GET", "/api/system-jobs/extra", None, 404, "not found"),
    ("a path under the group", "POST", "/api/system-jobs/backup/run/extra", b"{}", 404, "not found"),
    ("a path under the page", "GET", "/jobs/extra", None, 404, "not found"),
    ("a path that walks out of the group", "GET", "/api/system-jobs/../../etc/passwd", None,
     404, "not found"),
)


@pytest.mark.parametrize("label,method,path,raw,status,error", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_route_of_the_group_answers_with_a_server_error(server, db, label, method, path,
                                                            raw, status, error):
    """Every route of the group answers with a status and never with the
    traceback of the server: a 500 in the group is a broken page of the
    jobs, and the panel asks for these answers on every visit."""
    st, body, ctype, _ = _req(server(), path, method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st == status, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert st < 500
    assert not _looks_like_a_server_error(text), f"{method} {path} ({label}) leaked a traceback"
    assert ctype is not None, f"{method} {path} ({label}) answered without a content type"
    if "json" in ctype:
        data = json.loads(text)
        assert data is not None, f"{method} {path} ({label}) answered {text[:300]}"
        if error is not None:
            assert data["error"] == error, f"{method} {path} ({label}) answered {text[:300]}"
    else:
        # The only files of the group are the page and its stylesheet.
        assert path in ("/jobs", "/jobs.css"), (method, path, ctype)

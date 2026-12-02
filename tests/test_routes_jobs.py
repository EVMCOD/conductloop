"""The jobs of the app, out of the monolith (task #34).

The group of the jobs and of the scheduler — the page of the jobs and
``/api/system-jobs*`` — answers on the shared route registry
(``ops_dashboard/routes_jobs.py``). This file pins what the group must not
change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies (the jobs and
  their state, the run of one job, the state of the job that ran);
* the same corners: a body that is not JSON is a 400 "bad_json", a body
  that is too big is a 413 "body_too_large", a name that is not a job of
  the app is a 404 "unknown_job";
* the same security: the group is local only (running a job writes to this
  computer), so from another machine the answers are a 401 (no session),
  the gate of the route itself is a 403 "local_only", and a page of another
  site may not read the answers (the origin guard).

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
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


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from ops_dashboard import db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "jobs.db")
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
        return "http://127.0.0.1:" + str(port)

    yield start
    for httpd in servers:
        httpd.shutdown()


def _req(base: str, path: str, method: str = "GET", body=None, headers: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    url = base + path
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type"), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type"), e.headers


def _req_raw(base: str, path: str, raw: bytes, method: str = "POST"):
    """A body that is not JSON (the panel may send anything)."""
    url = base + path
    req = urllib.request.Request(url, data=raw, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type"), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type"), e.headers


class _FakeHandler:
    """A handler that only records what it was told to answer.

    The gate of the group (local only, the size of the body) is what is
    under test here, not the server around it.
    """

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
    """The group answers on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in JOBS_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_jobs_group_back():
    """The point of the move: server.py does not answer the jobs any more."""
    import re
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    # No branch of the old chain answers a path of the group any more.
    assert not re.search(r'path == "/api/system-jobs', src)
    assert not re.search(r'path\.startswith\("/api/system-jobs', src)
    # And the page of the jobs is not served by the monolith either.
    assert '"/jobs"' not in src


# ── the page of the jobs ─────────────────────────────────────────────────

def test_the_page_of_the_jobs_is_served(server, db):
    """GET /jobs — the page, with the strict policy of the app."""
    st, body, ctype, headers = _req(server(), "/jobs")
    assert st == 200
    assert ctype == "text/html; charset=utf-8"
    assert b"<html" in body.lower()
    # A strict page: no inline code, no inline styles.
    csp = headers.get("Content-Security-Policy") or ""
    assert "script-src 'self'" in csp
    assert "object-src 'none'" in csp


def test_the_stylesheet_of_the_jobs_is_served(server, db):
    """GET /jobs.css — the styles of the page."""
    st, body, ctype, _ = _req(server(), "/jobs.css")
    assert st == 200
    assert ctype == "text/css; charset=utf-8"
    assert body


# ── the same answers as before ────────────────────────────────────────────

def test_the_jobs_are_listed(server, db, monkeypatch):
    """GET /api/system-jobs — every job of the app and how it is doing."""
    from ops_dashboard import system_jobs

    monkeypatch.setattr(system_jobs, "overview", lambda: {
        "ok": True,
        "generated_at": 1700000000,
        "jobs": [{"name": "backup", "label": "Backup", "cron": "0 3 * * *", "state": "ok"}],
        "counts": {"ok": 1, "error": 0, "never": 0, "overdue": 0},
        "needs_attention": [],
    })
    st, body, ctype, _ = _req(server(), "/api/system-jobs")
    assert st == 200
    assert ctype == "application/json; charset=utf-8"
    data = json.loads(body)
    assert data["ok"] is True
    assert data["jobs"][0]["name"] == "backup"
    assert data["jobs"][0]["state"] == "ok"
    assert data["counts"]["ok"] == 1
    assert data["needs_attention"] == []


def test_the_jobs_are_the_ones_the_scheduler_knows(server, db):
    """The answer of the group is the answer of the module: every job of
    the scheduler, with its state."""
    from ops_dashboard import scheduler

    st, body, _, _ = _req(server(), "/api/system-jobs")
    assert st == 200
    data = json.loads(body)
    assert data["ok"] is True
    names = {job["name"] for job in data["jobs"]}
    assert names == {name for name, _spec in scheduler.system_job_specs()}
    for job in data["jobs"]:
        # A job nobody ran yet is "never", not an alarm.
        assert job["state"] in ("ok", "error", "never", "overdue")


def test_a_job_that_failed_is_shown_as_it_is(server, db):
    """The state of a job is the state of its last run: a job that failed
    is an error, and the reason it failed is kept."""
    from ops_dashboard import db_jobs

    db_jobs.record_system_job_run("backup", "error", error="the disk is full")
    st, body, _, _ = _req(server(), "/api/system-jobs")
    assert st == 200
    data = json.loads(body)
    job = next(j for j in data["jobs"] if j["name"] == "backup")
    assert job["state"] == "error"
    assert job["last"]["status"] == "error"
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
        return {"ok": True, "job": name, "summary": "the note of alex was written"}

    monkeypatch.setattr(scheduler, "run_system_job", _run)
    monkeypatch.setattr(system_jobs, "one", lambda name, **kw: {"name": name, "state": "ok"})
    st, body, ctype, _ = _req(server(), "/api/system-jobs/backup/run", method="POST", body={})
    assert st == 200
    assert ctype == "application/json; charset=utf-8"
    data = json.loads(body)
    assert data["ok"] is True
    assert data["result"]["job"] == "backup"
    assert data["result"]["summary"] == "the note of alex was written"
    assert data["job"]["name"] == "backup"
    assert ran == ["backup"]


def test_a_job_that_failed_to_run_says_so(server, db, monkeypatch):
    """A job that fails is not a 500: the answer says the run went wrong."""
    from ops_dashboard import scheduler

    monkeypatch.setattr(scheduler, "run_system_job", lambda name: {"ok": False, "error": "boom"})
    st, body, _, _ = _req(server(), "/api/system-jobs/backup/run", method="POST", body={})
    assert st == 200
    data = json.loads(body)
    assert data["ok"] is False
    assert data["result"]["error"] == "boom"


def test_a_job_that_is_not_there_is_a_404(server, db):
    """The name is checked against the jobs the scheduler knows: a name
    nobody wrote down is a 404, not a call to the scheduler."""
    st, body, ctype, _ = _req(server(), "/api/system-jobs/northwind/run", method="POST", body={})
    assert st == 404
    assert ctype == "application/json; charset=utf-8"
    data = json.loads(body)
    assert data["ok"] is False
    assert data["error"] == "unknown_job"
    assert "northwind" in data["message"]


def test_a_body_that_is_not_json_is_a_400(server, db):
    """The body of the run is read as JSON: a body that is not JSON is a
    400, and no job runs."""
    st, body, ctype, _ = _req_raw(server(), "/api/system-jobs/backup/run", b"not json")
    assert st == 400
    assert ctype == "application/json; charset=utf-8"
    data = json.loads(body)
    assert data["ok"] is False
    assert data["error"] == "bad_json"


def test_a_read_on_the_run_is_a_404(server, db):
    """Only the POST runs a job: a GET on that path is not one of the routes."""
    st, _, _, _ = _req(server(), "/api/system-jobs/backup/run")
    assert st == 404


# ── the same security ─────────────────────────────────────────────────────

def test_the_jobs_are_only_for_this_machine():
    """The gate of the group: from another machine the jobs are refused.

    The refusal keeps the wire format of the other local-only routes: a
    403 with the code ``local_only``."""
    from ops_dashboard import routes_jobs

    handler = _FakeHandler(local=False)
    routes_jobs.system_jobs_get(handler)
    status, body, ctype = handler.sent
    assert status == 403
    assert ctype == "application/json; charset=utf-8"
    assert json.loads(body) == {"ok": False, "error": "local_only",
                                "message": "the jobs of the app only run on this Mac"}


def test_the_run_is_only_for_this_machine():
    """Running a job writes to this computer: only the machine does it."""
    from ops_dashboard import routes_jobs

    handler = _FakeHandler(local=False)
    routes_jobs.system_job_run(handler, "backup")
    status, body, _ = handler.sent
    assert status == 403
    assert json.loads(body)["error"] == "local_only"


def test_the_page_is_only_for_this_machine():
    """The page of the jobs is the page of the machine, not of the network."""
    from ops_dashboard import routes_jobs

    handler = _FakeHandler(local=False)
    routes_jobs.jobs_page(handler)
    status, body, _ = handler.sent
    assert status == 403
    assert json.loads(body)["error"] == "local_only"


def test_a_body_that_is_too_big_is_a_413():
    """A body bigger than the gate of the group is refused before it is
    read, and no job runs."""
    from ops_dashboard import routes_jobs

    handler = _FakeHandler(length=300 * 1024)
    routes_jobs.system_job_run(handler, "backup")
    status, body, _ = handler.sent
    assert status == 413
    assert json.loads(body)["error"] == "body_too_large"


def test_the_reads_need_a_session_from_outside(server, db):
    """Before the move these were ordinary GETs: from another machine they
    need a session, and they still do."""
    base = server(peer="192.168.50.7")
    for path in ("/api/system-jobs", "/jobs", "/jobs.css"):
        st, _, _, _ = _req(base, path)
        assert st == 401, (path, st)
    # From the machine itself there is nothing to ask for.
    st, _, _, _ = _req(server(), "/api/system-jobs")
    assert st == 200


def test_the_writes_need_a_session_from_outside(server, db):
    """The run of a job keeps the session + CSRF gate every write has."""
    base = server(peer="192.168.50.7")
    st, body, _, _ = _req(base, "/api/system-jobs/backup/run", method="POST", body={})
    assert st == 401
    assert body == b'{"error":"authentication required"}'


def test_the_answers_are_not_read_by_a_page_of_another_site(server, db):
    """A page of another site may not read the jobs of the machine."""
    st, body, ctype, _ = _req(server(), "/api/system-jobs",
                               headers={"Origin": "http://evil.example"})
    assert st == 403
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "forbidden_origin"

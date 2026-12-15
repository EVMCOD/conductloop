"""The write endpoints of the sessions and of the jobs, with the bodies a
client can send (task #190).

No malformed payload of a client can turn into a 500 of the server: a body
that is not JSON, a body that is JSON but not an object, a number where a
text belongs, a text where a number belongs, an id that is not a number, an
id of a row that is not there — every one of them is an answer of its own
(400, 404) with a code the client can read.

The server of these tests stays on this machine: no provider, no key, no
network and no credit are ever spent here. The people in the fixtures are
fictional on purpose (``alex``, ``northwind``).
"""
from __future__ import annotations

import ast
import json
import os
import re
import socket
import subprocess
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from platform_refusal import expected_codes, refuses

from ops_dashboard import routes_sessions
from ops_dashboard.sessions import providers
from ops_dashboard.sessions import worktrees as W

# Where the platform cannot run the code of the sessions (Windows has no OS
# sandbox), the route refuses before it reads the body: the refusal is a 4xx
# of the same family as the one the test expects, and it is checked like one.
needs_code_sessions = pytest.mark.skipif(
    refuses("POST", "/api/sessions"),
    reason="the platform cannot run the code of the agent sessions",
)

GIT_ENV = {"GIT_AUTHOR_NAME": "alex", "GIT_AUTHOR_EMAIL": "alex@example.com",
           "GIT_COMMITTER_NAME": "alex", "GIT_COMMITTER_EMAIL": "alex@example.com",
           "GIT_CONFIG_NOSYSTEM": "1"}

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")

# The write endpoints of the sessions: every one of them takes a body.
SESSION_WRITES = (
    "/api/sessions",
    "/api/sessions/repos",
    "/api/sessions/repos/unmark",
    "/api/sessions/prices",
    "/api/sessions/tasks",
    "/api/sessions/claims/release",
    "/api/sessions/close-idle",
    "/api/sessions/1/start",
    "/api/sessions/1/stop",
    "/api/sessions/1/close",
    "/api/sessions/1/resume",
    "/api/sessions/1/handover/resume",
    "/api/sessions/1/messages",
    "/api/sessions/1/publish",
    "/api/sessions/1/apply-local",
    "/api/sessions/tasks/1/metric",
    "/api/sessions/tasks/1/cancel",
    "/api/sessions/tasks/1/review",
)

# The write endpoints of the jobs of the app and of the jobs of the agent.
# The name of the job is one that is not there: a run of a job that is not
# one of the app's never starts anything.
JOB_WRITES = (
    "/api/system-jobs/nope/run",
    "/api/agent-jobs",
    "/api/agent-jobs/budget",
    "/api/agent-jobs/nightly/toggle",
    "/api/agent-jobs/nightly/run",
)

# The bodies a client can send that are not the body of a route.
MALFORMED = (
    b"{not json",
    b"",
    b"null",
    b"[1,2]",
    b'"a string"',
    b"123",
    b'{"a": NaN}',
    b'{"a": Infinity}',
    b'{"a": 1e400}',
    b'{"a": tru}',
)

# The ids that no row of the database can ever have.
BAD_IDS = ("abc", "-1", "0", "1e5", "99999999999999999999", "1;drop", "%20")

# The id of a row that is not there.
MISSING = 999999

# The tails of the write routes of a session.
SESSION_TAILS = ("/start", "/stop", "/close", "/resume", "/handover/resume",
                 "/messages", "/publish", "/apply-local")


def _g(cwd, *args):
    """Git in the repository of the test (no network, no key of anybody)."""
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, env={**os.environ, **GIT_ENV, "HOME": str(cwd)}).stdout


def _req(base: str, path: str, method: str = "POST", raw: bytes | None = None):
    """(status, the body, the content type) of a request.

    A 400, a 404 or a 500 is a status and not an exception: the tests are
    about them. ``raw`` is the body of the request as it goes on the wire.
    """
    req = urllib.request.Request(f"{base}{path}", data=raw, method=method)
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _json(raw: bytes) -> dict:
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine: its own
    database, its own secrets, its own config and its own git repository.

    The keychain of the machine that runs the test is never touched.
    """
    from ops_dashboard import db as _db
    from ops_dashboard.server import DashboardHandler

    dbp = tmp_path / "zero500.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    monkeypatch.setenv(W.WORKTREES_ENV, str(tmp_path / "wt"))
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPS_CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")
    monkeypatch.setattr(_db, "DB_PATH", dbp)
    _db.init_db()
    # The defaults of the test are fixed: the provider of the machine that
    # runs it never decides what a session of the test is made of.
    monkeypatch.setattr(providers, "session_defaults",
                        lambda: {"provider": "mock", "model": "mock-1",
                                 "flat_rate": False, "budget_cost_cents": 0})
    # A provider that never answers: no session of the test is ever run.
    routes_sessions.configure(provider_factory=lambda session: None)

    repo = tmp_path / "repo"
    repo.mkdir()
    _g(repo, "init", "-q", "-b", "main")
    (repo / "app.py").write_text("V = 1\n")
    _g(repo, "add", ".")
    _g(repo, "commit", "-q", "-m", "init")

    class _Quiet(DashboardHandler):
        def log_message(self, *args):     # the silence of every request
            pass

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _Quiet)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                     daemon=True).start()
    try:
        yield {"base": f"http://127.0.0.1:{port}", "repo": repo, "tmp": tmp_path}
    finally:
        httpd.shutdown()
        httpd.server_close()
        routes_sessions.configure()


def _open_session(server: dict) -> int:
    """A session that is really there (its repository is marked and its
    worktree is made): the id of it."""
    base, repo = server["base"], str(server["repo"])
    status, raw, _ = _req(base, "/api/sessions/repos", "POST",
                           json.dumps({"path": repo}).encode())
    assert status == 201, raw[:200]
    status, raw, _ = _req(base, "/api/sessions", "POST", json.dumps({
        "role": "engineer", "provider": "mock", "model": "mock-1",
        "repo_path": repo, "base_ref": "main"}).encode())
    assert status == 201, raw[:200]
    return int(_json(raw)["session"]["id"])


# ── the bodies that are not bodies ────────────────────────────────────────

def test_no_malformed_body_is_a_500(server):
    """Every write endpoint, with every body a client can send: the answer
    is a status of its own (a 4xx, or the 200 of a route that needs no
    body) and never a 500 of the server."""
    base = server["base"]
    for path in SESSION_WRITES + JOB_WRITES:
        for raw in MALFORMED:
            status, body, ctype = _req(base, path, "POST", raw)
            assert status < 500, (path, raw, status, body[:200])
            text = body.decode("utf-8", "replace")
            assert not any(m in text for m in _ERROR_MARKERS), (path, raw, text[:200])
            if status >= 400:
                data = _json(body)
                assert data.get("error") or data.get("code"), (path, raw, body[:200])


@needs_code_sessions
def test_the_body_of_a_session_that_is_there_is_never_a_500(server):
    """The same, with a session that is really there: the routes that read
    the body of a session answer a 400 of their own."""
    sid = _open_session(server)
    base = server["base"]
    for tail in ("/resume", "/handover/resume", "/messages"):
        for raw in MALFORMED:
            status, body, ctype = _req(base, f"/api/sessions/{sid}{tail}", "POST", raw)
            assert status < 500, (tail, raw, status, body[:200])
            text = body.decode("utf-8", "replace")
            assert not any(m in text for m in _ERROR_MARKERS), (tail, raw, text[:200])
            if status >= 400:
                data = _json(body)
                assert data.get("error") or data.get("code"), (tail, raw, body[:200])


def test_the_numbers_that_are_not_numbers_are_a_400(server):
    """``NaN`` and ``Infinity`` are not JSON numbers, and a number with
    cents left in it is not a whole number: the body that carries one is a
    400 of the route (the database cannot hold an infinity)."""
    base = server["base"]
    for raw in (b'{"session_id": NaN}', b'{"session_id": Infinity}',
                b'{"budget_cost_cents": Infinity}', b'{"priority": Infinity}',
                b'{"cents": NaN}'):
        for path in ("/api/sessions", "/api/sessions/tasks",
                     "/api/sessions/claims/release", "/api/agent-jobs/budget"):
            status, body, _ = _req(base, path, "POST", raw)
            assert status in expected_codes("POST", path, (400,)), (path, raw, status, body[:200])
            assert _json(body).get("error"), (path, raw, body[:200])


# ── the types that are not the types ──────────────────────────────────────

def test_the_wrong_types_are_a_400(server):
    """A text where a number belongs, a number where a text belongs, a list
    where a list of texts belongs: a 400 of the route, never a 500."""
    repo = str(server["repo"])
    cases = (
        ("/api/sessions", {"repo_path": repo, "base_ref": "main", "provider": "mock",
                            "model": "mock-1", "budget_cost_cents": "a lot"}),
        ("/api/sessions", {"repo_path": repo, "base_ref": "main", "provider": "mock",
                            "model": "mock-1", "max_iterations": "many"}),
        ("/api/sessions", {"repo_path": repo, "base_ref": "main", "provider": "mock",
                            "model": "mock-1", "scope_globs": "everything"}),
        ("/api/sessions", {"repo_path": repo, "base_ref": "main", "provider": "mock",
                            "model": "mock-1", "scope_globs": [1, 2]}),
        ("/api/sessions", {"repo_path": repo, "base_ref": "main", "provider": "mock",
                            "model": "mock-1", "role": {"name": "engineer"}}),
        ("/api/sessions", {"repo_path": repo, "base_ref": "main", "provider": 5}),
        ("/api/sessions/tasks", {"session_id": "one"}),
        ("/api/sessions/tasks", {"session_id": 1, "depends_on": "one"}),
        ("/api/sessions/tasks", {"session_id": 1, "paths_hint": "src"}),
        ("/api/sessions/tasks", {"session_id": 1, "priority": "high"}),
        ("/api/sessions/tasks", {"session_id": 1, "priority": 1.5}),
        ("/api/sessions/claims/release", {"session_id": "one"}),
        ("/api/sessions/claims/release", {"session_id": 1, "claim_ids": "one"}),
        ("/api/sessions/prices", {"provider": "anthropic", "model": "m",
                                  "in_cents_per_mtok": "free"}),
        ("/api/sessions/prices", {"provider": "anthropic", "model": "m",
                                  "out_cents_per_mtok": True}),
        ("/api/agent-jobs", {"name": 42, "cron": "* * * * *"}),
        ("/api/agent-jobs", {"name": "x", "cron": 5}),
        ("/api/agent-jobs", {"name": "x", "cron": "* * * * *", "budget_cost_cents": "free"}),
        ("/api/agent-jobs", {"name": "x", "cron": "* * * * *", "max_iterations": "many"}),
        ("/api/agent-jobs", {"name": "x", "cron": "* * * * *", "enabled": "yes"}),
        ("/api/agent-jobs", {"name": "x", "cron": "* * * * *", "task_title": {"a": 1}}),
        ("/api/agent-jobs/budget", {"cents": "free"}),
        ("/api/agent-jobs/budget", {"cents": 1.5}),
        ("/api/agent-jobs/nightly/toggle", {"enabled": "yes"}),
    )
    base = server["base"]
    for path, body in cases:
        status, raw, _ = _req(base, path, "POST", json.dumps(body).encode())
        assert status in expected_codes("POST", path, (400,)), (path, body, status, raw[:200])
        assert _json(raw).get("error"), (path, body, raw[:200])


# ── the ids that no row can ever have ─────────────────────────────────────

def test_the_ids_that_no_row_can_have_are_a_404(server):
    """A name is not an id, a negative id is not a row and an id too big for
    the database is not a row either: a 404 of the route, never a 500."""
    base = server["base"]
    for sid in BAD_IDS:
        for tail in SESSION_TAILS:
            path = f"/api/sessions/{sid}{tail}"
            status, body, _ = _req(base, path, "POST", b"{}")
            assert status == 404, (path, status, body[:200])
            assert _json(body).get("error"), (path, body[:200])
        for tail in ("/metric", "/cancel", "/review"):
            path = f"/api/sessions/tasks/{sid}{tail}"
            status, body, _ = _req(base, path, "POST", b"{}")
            assert status == 404, (path, status, body[:200])
            assert _json(body).get("error"), (path, body[:200])
        # The card of the session (the read of it) answers the same way: a
        # 404 of the route with its code, in JSON.
        path = f"/api/sessions/{sid}"
        status, body, ctype = _req(base, path, "GET")
        assert status == 404, (path, status, body[:200])
        assert ctype and "json" in ctype, (path, ctype)
        assert _json(body).get("error"), (path, body[:200])


def test_the_rows_that_are_not_there_are_a_404(server):
    """The id of a session or of a task that is not there: a 404 of the
    route, never a 500."""
    base = server["base"]
    for tail in SESSION_TAILS:
        path = f"/api/sessions/{MISSING}{tail}"
        status, body, _ = _req(base, path, "POST", b"{}")
        assert status == 404, (path, status, body[:200])
        assert _json(body).get("error"), (path, body[:200])
    for tail in ("/metric", "/cancel", "/review"):
        path = f"/api/sessions/tasks/{MISSING}{tail}"
        status, body, _ = _req(base, path, "POST", b"{}")
        assert status == 404, (path, status, body[:200])
        assert _json(body).get("error"), (path, body[:200])


# ── the other methods of the same paths ───────────────────────────────────

def test_the_other_methods_answer_json_and_never_a_500(server):
    """PATCH and DELETE of the paths of the group: the answer is JSON (the
    clean 404 of the group) and never a 500 of the server."""
    base = server["base"]
    for method in ("PATCH", "DELETE"):
        for path in SESSION_WRITES + JOB_WRITES:
            status, body, ctype = _req(base, path, method, b"{}")
            assert status < 500, (method, path, status, body[:200])
            assert ctype and "json" in ctype, (method, path, ctype)
            assert _json(body).get("error"), (method, path, body[:200])


# ── the numbers and the texts of a request ────────────────────────────────

def test_the_number_of_a_request_is_a_whole_and_finite_number():
    """The number of a request: a whole number that fits in the database.

    ``NaN``, ``Infinity``, a number with cents left in it, a boolean and a
    word are a 400 of the route — never a 500 of the server.
    """
    for value in (float("inf"), float("-inf"), float("nan"), 1.5, True, "5", [5], {"a": 1}):
        with pytest.raises(routes_sessions.ApiError) as exc:
            routes_sessions._int(value, "session_id", minimum=1)
        assert exc.value.status == 400, value
    assert routes_sessions._int(7, "session_id", minimum=1) == 7
    assert routes_sessions._int("7", "session_id", minimum=1, from_query=True) == 7


def test_the_number_and_the_text_of_a_job_are_checked():
    """The same for the group of the jobs: a number is a whole number and a
    text is a text."""
    from ops_dashboard import routes_jobs

    for value in (float("inf"), float("-inf"), float("nan"), 1.5, True, "5"):
        with pytest.raises(routes_jobs._BadRequest):
            routes_jobs._int_or_none(value, "cents")
    assert routes_jobs._int_or_none(250, "cents") == 250
    assert routes_jobs._text({"name": "nightly"}, "name") == "nightly"
    for value in (5, ["x"], {"a": 1}, True):
        with pytest.raises(routes_jobs._BadRequest):
            routes_jobs._text({"name": value}, "name")


# ── the SQL of the body is data, not code ──────────────────────────────────

@needs_code_sessions
def test_the_sql_of_a_body_is_data_and_not_code(server):
    """A body that looks like SQL is stored as text: the queries of the
    store are parameterized, so the row comes back as it was written and
    the tables are still there."""
    sid = _open_session(server)
    base = server["base"]
    payload = "'; DROP TABLE agent_sessions; --"
    status, body, _ = _req(base, f"/api/sessions/{sid}/messages", "POST",
                           json.dumps({"body": payload}).encode())
    assert status == 201, body[:200]
    status, body, _ = _req(base, f"/api/sessions/{sid}/messages", "GET")
    assert status == 200, body[:200]
    items = _json(body).get("items") or []
    assert any(m.get("body") == payload for m in items), body[:400]
    # The tables are still there: the session is still listed.
    status, body, _ = _req(base, "/api/sessions", "GET")
    assert status == 200, body[:200]
    assert _json(body).get("items"), body[:200]


def _is_a_fragment(node, allowed: set[str]) -> bool:
    """True when the thing an f-string carries is a fragment of the code and
    not a value of a request."""
    if isinstance(node, ast.Name):
        return node.id in allowed
    if isinstance(node, ast.IfExp):
        # ``'owner_session_id' if accept else 'NULL'``: the code chooses.
        return (isinstance(node.body, ast.Constant)
                and isinstance(node.orelse, ast.Constant))
    if isinstance(node, ast.Call):
        # ``", ".join(...)``: the placeholders of a query.
        return isinstance(node.func, ast.Attribute) and node.func.attr == "join"
    return False


def test_the_sql_of_the_touched_modules_is_parameterized():
    """No query of the modules the endpoints touch pastes the value of a
    request into the SQL: every value travels as a parameter (``?``), and
    the only things an f-string carries are the fragments of the code."""
    root = Path(__file__).resolve().parent.parent / "ops_dashboard"
    allowed = {"_ACTIVE_SQL", "_IN_FLIGHT_SQL", "_SLOT_CONDITION", "_WORKING_SQL",
               "bad", "owner_expr", "sets", "ids", "marks", "kinds", "names"}
    checked = 0
    for name in ("routes_sessions.py", "routes_jobs.py", "sessions/store.py", "agent_jobs.py"):
        tree = ast.parse((root / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not (isinstance(node.func, ast.Attribute)
                    and node.func.attr in ("execute", "executemany", "executescript")):
                continue
            sql = node.args[0] if node.args else None
            if isinstance(sql, ast.Constant) and isinstance(sql.value, str):
                # No ``%s`` and no ``%``: the values travel as parameters.
                assert not re.search(r"%\(?[sd]\)|%\(", sql.value), (name, sql.value[:120])
            elif isinstance(sql, ast.JoinedStr):
                for value in sql.values:
                    if not isinstance(value, ast.FormattedValue):
                        continue
                    assert _is_a_fragment(value.value, allowed), \
                        (name, ast.dump(value.value)[:120])
                checked += 1
    assert checked, "no query of the modules was checked"

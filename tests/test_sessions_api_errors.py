"""The lifecycle of the sessions over the wire, with the broken inputs (task #139).

The sessions live in ``ops_dashboard/routes_sessions.py``, on the shared route
registry: the list of them, one of them, the creation of one, its tasks and
the four steps of its life (start, stop, close, apply-local).

Every one of them is asked here over HTTP — the real handler on an ephemeral
port — with the bodies a request can carry: the empty ones, the broken ones (a
body that is not JSON, a body that is not an object, a number where a role
belongs) and the ids that no row can ever have. Every answer must be a status
of its own (200, 400, 404), never a 500 with the traceback of the server:
the sessions page asks these answers on every visit.

The server of these tests stays on this machine: no provider, no key, no
network and no credit are ever spent here. The people in the fixtures are
fictional on purpose (``alex``, ``northwind``): no name of the team is used.
"""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest
from platform_refusal import REFUSAL_ERROR, REFUSAL_STATUS, refuses

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")

ALEX = "alex"                   # the name that is not there
NORTHWIND = "northwind"         # the name that is not there
MISSING = 999999                # the id of a session that is not there
HUGE = "99999999999999999999"   # the id no row can ever have


def _b(**fields) -> bytes:
    """The body of a request, as it goes on the wire."""
    return json.dumps(fields).encode()


def _req(base: str, path: str, method: str = "GET", *, raw: bytes | None = None):
    """(status, the body, the content type) of a request.

    A 400, a 404 or a 500 is a status and not an exception: the tests are
    about them. ``raw`` is the body of the request as it goes on the wire.
    """
    req = urllib.request.Request(f"{base}{path}", data=raw, method=method)
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine: its own
    database, its own secrets and its own config. The keychain of the machine
    that runs the test is never touched."""
    from ops_dashboard import db as _db
    from ops_dashboard import routes_sessions
    from ops_dashboard.server import DashboardHandler
    from ops_dashboard.sessions import providers

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "sessions.db")
    _db.init_db()
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPS_CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")
    # The defaults of the test are fixed: the provider of the machine that
    # runs it (a key in the environment, a provider in the config) never
    # decides what a session of the test is made of.
    monkeypatch.setattr(providers, "session_defaults",
                        lambda: {"provider": "mock", "model": "mock-1",
                                 "flat_rate": False, "budget_cost_cents": 0})
    # A fresh supervisor, with a provider that never answers: no session is
    # created here, so no provider is ever called.
    routes_sessions.configure(provider_factory=lambda session: None)

    class _Quiet(DashboardHandler):
        def log_message(self, *args):  # silence the noise of every request
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)   # an ephemeral port
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                     daemon=True).start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        routes_sessions.configure()


# Every endpoint of the lifecycle with the bodies a request can carry: the
# empty ones, the broken ones and the ids that no row can ever have.
#
# The last field says where the answer comes from: "route" when the route
# itself answers (and the platform refuses first where it cannot run the
# code of the sessions), "request" when the request layer of the server
# answers before the route is reached (that answer is the same on every
# platform).
SWEEP = (
    ("the sessions", "GET", "/api/sessions", None, 200, None, "route"),
    ("a session that is not there", "GET", f"/api/sessions/{MISSING}", None, 404, "not_found", "route"),
    ("a session whose id is not a number", "GET", f"/api/sessions/{NORTHWIND}", None, 404, "not_found", "route"),
    ("a session whose id is too big", "GET", f"/api/sessions/{HUGE}", None, 404, "not_found", "route"),
    ("a new session with a broken body", "POST", "/api/sessions", b"{not json", 400, "invalid_json", "route"),
    ("a new session with a body that is not an object", "POST", "/api/sessions", b"[1, 2]", 400,
     "body must be a JSON object", "request"),
    ("a new session with an empty body", "POST", "/api/sessions", _b(), 400, "validation_error", "route"),
    ("a new session without a repository", "POST", "/api/sessions", _b(provider="mock", model="mock-1", base_ref="main"), 400, "validation_error", "route"),
    ("a new session with an invalid role", "POST", "/api/sessions", _b(provider="mock", model="mock-1", role=42, base_ref="main"), 400, "validation_error", "route"),
    ("a new session with a budget that is too big", "POST", "/api/sessions", _b(provider="mock", model="mock-1", base_ref="main", budget_cost_cents=int(HUGE)), 400, "validation_error", "route"),
    ("the tasks", "GET", "/api/sessions/tasks", None, 200, None, "route"),
    ("the tasks of a session whose id is too big", "GET", f"/api/sessions/tasks?session_id={HUGE}", None, 400, "validation_error", "route"),
    ("the tasks after an id that is too big", "GET", f"/api/sessions/tasks?after_id={HUGE}", None, 400, "validation_error", "route"),
    ("a task with a broken body", "POST", "/api/sessions/tasks", b"{not json", 400, "invalid_json", "route"),
    ("a task with a body that is not an object", "POST", "/api/sessions/tasks", b"[1, 2]", 400,
     "body must be a JSON object", "request"),
    ("a task with an empty body", "POST", "/api/sessions/tasks", _b(), 400, "validation_error", "route"),
    ("a task of a session that is not there", "POST", "/api/sessions/tasks", _b(session_id=MISSING), 400, "validation_error", "route"),
    ("the cancel of a task that is not there", "POST", f"/api/sessions/tasks/{MISSING}/cancel", None, 404, "not_found", "route"),
    ("the cancel of a task whose id is too big", "POST", f"/api/sessions/tasks/{HUGE}/cancel", None, 404, "not_found", "route"),
    ("the start of a session that is not there", "POST", f"/api/sessions/{MISSING}/start", None, 404, "not_found", "route"),
    ("the stop of a session that is not there", "POST", f"/api/sessions/{MISSING}/stop", None, 404, "not_found", "route"),
    ("the close of a session that is not there", "POST", f"/api/sessions/{MISSING}/close", None, 404, "not_found", "route"),
    ("the close of a session of a name that is not there", "POST", f"/api/sessions/{ALEX}/close", None, 404, "not_found", "route"),
    ("the apply of a session that is not there", "POST", f"/api/sessions/{MISSING}/apply-local", None, 404, "not_found", "route"),
    ("the start of a session whose id is too big", "POST", f"/api/sessions/{HUGE}/start", None, 404, "not_found", "route"),
    ("the stop of a session whose id is too big", "POST", f"/api/sessions/{HUGE}/stop", None, 404, "not_found", "route"),
    ("the close of a session whose id is too big", "POST", f"/api/sessions/{HUGE}/close", None, 404, "not_found", "route"),
    ("the apply of a session whose id is too big", "POST", f"/api/sessions/{HUGE}/apply-local", None, 404, "not_found", "route"),
)


@pytest.mark.parametrize("label,method,path,raw,status,error,answered_by", SWEEP,
                         ids=[s[0] for s in SWEEP])
def test_no_endpoint_of_the_lifecycle_answers_with_a_server_error(server, label, method, path,
                                                                  raw, status, error, answered_by):
    """Every answer of the lifecycle is a status of its own and never the
    traceback of the server: a 500 in the sessions is a broken page of the
    dashboard, and the dashboard asks these answers on every visit.

    Where the platform cannot run the code of the sessions (Windows has no
    OS sandbox yet), the route that creates one refuses with a clean 409
    ``platform_unsupported`` before it looks at the body. That refusal is
    the right answer there, so the test accepts it — and only it.
    """
    st, body, ctype = _req(server, path, method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st < 500, f"{method} {path} ({label}) answered {st}: {text[:200]}"
    if answered_by == "route" and refuses(method, path):
        assert st == REFUSAL_STATUS, f"{method} {path} ({label}) answered {st}: {text[:200]}"
    else:
        assert st == status, f"{method} {path} ({label}) answered {st}: {text[:200]}"
    assert not any(m in text for m in _ERROR_MARKERS), \
        f"{method} {path} ({label}) leaked a traceback: {text[:200]}"
    assert ctype and "json" in ctype, f"{method} {path} ({label}) answered {ctype}"
    data = json.loads(text)  # a raise here is the failure
    if error is None:
        assert data.get("ok") is True, f"{method} {path} ({label}) answered {text[:200]}"
    else:
        assert data.get("ok") is False, f"{method} {path} ({label}) answered {text[:200]}"
        if answered_by == "route" and refuses(method, path):
            assert data.get("error") == REFUSAL_ERROR, \
                f"{method} {path} ({label}) answered {text[:200]}"
        else:
            assert data.get("error") == error, f"{method} {path} ({label}) answered {text[:200]}"


def test_the_missing_fields_are_named(server, tmp_path):
    """The answer of a bad body says which field is wrong: the repository,
    the base branch or the role. A person fixes the form with it.

    Where the platform cannot run the code of the sessions, the route
    refuses before it reads the body: there is no field to name there, and
    the refusal says what is wrong instead.
    """
    cases = (
        (_b(), "repo_path"),                                   # the empty body
        (_b(provider="mock", model="mock-1", repo_path=str(tmp_path)), "base_ref"),
        (_b(provider="mock", model="mock-1", role=42), "role"),
    )
    for body, field in cases:
        st, raw, _ = _req(server, "/api/sessions", "POST", raw=body)
        if refuses("POST", "/api/sessions"):
            assert st == REFUSAL_STATUS, raw
            assert json.loads(raw)["error"] == REFUSAL_ERROR
            continue
        assert st == 400, raw
        data = json.loads(raw)
        assert data["error"] == "validation_error", data
        assert data.get("field") == field, data


def test_the_sessions_of_the_machine_are_empty(server):
    """The list is a list: no session of the machine that runs the test is
    ever read here, and the answer is the one the page expects."""
    st, body, ctype = _req(server, "/api/sessions")
    assert st == 200
    assert "json" in ctype
    data = json.loads(body)
    assert data["ok"] is True
    assert data["items"] == []
    assert isinstance(data["max_running"], int)

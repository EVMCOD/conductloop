"""The refusal of the platform, proved on every platform (task #160).

Windows has no OS sandbox, so the code of the agent sessions is turned off
there: the route that creates a code session answers a clean 409
``platform_unsupported`` before it looks at the body of the request. That
answer is right — it says what is wrong — and it is never a 500.

The Windows job of the CI checks it on Windows. This file checks the same
thing everywhere: ``sys.platform`` is monkeypatched to ``win32``, so the
answer that the Windows job sees is proved here as well, and a change that
breaks it is caught by the CI of Linux and macOS — not only by the job that
nobody reads.
"""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

# The endpoints of the lifecycle of a session, with the bodies a request can
# carry. None of them may answer a 500 where the platform refuses.
LIFECYCLE = (
    ("the sessions", "GET", "/api/sessions", None),
    ("a session that is not there", "GET", "/api/sessions/999999", None),
    ("a new session", "POST", "/api/sessions", None),
    ("a new session with a broken body", "POST", "/api/sessions", b"{not json"),
    ("a new session with a body that is not an object", "POST", "/api/sessions", b"[1, 2]"),
    ("the tasks", "GET", "/api/sessions/tasks", None),
    ("a task with a broken body", "POST", "/api/sessions/tasks", b"{not json"),
    ("the start of a session that is not there", "POST", "/api/sessions/999999/start", None),
    ("the stop of a session that is not there", "POST", "/api/sessions/999999/stop", None),
    ("the close of a session that is not there", "POST", "/api/sessions/999999/close", None),
)

# The body of a request that creates a session: it is a good one, so the
# answer can only be about the platform.
GOOD_BODY = json.dumps({"provider": "mock", "model": "mock-1", "base_ref": "main"}).encode()


def _req(base: str, path: str, method: str = "GET", *, raw: bytes | None = None):
    """(status, the body, the content type) of a request.

    A 4xx is a status and not an exception: the tests are about them.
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
    """The real handler on an ephemeral port, on a throwaway machine."""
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
    monkeypatch.setattr(providers, "session_defaults",
                        lambda: {"provider": "mock", "model": "mock-1",
                                 "flat_rate": False, "budget_cost_cents": 0})
    routes_sessions.configure(provider_factory=lambda session: None)

    class _Quiet(DashboardHandler):
        def log_message(self, *args):  # silence the noise of every request
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                     daemon=True).start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        routes_sessions.configure()


@pytest.fixture()
def windows(monkeypatch):
    """This machine pretends to be Windows, for the length of a test.

    ``platform_caps.platform_id`` is the one answer that decides what the
    platform can do, and it is patched instead of ``sys.platform``: the
    urllib of the test reads ``sys.platform`` itself (it would look for the
    certificate store of Windows on a Mac).
    """
    from ops_dashboard import platform_caps

    monkeypatch.setattr(platform_caps, "platform_id", lambda: platform_caps.WINDOWS)


# ── the refusal itself ────────────────────────────────────────────────────

def test_the_platform_that_cannot_run_the_code_refuses_with_a_409(server, windows):
    """The route that creates a code session says the platform cannot run it.

    The answer is a 409 ``platform_unsupported``: a clean refusal that says
    what is wrong, not a crash and not a 500.
    """
    status, body, ctype = _req(server, "/api/sessions", "POST", raw=GOOD_BODY)
    assert status == 409, body[:300]
    data = json.loads(body)
    assert data["error"] == "platform_unsupported", body[:300]
    assert data["ok"] is False, body[:300]
    assert ctype and "json" in ctype
    assert "Traceback (most recent call last)" not in body.decode("utf-8", "replace")


def test_the_refusal_comes_before_the_body_is_read(server, windows):
    """A broken body does not change the answer: the platform refuses first.

    The refusal is about the platform, not about the body: a body that is
    not JSON is refused the same way, and says the same thing.
    """
    for raw in (b"{not json", b"", GOOD_BODY):
        status, body, _ = _req(server, "/api/sessions", "POST", raw=raw)
        assert status == 409, raw[:60]
        assert json.loads(body)["error"] == "platform_unsupported", body[:300]


def test_a_body_that_is_not_an_object_is_still_the_rule_of_the_wire(server, windows):
    """The body that is not a JSON object never reaches a route — anywhere.

    That rule is not the platform's: it is the rule of the wire format, and
    it is the same on Windows and on Linux. The answer says what is wrong,
    and it is a 400.
    """
    status, body, _ = _req(server, "/api/sessions", "POST", raw=b"[1, 2]")
    assert status == 400, body[:300]
    assert json.loads(body)["error"] == "body must be a JSON object"


def test_no_endpoint_of_the_lifecycle_answers_with_a_server_error(server, windows):
    """Not one of them answers a 500 where the platform refuses."""
    for label, method, path, raw in LIFECYCLE:
        status, body, ctype = _req(server, path, method, raw=raw)
        text = body.decode("utf-8", "replace")
        assert status < 500, f"{method} {path} ({label}) answered {status}: {text[:200]}"
        assert "Traceback (most recent call last)" not in text, f"{method} {path}: {text[:200]}"
        assert ctype and "json" in ctype, f"{method} {path} answered {ctype}"


def test_the_sessions_that_already_exist_are_still_listed(server, windows):
    """The refusal is about the code, not about the sessions.

    Reading the sessions is reading a table: it works on every platform,
    and a refusal there would hide the sessions of the user.
    """
    status, body, _ = _req(server, "/api/sessions")
    assert status == 200, body[:300]
    assert json.loads(body)["ok"] is True


def test_the_platform_page_says_that_the_code_is_off(server, windows):
    """``GET /api/platform`` says why: Windows has no sandbox for the code."""
    status, body, _ = _req(server, "/api/platform")
    assert status == 200, body[:300]
    data = json.loads(body)
    assert data["platform"] == "windows"
    code = data["code_execution"]
    assert code["available"] is False
    assert code["reason"] == "platform_unsupported"
    assert "Windows" in code["message"]


# ── and nothing changes where the platform can run the code ───────────────

def test_a_platform_that_can_run_the_code_is_not_refused(server, monkeypatch):
    """macOS and Linux answer what they always answered.

    The refusal belongs to the platform that cannot run the code; elsewhere
    the route says what is wrong with the request, as it always did.
    """
    from ops_dashboard import platform_caps

    monkeypatch.setattr(platform_caps, "platform_id", lambda: platform_caps.MACOS)
    status, body, _ = _req(server, "/api/sessions", "POST", raw=GOOD_BODY)
    assert status < 500, body[:300]
    assert status != 409 or json.loads(body).get("error") != "platform_unsupported", body[:300]

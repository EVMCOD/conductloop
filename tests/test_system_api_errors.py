"""The system and the auth API over the wire, with the broken inputs (task #143).

The system group is the "Actualizar ahora" button of the nav bar
(``ops_dashboard/routes_system.py``): the status of the code on disk and the
restart of the process. The auth group is the sign-in of the app
(``ops_dashboard/server.py``): the account, the log-in, the log-out and the
user of the session.

Every endpoint is asked here over HTTP — the real handler on an ephemeral
port — with the bodies a request can carry: the empty ones, the broken ones (a
body that is not JSON, a body that is not an object, a field that is not a
string) and the values that cannot exist. Every answer must be a status of
its own (200, 400, 401, 403, 404, 409), never a 500 with the traceback of
the server: the sign-in page asks these answers on every visit, and the
button restarts the app under the feet of the person who pressed it.

The restart is never a restart here: the exec is stubbed out for the whole
file, so a test can press the button without the process of the test suite
ever being replaced. The server of these tests stays on this machine: no
provider, no key, no network and no credit are ever spent here. The people in
the fixtures are fictional on purpose (``alex``, ``northwind``): no name of
the team is used.
"""
from __future__ import annotations

import http.cookiejar
import json
import re
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

# What a broken answer looks like in body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")

ALEX = "alex"                    # the name that is not there
NORTHWIND = "northwind"          # the name that is not there
EMAIL = "alex@example.com"        # the account of the test
PASSWORD = "northwind-secret"     # the password of the test

# The answers of the group that have a shape of their own (no "ok" in them).
_OWN_SHAPE = {
    "/api/system/update-status": ("update_available", "can_reload"),
    "/api/auth/me": ("user",),
}


def _b(**fields) -> bytes:
    """The body of a request, as it goes on the wire."""
    return json.dumps(fields).encode()


def _req(base: str, path: str, method: str = "GET", *, raw: bytes | None = None,
         headers: dict | None = None, opener=None):
    """(status, the body, the content type) of a request.

    A 400, a 404 or a 500 is a status and not an exception: the tests are
    about them. ``raw`` is the body of the request as it goes on the wire.
    """
    req = urllib.request.Request(f"{base}{path}", data=raw, method=method,
                                 headers=headers or {})
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    client = opener.open if opener else urllib.request.urlopen
    try:
        with client(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


class _Server:
    """The handler on an ephemeral port, and what it was asked to do."""

    def __init__(self, base: str, restarts: list, execs: list) -> None:
        self.base = base
        self.restarts = restarts   # the restarts the endpoint asked for
        self.execs = execs         # the execs that reached the process


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine: its own
    database, its own secrets, its own config and its own vault. The vault of
    the machine that runs the test is never touched."""
    from ops_dashboard import db as _db
    from ops_dashboard import server as _server
    from ops_dashboard import system_update
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "system.db")
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(tmp_path / "system.db"))
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPS_CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("OPS_VAULT_ROOT", str(tmp_path / "vault"))
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")
    _db.init_db()

    # The reload must never replace the process of the test suite: the exec
    # is stubbed out, and the restart it asks for is only written down.
    restarts: list = []
    execs: list = []
    monkeypatch.setattr(system_update, "schedule_restart",
                        lambda *a, **k: restarts.append(k))
    monkeypatch.setattr(system_update, "_exec_restart", lambda: execs.append(True))

    # The log-in counts the failures of an address: a test that fails a
    # log-in must not lock the next one out.
    _server._LOGIN_FAILS.clear()

    class _Quiet(DashboardHandler):
        def log_message(self, *args):  # silence the noise of every request
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)   # an ephemeral port
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                     daemon=True).start()
    try:
        yield _Server(f"http://127.0.0.1:{httpd.server_address[1]}", restarts, execs)
    finally:
        httpd.shutdown()
        httpd.server_close()


# Every endpoint of the group with the bodies a request can carry: the empty
# ones, the broken ones and the values that cannot exist.
SWEEP = (
    # ---- the system group ----
    ("the status of the code on disk", "GET", "/api/system/update-status", None, 200, None),
    ("the restart with a broken body", "POST", "/api/system/reload", b"not json", 200, None),
    ("the restart with a body that is not an object", "POST", "/api/system/reload", b"[1, 2]", 400,
     "body must be a JSON object"),
    ("the restart with an empty body", "POST", "/api/system/reload", _b(), 200, None),
    ("the restart with keys nobody asked for", "POST", "/api/system/reload", _b(unknown=NORTHWIND), 200, None),
    # ---- the account ----
    ("the account with a broken body", "POST", "/api/auth/signup", b"not json", 400, "invalid email"),
    ("the account with a body that is not an object", "POST", "/api/auth/signup",
     b"[1, 2]", 400, "body must be a JSON object"),
    ("the account with an empty body", "POST", "/api/auth/signup", _b(), 400, "invalid email"),
    ("the account without an email", "POST", "/api/auth/signup",
     _b(password=PASSWORD), 400, "invalid email"),
    ("the account with an email that is not one", "POST", "/api/auth/signup",
     _b(email=ALEX, password=PASSWORD), 400, "invalid email"),
    ("the account with a password that is too short", "POST", "/api/auth/signup",
     _b(email=EMAIL, password="short"), 400, "password too short (min 8 chars)"),
    ("the account with an email that is not a string", "POST", "/api/auth/signup",
     _b(email=123, password=PASSWORD), 400, "email must be a string"),
    ("the account with a password that is not a string", "POST", "/api/auth/signup",
     _b(email=EMAIL, password=123), 400, "password must be a string"),
    ("the account with a name that is not a string", "POST", "/api/auth/signup",
     _b(email=EMAIL, password=PASSWORD, name=123), 400, "name must be a string"),
    # ---- the log-in ----
    ("the log-in with a broken body", "POST", "/api/auth/login", b"not json", 400,
     "email and password required"),
    ("the log-in with a body that is not an object", "POST", "/api/auth/login",
     b"[1, 2]", 400, "body must be a JSON object"),
    ("the log-in with an empty body", "POST", "/api/auth/login", _b(), 400,
     "email and password required"),
    ("the log-in without a password", "POST", "/api/auth/login",
     _b(email=EMAIL), 400, "email and password required"),
    ("the log-in without an email", "POST", "/api/auth/login",
     _b(password=PASSWORD), 400, "email and password required"),
    ("the log-in with an email that is not a string", "POST", "/api/auth/login",
     _b(email=123, password=PASSWORD), 400, "email must be a string"),
    ("the log-in with a password that is not a string", "POST", "/api/auth/login",
     _b(email=EMAIL, password=123), 400, "password must be a string"),
    ("the log-in with an account that is not there", "POST", "/api/auth/login",
     _b(email="nobody@example.com", password=PASSWORD), 401, "invalid credentials"),
    # ---- the log-out and the user of the session ----
    ("the log-out", "POST", "/api/auth/logout", None, 200, None),
    ("the log-out with a broken body", "POST", "/api/auth/logout", b"not json", 200, None),
    ("the user of the session", "GET", "/api/auth/me", None, 200, None),
)


@pytest.mark.parametrize("label,method,path,raw,status,error", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_endpoint_of_the_system_and_the_auth_api_answers_with_a_server_error(
        server, label, method, path, raw, status, error):
    """Every answer of the two groups is a status of its own and never the
    traceback of the server: a 500 in the sign-in page is a page nobody can
    get into, and a 500 in the button is a restart nobody can see."""
    st, body, ctype = _req(server.base, path, method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st < 500, f"{method} {path} ({label}) answered {st}: {text[:200]}"
    assert st == status, f"{method} {path} ({label}) answered {st}: {text[:200]}"
    assert not any(m in text for m in _ERROR_MARKERS), \
        f"{method} {path} ({label}) leaked a traceback: {text[:200]}"
    assert ctype and "json" in ctype, f"{method} {path} ({label}) answered {ctype}"
    data = json.loads(text)  # a raise here is the failure
    if error is None:
        if path in _OWN_SHAPE:
            for key in _OWN_SHAPE[path]:
                assert key in data, f"{method} {path} ({label}) answered {text[:200]}"
        else:
            assert data.get("ok") is True, f"{method} {path} ({label}) answered {text[:200]}"
    else:
        assert data.get("error") == error, f"{method} {path} ({label}) answered {text[:200]}"
        if "ok" in data:
            assert data["ok"] is False, f"{method} {path} ({label}) answered {text[:200]}"


def test_every_path_of_the_two_groups_is_asked_here():
    """A path of the two groups that no case of this file asks is a path
    nobody watches: the sweep grows with the group."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard import server as _server
    from ops_dashboard.routing import router

    registered = {path for _method, path in router.registered() if path.startswith("/api/system/")}
    assert registered == {"/api/system/update-status", "/api/system/reload"}
    for template in registered:
        assert any(case[2] == template for case in SWEEP), \
            f"no case of the sweep asks {template}"

    # The auth paths live on the chain of the server, not on the registry.
    src = Path(_server.__file__).read_text(encoding="utf-8")
    auth_paths = set(re.findall(r'"/api/auth/([a-z]+)"', src))
    assert auth_paths == {"signup", "login", "logout", "me"}
    for name in sorted(auth_paths):
        assert any(case[2] == f"/api/auth/{name}" for case in SWEEP), \
            f"no case of the sweep asks /api/auth/{name}"


def test_the_restart_never_replaces_the_process_of_the_test_suite(server):
    """The button answers before the process dies, and the process of the
    test suite is never the one that dies: the exec is stubbed out."""
    st, body, ctype = _req(server.base, "/api/system/reload", "POST")
    assert st == 200, body
    assert "json" in ctype
    assert json.loads(body)["reloading"] is True
    assert server.restarts, "the restart was never asked for"
    assert server.execs == [], "the process was replaced"


def test_a_build_that_cannot_reload_itself_says_so(server, monkeypatch):
    """A frozen build has no checkout to restart from: it says that it
    cannot, and it does not crash."""
    from ops_dashboard import system_update

    monkeypatch.setattr(system_update, "can_reload", lambda: False)
    st, body, ctype = _req(server.base, "/api/system/reload", "POST")
    assert st == 409, body
    assert "json" in ctype
    assert json.loads(body)["error"] == "this build cannot reload itself"
    assert server.execs == [], "the process was replaced"


def test_the_system_group_is_for_the_owner_at_the_machine(server):
    """A request that came through a relay is not local: no status without a
    session, and no status at all with one."""
    from ops_dashboard import db

    st, body, ctype = _req(server.base, "/api/system/update-status",
                            headers={"X-Forwarded-For": "10.0.0.9"})
    assert st == 401, body
    assert "json" in ctype
    assert json.loads(body)["error"] == "authentication required"

    user = db.create_user(email=EMAIL, name=ALEX)
    token = db.create_session(user["id"])
    st, body, ctype = _req(server.base, "/api/system/update-status",
                            headers={"Cookie": f"ops_session={token}",
                                     "X-Forwarded-For": "10.0.0.9"})
    assert st == 403, body
    assert "json" in ctype
    assert json.loads(body)["error"] == "local only"


def test_the_restart_wants_the_csrf_token_of_the_session(server):
    """A browser with a session has to echo the token of the cookie: a page
    from another origin must not restart the app."""
    st, body, ctype = _req(server.base, "/api/system/reload", "POST",
                            headers={"Cookie": "ops_csrf=tok123"})
    assert st == 403, body
    assert "json" in ctype
    assert json.loads(body)["error"] == "csrf token missing or invalid"
    assert server.execs == [], "the process was replaced"


def test_the_wrong_method_of_a_path_of_the_two_groups_is_a_clean_404(server):
    """The group writes with POST and reads with GET: another method, and a
    path that does not exist, are a clean JSON 404 — never a crash."""
    for method, path in (("GET", "/api/system/reload"),
                          ("POST", "/api/system/update-status"),
                          ("POST", "/api/auth/me"),
                          ("GET", "/api/auth/nope"),
                          ("GET", "/api/system/nope")):
        st, body, ctype = _req(server.base, path, method)
        text = body.decode("utf-8", "replace")
        assert st == 404, f"{method} {path} answered {st}: {text[:200]}"
        assert "json" in (ctype or ""), f"{method} {path} answered {ctype}"
        assert json.loads(text)["error"] == "not found", f"{method} {path} answered {text[:200]}"
        assert not any(m in text for m in _ERROR_MARKERS), \
            f"{method} {path} leaked a traceback: {text[:200]}"


def test_the_account_the_sign_up_makes_can_log_in_and_out(server):
    """The whole way of the account: it is made, it logs in, the session
    knows the user, and the log-out forgets it."""
    pytest.importorskip("bcrypt", reason="the password of the account is hashed with bcrypt")
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    st, body, _ = _req(server.base, "/api/auth/signup", "POST",
                        raw=_b(email=EMAIL, password=PASSWORD), opener=opener)
    assert st == 200, body
    assert json.loads(body)["user"]["email"] == EMAIL

    st, body, _ = _req(server.base, "/api/auth/signup", "POST",
                        raw=_b(email=EMAIL, password=PASSWORD))
    assert st == 409, body
    assert json.loads(body)["error"] == "email already registered"

    st, body, _ = _req(server.base, "/api/auth/login", "POST",
                        raw=_b(email=EMAIL, password=PASSWORD), opener=opener)
    assert st == 200, body
    assert json.loads(body)["ok"] is True

    st, body, _ = _req(server.base, "/api/auth/login", "POST",
                        raw=_b(email=EMAIL, password=NORTHWIND))
    assert st == 401, body
    assert json.loads(body)["error"] == "invalid credentials"

    st, body, _ = _req(server.base, "/api/auth/me", opener=opener)
    assert st == 200, body
    assert json.loads(body)["user"]["email"] == EMAIL

    st, body, _ = _req(server.base, "/api/auth/logout", "POST", opener=opener)
    assert st == 200, body
    assert json.loads(body)["ok"] is True

    st, body, _ = _req(server.base, "/api/auth/me", opener=opener)
    assert st == 200, body
    assert json.loads(body)["user"] is None

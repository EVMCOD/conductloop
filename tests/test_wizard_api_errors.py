"""The wizard and the setup page over the wire, with the broken inputs (task #142).

The setup wizard lives in ``ops_dashboard/routes_onboarding.py``: the state of
the first run, the providers it offers, the local Ollama, the note folders it
found, the click that connects an AI, the two marks of the page (dismissed,
completed) and the sample workspace. The setup page answers from
``/api/setup/checklist`` (the checklist of the install) and from
``/api/library`` (the folders that are indexed).

Every endpoint is asked here over HTTP — the real handler on an ephemeral
port — with the bodies a request can carry: the empty ones, the broken ones (a
body that is not JSON, a body that is not an object, a provider that does not
exist, a folder that is not a folder) and the keys nobody asked for. Every
answer must be a status of its own (200, 400, 404, 409), never a 500 with the
traceback of the server: the wizard is the first thing a new user sees, and it
sees it before anything else works.

The server of these tests stays on this machine: no provider, no key, no
network and no credit are ever spent here. The people in the fixtures are
fictional on purpose (``alex``, ``northwind``): no name of the team is used.
"""
from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

# What a broken answer looks like in body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")

ALEX = "alex"                  # the name that is not there
NORTHWIND = "northwind"        # the name that is not there
NO_FOLDER = "/no/such/folder"  # a path that is not a folder of this machine

# The checklist of the install answers its own shape (the list of its checks),
# not the usual envelope of the API.
_OWN_SHAPE = {"/api/setup/checklist"}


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
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _raw(base: str, path: str, method: str = "GET", raw: bytes | None = None) -> bytes:
    """The whole conversation of one request, as the bytes on the wire.

    The client of the other tests stops at the length of the body, so it
    never sees an answer the server wrote after it. This one reads until the
    server closes the connection: a server that answers twice is visible here
    and nowhere else.
    """
    host, port = base.split("//")[1].split(":")
    body = raw or b""
    head = "".join([
        f"{method} {path} HTTP/1.0\r\n",
        f"Host: {host}:{port}\r\n",
        "Content-Type: application/json\r\n",
        f"Content-Length: {len(body)}\r\n",
        "\r\n",
    ]).encode()
    with socket.create_connection((host, int(port)), timeout=15) as sock:
        sock.sendall(head + body)
        chunks = []
        while True:
            try:
                part = sock.recv(65536)
            except TimeoutError:
                break
            if not part:
                break
            chunks.append(part)
    return b"".join(chunks)


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine: its own
    database, its own secrets, its own config and its own vault. The vault of
    the machine that runs the test is never touched."""
    from ops_dashboard import db as _db
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "wizard.db")
    _db.init_db()
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(tmp_path / "wizard.db"))
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPS_CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("OPS_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("OPS_VAULT_ROOT", str(tmp_path / "vault"))
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")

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


# Every endpoint of the group with the bodies a request can carry: the empty
# ones, the broken ones and the values that cannot exist.
SWEEP = (
    # ---- the reads of the wizard ----
    ("the state of the first run", "GET", "/api/onboarding/state", None, 200, None),
    ("the providers the wizard offers", "GET", "/api/onboarding/providers", None, 200, None),
    ("the local Ollama", "GET", "/api/onboarding/ollama", None, 200, None),
    ("the note folders the wizard found", "GET", "/api/onboarding/vaults", None, 200, None),
    ("the progress of the setup", "GET", "/api/onboarding/progress", None, 200, None),
    ("the sample workspace", "GET", "/api/onboarding/demo", None, 200, None),
    # ---- the click that connects an AI ----
    ("connect with a broken body", "POST", "/api/onboarding/connect", b"not json", 400, "bad_json"),
    ("connect with a body that is not an object", "POST", "/api/onboarding/connect", b"[1, 2]", 400,
     "body must be a JSON object"),
    ("connect with an empty body", "POST", "/api/onboarding/connect", _b(), 400, "bad_request"),
    ("connect with a provider that does not exist", "POST", "/api/onboarding/connect",
     _b(provider=NORTHWIND), 400, "bad_request"),
    ("connect with a provider that is not a name", "POST", "/api/onboarding/connect",
     _b(provider=123), 400, "bad_request"),
    ("connect with a provider and no key", "POST", "/api/onboarding/connect",
     _b(provider="anthropic"), 400, "bad_request"),
    ("connect with a key of spaces", "POST", "/api/onboarding/connect",
     _b(provider="anthropic", api_key="   "), 400, "bad_request"),
    ("connect with a key that is not a name", "POST", "/api/onboarding/connect",
     _b(provider="anthropic", api_key=123), 400, "bad_request"),
    ("connect with keys nobody asked for", "POST", "/api/onboarding/connect",
     _b(unknown=NORTHWIND), 400, "bad_request"),
    # ---- the two marks of the page ----
    ("dismiss", "POST", "/api/onboarding/dismiss", None, 200, None),
    ("dismiss with a broken body", "POST", "/api/onboarding/dismiss", b"not json", 200, None),
    ("complete", "POST", "/api/onboarding/complete", None, 200, None),
    ("complete with a broken body", "POST", "/api/onboarding/complete", b"not json", 200, None),
    # ---- the sample workspace ----
    ("the sample workspace with a broken body", "POST", "/api/onboarding/demo",
     b"not json", 400, "bad_json"),
    ("the sample workspace with a body that is not an object", "POST", "/api/onboarding/demo",
     b"[1, 2]", 400, "body must be a JSON object"),
    ("the sample workspace with an empty body", "POST", "/api/onboarding/demo", _b(), 200, None),
    ("the sample workspace with a language that does not exist", "POST", "/api/onboarding/demo",
     _b(lang=NORTHWIND), 200, None),
    ("the sample workspace with keys nobody asked for", "POST", "/api/onboarding/demo",
     _b(unknown=ALEX), 200, None),
    ("take the sample workspace away", "POST", "/api/onboarding/demo/clear", None, 200, None),
    # ---- the setup page ----
    ("the checklist of the install", "GET", "/api/setup/checklist", None, 200, None),
    ("the folders that are indexed", "GET", "/api/library", None, 200, None),
    ("the folders with a broken body", "POST", "/api/library", b"not json", 400, "bad_json"),
    ("the folders with a body that is not an object", "POST", "/api/library", b"[1, 2]", 400,
     "body must be a JSON object"),
    ("the folders with an empty body", "POST", "/api/library", _b(), 200, None),
    ("the folders with a folder that is not a list", "POST", "/api/library",
     _b(index_folders=NORTHWIND), 400, "bad_request"),
    ("the folders with a folder that is not a folder", "POST", "/api/library",
     _b(index_folders=NO_FOLDER), 400, "bad_request"),
    ("the folders with a folder that is not a path", "POST", "/api/library",
     _b(index_folders=[123]), 400, "bad_request"),
    ("the folders with a vault that is not a full path", "POST", "/api/library",
     _b(write_vault="notes"), 400, "bad_request"),
    ("the folders with a workspace that is not a path", "POST", "/api/library",
     _b(memory_workspace=123), 400, "bad_request"),
    ("the folders with a workspace that is not a folder", "POST", "/api/library",
     _b(memory_workspace=NO_FOLDER), 400, "bad_request"),
    ("the folders with keys nobody asked for", "POST", "/api/library",
     _b(unknown=NORTHWIND), 200, None),
)


@pytest.mark.parametrize("label,method,path,raw,status,error", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_endpoint_of_the_wizard_answers_with_a_server_error(server, label, method, path,
                                                               raw, status, error):
    """Every answer of the wizard and of the setup page is a status of its own
    and never the traceback of the server: a 500 in the wizard is a first
    run that stops on the first step."""
    st, body, ctype = _req(server, path, method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st < 500, f"{method} {path} ({label}) answered {st}: {text[:200]}"
    assert st == status, f"{method} {path} ({label}) answered {st}: {text[:200]}"
    assert not any(m in text for m in _ERROR_MARKERS), \
        f"{method} {path} ({label}) leaked a traceback: {text[:200]}"
    assert ctype and "json" in ctype, f"{method} {path} ({label}) answered {ctype}"
    data = json.loads(text)  # a raise here is the failure
    if error is None:
        if path in _OWN_SHAPE:
            assert data.get("checks"), f"{method} {path} ({label}) answered {text[:200]}"
        else:
            assert data.get("ok") is True, f"{method} {path} ({label}) answered {text[:200]}"
    else:
        assert data.get("ok") is False, f"{method} {path} ({label}) answered {text[:200]}"
        assert data.get("error") == error, f"{method} {path} ({label}) answered {text[:200]}"


def test_every_wizard_route_of_the_registry_is_asked_here():
    """A route of the wizard that no case of this file asks is a route nobody
    watches: the sweep grows with the group."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = {path for _method, path in router.registered()
                  if path.startswith(("/api/onboarding", "/api/setup"))}
    assert registered, "the wizard has no route of its own"
    for template in registered:
        assert any(case[2] == template for case in SWEEP), \
            f"no case of the sweep asks {template}"


def test_the_server_answers_once_and_not_twice(server):
    """One request, one answer.

    A body the server refuses (a body that is not JSON) is answered once and
    the request ends there: a second answer on the same connection is a
    broken stream for the browser, which never shows it.
    """
    for path, raw in (("/api/onboarding/connect", b"not json"),
                      ("/api/onboarding/demo", b"not json"),
                      ("/api/library", b"not json"),
                      ("/api/library/apply", b"not json"),
                      ("/api/library/link-orphans", b"not json")):
        answer = _raw(server, path, "POST", raw)
        assert answer.count(b"HTTP/1.") == 1, \
            f"POST {path} answered {answer.count(b'HTTP/1.')} times: {answer[:200]!r}"


def test_the_wrong_method_of_a_wizard_path_is_a_clean_404(server):
    """The wizard writes with POST and reads with GET: another method is a
    clean 404, never a crash of the server."""
    for method, path in (("GET", "/api/onboarding/connect"),
                         ("GET", "/api/onboarding/dismiss"),
                         ("POST", "/api/onboarding/state"),
                         ("DELETE", "/api/onboarding/demo")):
        st, body, _ = _req(server, path, method)
        text = body.decode("utf-8", "replace")
        assert st == 404, f"{method} {path} answered {st}: {text[:200]}"
        assert not any(m in text for m in _ERROR_MARKERS), \
            f"{method} {path} leaked a traceback: {text[:200]}"


def test_the_sample_workspace_is_loaded_once(server):
    """The sample workspace of the wizard: the click loads it, a second click
    loads it again (it replaces itself), and a workspace that already holds
    notes of its own is never mixed with it."""
    st, body, _ = _req(server, "/api/onboarding/demo", "POST", raw=_b(lang="en"))
    assert st == 200, body
    first = json.loads(body)
    assert first["ok"] is True
    assert first["demo_documents"] > 0

    st, body, _ = _req(server, "/api/onboarding/demo", "POST", raw=_b(lang="en"))
    assert st == 200, body
    assert json.loads(body)["demo_documents"] == first["demo_documents"]

    # A workspace with notes of its own is never mixed with the sample.
    from ops_dashboard import db

    db.create_document(source="obsidian", path="notes/real.md", title="real", content="text")
    st, body, _ = _req(server, "/api/onboarding/demo", "POST", raw=_b(lang="en"))
    assert st == 409, body
    data = json.loads(body)
    assert data["ok"] is False
    assert data["error"] == "already_has_notes"

    st, body, _ = _req(server, "/api/onboarding/demo/clear", "POST")
    assert st == 200, body
    assert json.loads(body)["demo_documents"] == 0


def test_the_wizard_forgets_the_first_run_when_it_is_dismissed(server):
    """The mark of the page: "not now" is remembered, and the machine is not
    on its first run any more."""
    st, body, _ = _req(server, "/api/onboarding/state")
    assert st == 200, body
    assert json.loads(body)["dismissed"] is False

    st, body, _ = _req(server, "/api/onboarding/dismiss", "POST")
    assert st == 200, body
    assert json.loads(body)["dismissed"] is True

    st, body, _ = _req(server, "/api/onboarding/state")
    assert st == 200, body
    state = json.loads(body)
    assert state["dismissed"] is True
    assert state["fresh"] is False

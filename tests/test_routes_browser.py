"""HTTP tests of the browser routes (``ops_dashboard/routes_browser.py``).

The in-app browser has a page, a stylesheet of its own and five JSON
endpoints: the clip of a page, the question about the page open in the
tab, and the sessions of the browser agent (its creation, its mode and
the approvals it waits for).

What is locked in here is that none of them answers with a 500:

* ``GET /browser`` answers with the page, with the policy of the server
  and with the security headers (``nosniff``): the window of the desktop
  app is the only place where this page is opened, and a page without a
  policy is a page anybody can inject into;
* every JSON endpoint answers with JSON — a clean 200, 201, 400, 404, 409
  or 413 — for the malformed bodies, the empty bodies and the unknown ids
  a request can carry;
* no answer of these routes carries the traceback of the server.

The server of the tests is the real ``DashboardHandler`` on an ephemeral
port, against a throwaway database. No network, no provider, no keys: the
brain of the tests answers with a canned sentence and no provider is set
up, so the answers do not depend on the machine that runs them.

    pytest tests/test_routes_browser.py -v
"""
from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest

# The routes of the module, as they are registered on the shared registry.
BROWSER_ROUTES = (
    ("GET", "/browser"),
    ("GET", "/browser.css"),
    ("POST", "/api/web/clip"),
    ("POST", "/api/brain/ask-page"),
    ("POST", "/api/sessions/browser"),
    ("POST", "/api/sessions/<sid>/browser-mode"),
    ("GET", "/api/sessions/<sid>/browser-approvals"),
    ("POST", "/api/sessions/<sid>/browser-approvals"),
)

# The page of the tests: nobody real, nothing that leaves the machine.
PAGE_URL = "https://northwind.example/releases"
PAGE_TITLE = "Northwind release notes"
PAGE_TEXT = "Northwind 4.2 is out: the browser agent reads the release notes."
ANSWER = "The page of Northwind announces the release of the version 4.2."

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


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """The real handler on a real port, with a throwaway database.

    The pattern of the other server tests: a temporary path for the
    database, the schema of that database, and the handler of the product
    on an ephemeral port. The environment is restored when the module is
    done, so the rest of the suite never sees this database.
    """
    data_dir = tmp_path_factory.mktemp("routes-browser")
    db_path = data_dir / "browser.db"

    patch = pytest.MonkeyPatch()
    patch.setenv("CONDUCTLOOP_DB_PATH", str(db_path))
    patch.setenv("OPS_DATA_DIR", str(data_dir))

    from ops_dashboard import brain, db
    from ops_dashboard.server import DashboardHandler
    from ops_dashboard.sessions import providers

    patch.setattr(db, "DB_PATH", db_path)
    db.init_db()

    # The brain of the tests reads a config of its own (empty): the keys of
    # the machine that runs them are not part of these answers.
    patch.setattr(brain, "CONFIG_PATH", data_dir / "config.json")
    # No provider is called: the answer of the brain is a canned sentence.
    patch.setattr(brain, "ask_with_deadline", lambda *_a, **_k: ANSWER)
    # No provider is set up: a session that asks for none is refused, and
    # the answer does not depend on the keys of the machine.
    patch.setattr(providers, "session_defaults",
                  lambda: dict(provider=None, model=None, flat_rate=False,
                               budget_cost_cents=providers.DEFAULT_BUDGET_CENTS))

    class _QuietHandler(DashboardHandler):
        def log_message(self, *_a):  # silence per-request stderr noise
            pass

    port = _free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _QuietHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        patch.undo()


# ── the requests of the tests ─────────────────────────────────────────────

def _request(base: str, method: str, path: str, payload=None, *,
             raw: bytes | None = None) -> tuple[int, object, str]:
    """(status, the headers, the body as text) of a request.

    A 400 or a 500 is a status and not an exception: the tests are about
    them.
    """
    data = raw
    if data is None and payload is not None:
        data = json.dumps(payload).encode("utf-8")
    headers = {"Accept-Language": "en"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, response.headers, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read().decode("utf-8", "replace")


def _get(base: str, path: str) -> tuple[int, object, str]:
    return _request(base, "GET", path)


def _post(base: str, path: str, payload=None, *, raw: bytes | None = None):
    """(status, the answer as an object, the answer as text).

    The object is None when the answer is not JSON: a route that answers
    with something else is a failure of its own.
    """
    status, _headers, text = _request(base, "POST", path, payload, raw=raw)
    try:
        return status, json.loads(text), text
    except ValueError:
        return status, None, text


def _raw_post(base: str, path: str, *, content_length: int,
              body: bytes = b"") -> tuple[int, str]:
    """A POST written by hand, byte by byte.

    Some answers are about the headers alone (a body that does not fit is
    refused before it is read), and urllib cannot write those.
    """
    parts = urlsplit(base)
    head = (f"POST {path} HTTP/1.1\r\nHost: {parts.hostname}:{parts.port}\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {content_length}\r\n\r\n").encode()
    sock = socket.create_connection((parts.hostname, parts.port), timeout=10)
    try:
        sock.sendall(head + body)
        sock.settimeout(10)
        chunks: list[bytes] = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    finally:
        sock.close()
    raw = b"".join(chunks)
    status = int(raw.split(b" ", 2)[1]) if b" " in raw else 0
    body_text = raw.split(b"\r\n\r\n", 1)[1] if b"\r\n\r\n" in raw else ""
    return status, body_text.decode("utf-8", "replace")


def _looks_like_a_server_error(text: str) -> bool:
    """True when the body of the answer carries the traceback of the server."""
    return any(marker in text for marker in _ERROR_MARKERS)


# ── the state of the tests ────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _the_sessions_of_a_test_do_not_outlive_it(server):
    """The sessions of a test are forgotten before the next one.

    The app allows three active sessions at a time and every test of this
    module opens one or two of them; they share the database of the
    module, so the ones of a finished test are removed.
    """
    yield
    from ops_dashboard import db

    with db.db() as conn:
        conn.execute("DELETE FROM path_claims")
        conn.execute("DELETE FROM session_messages")
        conn.execute("DELETE FROM session_events")
        conn.execute("DELETE FROM session_tasks")
        conn.execute("DELETE FROM agent_sessions")
        conn.execute("DELETE FROM agent_logs WHERE action = 'approval_proposed'")


@pytest.fixture()
def repo(tmp_path):
    """A directory that stands for the repository of a code session."""
    return str(tmp_path)


def _new_browser_session(base: str, mode: str = "read", **extra) -> int:
    """A session of the browser agent, created through the API.

    The id it answers with is the one the routes of the module take.
    """
    status, body, text = _post(base, "/api/sessions/browser",
                                dict(provider="mock", browser_mode=mode, **extra))
    assert status == 201, text
    return int(body["session"]["id"])


def _code_session(repo: str) -> int:
    """A session of the code kind: it has a repository, and no browser.

    It is written straight into the store of the sessions: a session of
    the code kind opens a worktree, and a worktree is a repository of the
    developer's. The tests do not need one: they only need a session that
    is not a browser session.
    """
    from ops_dashboard import routes_sessions as rs

    store = rs._store()
    store.mark_repo(repo)
    return store.create_session(name="Northwind engineer", role="engineer",
                                provider="mock", model="mock-1", repo_path=repo,
                                base_ref="HEAD", budget_cost_cents=0, key_ref=None,
                                scope_globs=())


def _pending_approval(session_id: int) -> int:
    """An approval waiting for the person, as the browser tools leave it.

    The approvals of the browser live in the queue of the agents: the
    route reads them and the person answers them.
    """
    from ops_dashboard import routes_sessions as rs
    from ops_dashboard.sessions import browser as sb

    return sb.add_browser_approval(
        rs._store(), session_id,
        dict(op="click", url=PAGE_URL, effect="confirm:payment", dom_hash="0f1e2d3c"),
        reason="The browser agent of Northwind wants to click the buy button")


# ── the routes are registered ─────────────────────────────────────────────

def test_the_browser_routes_are_registered():
    """Every route of the module is on the shared registry.

    A route that is written but never registered is a 404 that nobody
    sees until somebody opens the page that asks for it.
    """
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = set(router.registered())
    for method, path in BROWSER_ROUTES:
        assert (method, path) in registered, (method, path)


# ── the page ──────────────────────────────────────────────────────────────

def test_the_browser_page_answers_with_a_document(server):
    """200, a document, the policy of the server and the security headers.

    The page is opened in the window of the desktop app and nowhere else:
    it is the only page of the product that talks to the native tabs, so
    it is the one a page of another origin would try to inject into.
    """
    status, headers, text = _get(server, "/browser")
    assert status == 200, text[:200]
    assert "html" in headers.get("Content-Type", "").lower()
    assert "<html" in text.lower() and "</html>" in text.lower()
    assert "<title" in text.lower()
    policy = headers.get("Content-Security-Policy", "")
    assert policy, "the page answers without a policy of its own"
    assert "default-src 'self'" in policy
    assert "object-src 'none'" in policy
    assert headers.get("X-Content-Type-Options") == "nosniff"
    assert headers.get("X-Frame-Options") == "DENY"
    assert not _looks_like_a_server_error(text)


def test_the_stylesheet_of_the_browser_page_is_served(server):
    """The stylesheet has a route of its own: without it the window opens
    without a style, and nothing else says so."""
    status, headers, text = _get(server, "/browser.css")
    assert status == 200
    assert "css" in headers.get("Content-Type", "").lower()
    assert text.strip()


def test_a_page_that_is_not_there_answers_a_clean_404(server, tmp_path, monkeypatch):
    """A file that is renamed (or a build that leaves it out) must not
    answer with the traceback of the server.

    The page asks for its own file: an error there is an empty window and
    nothing else says why.
    """
    from ops_dashboard import routes_browser

    monkeypatch.setattr(routes_browser, "_WEB", tmp_path)  # a directory without the files
    for path in ("/browser", "/browser.css"):
        status, _headers, text = _get(server, path)
        assert status == 404, f"{path} answered {status}"
        assert not _looks_like_a_server_error(text)


# ── the clip of a page ────────────────────────────────────────────────────

def test_a_page_is_clipped(server):
    """The clip of a page: it is stored in the library, and the answer says
    what was stored."""
    status, body, text = _post(server, "/api/web/clip", dict(
        url=PAGE_URL, title=PAGE_TITLE, text=PAGE_TEXT))
    assert status == 200, text[:200]
    assert body["ok"] is True
    assert body["path"] == PAGE_URL
    assert body["chars"] > 0

    from ops_dashboard import db

    stored = db.get_document(body["id"])
    assert stored is not None
    assert stored["source"] == "web"
    assert stored["path"] == PAGE_URL


def test_a_clip_without_a_url_is_refused(server):
    """An empty body has no page in it: the route says so."""
    status, body, text = _post(server, "/api/web/clip", dict())
    assert status == 400, text[:200]
    assert body["ok"] is False
    assert body["error"] == "bad_url"


def test_a_clip_of_a_page_that_is_not_a_web_page_is_refused(server):
    """Only http(s) pages can be clipped."""
    status, body, _ = _post(server, "/api/web/clip",
                            dict(url="ftp://northwind.example", text=PAGE_TEXT))
    assert status == 400
    assert body["error"] == "bad_url"


def test_a_clip_with_a_malformed_body_is_refused(server):
    """A body that is not JSON is a bad request, not a broken server."""
    status, body, text = _post(server, "/api/web/clip", raw=b"{not json")
    assert status == 400, text[:200]
    assert body["ok"] is False
    assert body["error"] == "bad_json"


def test_a_clip_with_a_body_that_is_not_an_object_is_refused(server):
    """A clip is an object: a list of numbers is not one.

    The guard of the request layer says it before the route runs (task
    #159): a 400 that says what is wrong.
    """
    status, body, _ = _post(server, "/api/web/clip", raw=b"[1, 2]")
    assert status == 400
    assert body["error"] == "body must be a JSON object"


def test_a_clip_without_a_body_is_refused(server):
    """No body at all: there is nothing to clip."""
    status, body, _ = _post(server, "/api/web/clip", raw=b"")
    assert status == 400
    assert body["error"] == "bad_size"


def test_a_clip_that_is_too_big_is_refused(server):
    """A body that does not fit is refused before it is read.

    The guard of the request layer holds the limit of the endpoint (it
    reads the body to know what it is), so it is the one that refuses the
    body that does not fit, and it refuses it without waiting for it.
    """
    from ops_dashboard.routes_browser import MAX_CLIP_BODY

    status, text = _raw_post(server, "/api/web/clip", content_length=MAX_CLIP_BODY + 1)
    assert status == 413, text[:200]
    assert "body must be <=" in json.loads(text)["error"]


# ── the question about the page ───────────────────────────────────────────

def test_the_page_open_in_the_tab_is_asked_about(server):
    """The question about the page: the answer comes back with the page."""
    status, body, text = _post(server, "/api/brain/ask-page", dict(
        question="What does this page announce?",
        page=dict(url=PAGE_URL, title=PAGE_TITLE, text=PAGE_TEXT),
        provider="mock"))
    assert status == 200, text[:200]
    assert body["ok"] is True
    assert body["answer"] == ANSWER
    assert body["url"] == PAGE_URL
    assert body["title"] == PAGE_TITLE


def test_a_question_without_a_question_is_refused(server):
    """An empty body asks nothing: the route says so."""
    status, body, text = _post(server, "/api/brain/ask-page", dict())
    assert status == 400, text[:200]
    assert body["ok"] is False
    assert body["error"] == "question_required"


def test_a_question_with_a_malformed_body_is_refused(server):
    status, body, _ = _post(server, "/api/brain/ask-page", raw=b"{not json")
    assert status == 400
    assert body["error"] == "bad_json"


def test_a_question_with_a_body_that_is_not_an_object_is_refused(server):
    """The guard of the request layer refuses it before the route runs."""
    status, body, _ = _post(server, "/api/brain/ask-page", raw=b"[1, 2]")
    assert status == 400
    assert body["error"] == "body must be a JSON object"


def test_a_question_with_a_page_that_is_not_an_object_is_refused(server):
    """The page of the tab is an object: a string is not one."""
    status, body, _ = _post(server, "/api/brain/ask-page",
                            dict(question="What?", page="the page of Northwind"))
    assert status == 400
    assert body["error"] == "bad_payload"


def test_a_question_for_a_provider_that_is_not_ours_is_refused(server):
    """A provider that is not one of the brain's is a bad request.

    It used to be answered as a broken JSON body, which sent the person
    looking at the wrong thing.
    """
    status, body, text = _post(server, "/api/brain/ask-page", dict(
        question="What does this page announce?",
        page=dict(url=PAGE_URL, title=PAGE_TITLE, text=PAGE_TEXT),
        provider="northwind-ai"))
    assert status == 400, text[:200]
    assert body["ok"] is False
    assert body["error"] == "unknown_provider"


# ── the sessions of the browser agent ─────────────────────────────────────

def test_a_browser_session_is_created(server):
    """A session of the browser agent: no repository, a mode and a budget."""
    status, body, text = _post(server, "/api/sessions/browser", dict(
        provider="mock", browser_mode="read", name="Northwind reader"))
    assert status == 201, text[:200]
    assert body["ok"] is True
    session = body["session"]
    assert session["role"] == "browser"
    assert session["browser_mode"] == "read"
    assert session["provider"] == "mock"
    assert session["repo_path"] is None
    assert session["budget_cost_cents"] > 0
    # The desktop app is not here: the bridge of the browser is not there.
    assert body["bridge_available"] is False


def test_a_browser_session_with_a_prompt_gets_a_task(server):
    """The prompt of the person becomes the task of the session."""
    status, body, text = _post(server, "/api/sessions/browser", dict(
        provider="mock", browser_mode="read",
        prompt="Read the release notes of Northwind"))
    assert status == 201, text[:200]
    task = body["task"]
    assert task["status"] == "queued"
    assert task["assigned_session_id"] == body["session"]["id"]
    assert "Northwind" in task["title"]


def test_a_browser_session_without_a_provider_is_refused(server):
    """No provider is set up: the route says so instead of guessing one."""
    status, body, text = _post(server, "/api/sessions/browser", dict())
    assert status == 400, text[:200]
    assert body["ok"] is False
    assert body["error"] == "validation_error"
    assert body["field"] == "provider"


def test_a_browser_session_with_a_provider_that_is_not_ours_is_refused(server):
    status, body, _ = _post(server, "/api/sessions/browser", dict(provider="northwind-ai"))
    assert status == 400
    assert body["error"] == "validation_error"
    assert body["field"] == "provider"


def test_a_browser_session_with_a_mode_that_is_not_a_mode_is_refused(server):
    """The mode of a browser session is 'read' or 'act'."""
    status, body, _ = _post(server, "/api/sessions/browser",
                            dict(provider="mock", browser_mode="off"))
    assert status == 400
    assert body["error"] == "validation_error"
    assert body["field"] == "browser_mode"


def test_a_browser_session_with_a_malformed_body_is_refused(server):
    status, body, _ = _post(server, "/api/sessions/browser", raw=b"{not json")
    assert status == 400
    assert body["error"] == "invalid_json"


def test_a_browser_session_with_a_budget_that_is_not_a_number_is_refused(server):
    """A budget is a number of cents: a string is not one."""
    status, body, _ = _post(server, "/api/sessions/browser",
                            dict(provider="mock", budget_cost_cents="500"))
    assert status == 400
    assert body["error"] == "validation_error"
    assert body["field"] == "budget_cost_cents"


def test_a_browser_session_with_an_iteration_limit_that_is_not_a_number_is_refused(server):
    status, body, _ = _post(server, "/api/sessions/browser",
                            dict(provider="mock", max_iterations="many"))
    assert status == 400
    assert body["error"] == "validation_error"
    assert body["field"] == "max_iterations"


# ── the mode of a browser session ─────────────────────────────────────────

def test_the_mode_of_a_browser_session_is_changed(server):
    """The person decides what the agent may do: 'read' or 'act'."""
    sid = _new_browser_session(server, "read")
    status, body, text = _post(server, f"/api/sessions/{sid}/browser-mode",
                               dict(browser_mode="act"))
    assert status == 200, text[:200]
    assert body["ok"] is True
    assert body["session"]["browser_mode"] == "act"


def test_the_mode_of_a_session_that_does_not_exist_is_refused(server):
    """An id that is not a session is a 404, not a 500."""
    status, body, text = _post(server, "/api/sessions/999999/browser-mode",
                               dict(browser_mode="act"))
    assert status == 404, text[:200]
    assert body["ok"] is False
    assert body["error"] == "not_found"


def test_the_mode_of_a_session_that_is_not_a_number_is_refused(server):
    status, body, _ = _post(server, "/api/sessions/northwind/browser-mode",
                            dict(browser_mode="act"))
    assert status == 404
    assert body["error"] == "not_found"


def test_the_mode_of_a_session_that_is_not_a_browser_one_is_refused(server, repo):
    """A session of the code kind has no browser: its mode is not there."""
    sid = _code_session(repo)
    status, body, text = _post(server, f"/api/sessions/{sid}/browser-mode",
                               dict(browser_mode="act"))
    assert status == 409, text[:200]
    assert body["ok"] is False
    assert body["error"] == "invalid_state"


def test_a_mode_that_is_not_a_mode_is_refused(server):
    sid = _new_browser_session(server, "read")
    status, body, _ = _post(server, f"/api/sessions/{sid}/browser-mode",
                            dict(browser_mode="off"))
    assert status == 400
    assert body["error"] == "validation_error"
    assert body["field"] == "browser_mode"


def test_a_mode_with_a_malformed_body_is_refused(server):
    sid = _new_browser_session(server, "read")
    status, body, _ = _post(server, f"/api/sessions/{sid}/browser-mode", raw=b"{not json")
    assert status == 400
    assert body["error"] == "invalid_json"


# ── the approvals of the browser agent ────────────────────────────────────

def test_the_approvals_of_a_session_are_listed(server):
    """The approvals of a session: the ones waiting for the person."""
    sid = _new_browser_session(server, "act")
    aid = _pending_approval(sid)
    status, body, text = _request(server, "GET", f"/api/sessions/{sid}/browser-approvals")
    assert status == 200, text[:200]
    payload = json.loads(text)
    assert payload["ok"] is True
    assert aid in [a["id"] for a in payload["approvals"]]


def test_the_approvals_of_a_session_that_does_not_exist_are_refused(server):
    status, body, text = _request(server, "GET", "/api/sessions/999999/browser-approvals")
    assert status == 404, text[:200]
    assert json.loads(text)["error"] == "not_found"


def test_an_approval_is_approved(server):
    """The person approves: the approval leaves the queue of the pending
    ones (an approval is single use)."""
    sid = _new_browser_session(server, "act")
    aid = _pending_approval(sid)
    status, body, text = _post(server, f"/api/sessions/{sid}/browser-approvals",
                               dict(decision="approve", id=aid))
    assert status == 200, text[:200]
    assert body["ok"] is True
    assert body["decision"] == "approve"

    _status, _headers, text = _request(server, "GET", f"/api/sessions/{sid}/browser-approvals")
    assert aid not in [a["id"] for a in json.loads(text)["approvals"]]


def test_an_approval_is_rejected(server):
    sid = _new_browser_session(server, "act")
    aid = _pending_approval(sid)
    status, body, text = _post(server, f"/api/sessions/{sid}/browser-approvals",
                               dict(decision="reject", id=aid))
    assert status == 200, text[:200]
    assert body["decision"] == "reject"


def test_an_approval_of_another_session_is_refused(server):
    """The approvals are bound to their session: the bar of one session
    does not answer for another."""
    sid = _new_browser_session(server, "act")
    other = _new_browser_session(server, "act")
    aid = _pending_approval(sid)
    status, body, text = _post(server, f"/api/sessions/{other}/browser-approvals",
                               dict(decision="approve", id=aid))
    assert status == 409, text[:200]
    assert body["ok"] is False
    assert body["error"] == "invalid_state"


def test_an_approval_that_does_not_exist_is_refused(server):
    sid = _new_browser_session(server, "act")
    status, body, text = _post(server, f"/api/sessions/{sid}/browser-approvals",
                               dict(decision="approve", id=999999))
    assert status == 409, text[:200]
    assert body["error"] == "invalid_state"


def test_a_decision_that_is_not_a_decision_is_refused(server):
    """The decision of the person is 'approve' or 'reject'."""
    sid = _new_browser_session(server, "act")
    status, body, _ = _post(server, f"/api/sessions/{sid}/browser-approvals",
                            dict(decision="maybe", id=1))
    assert status == 400
    assert body["error"] == "validation_error"
    assert body["field"] == "decision"


def test_a_decision_without_an_id_is_refused(server):
    sid = _new_browser_session(server, "act")
    status, body, _ = _post(server, f"/api/sessions/{sid}/browser-approvals",
                            dict(decision="approve"))
    assert status == 400
    assert body["error"] == "validation_error"
    assert body["field"] == "id"


def test_a_decision_with_an_id_that_is_not_a_number_is_refused(server):
    sid = _new_browser_session(server, "act")
    status, body, _ = _post(server, f"/api/sessions/{sid}/browser-approvals",
                            dict(decision="approve", id="first"))
    assert status == 400
    assert body["error"] == "validation_error"
    assert body["field"] == "id"


def test_a_decision_with_a_malformed_body_is_refused(server):
    sid = _new_browser_session(server, "act")
    status, body, _ = _post(server, f"/api/sessions/{sid}/browser-approvals", raw=b"{not json")
    assert status == 400
    assert body["error"] == "invalid_json"


# ── the sweep: no route of the browser answers with a 500 ─────────────────

# Every route of the module, with the bodies a request can carry: the good
# ones, the empty ones, the broken ones and the ones of an id that is not
# there. The answer of each of them is a status and never a traceback.
SWEEP = (
    ("page", "GET", "/browser", None),
    ("stylesheet", "GET", "/browser.css", None),
    ("clip", "POST", "/api/web/clip", json.dumps(dict(
        url=PAGE_URL, title=PAGE_TITLE, text=PAGE_TEXT)).encode()),
    ("clip empty", "POST", "/api/web/clip", b"{}"),
    ("clip broken", "POST", "/api/web/clip", b"{not json"),
    ("clip list", "POST", "/api/web/clip", b"[1, 2]"),
    ("clip string", "POST", "/api/web/clip", b'"a page"'),
    ("clip null", "POST", "/api/web/clip", b"null"),
    ("clip no body", "POST", "/api/web/clip", b""),
    ("clip bad url", "POST", "/api/web/clip", b'{"url": 5}'),
    ("clip empty page", "POST", "/api/web/clip", b'{"url": "https://northwind.example", "text": "  "}'),
    ("ask", "POST", "/api/brain/ask-page", json.dumps(dict(
        question="What does this page announce?",
        page=dict(url=PAGE_URL, title=PAGE_TITLE, text=PAGE_TEXT),
        provider="mock")).encode()),
    ("ask empty", "POST", "/api/brain/ask-page", b"{}"),
    ("ask broken", "POST", "/api/brain/ask-page", b"{not json"),
    ("ask list", "POST", "/api/brain/ask-page", b"[1, 2]"),
    ("ask bad page", "POST", "/api/brain/ask-page", b'{"question": "What?", "page": "a page"}'),
    ("ask bad provider", "POST", "/api/brain/ask-page",
     b'{"question": "What?", "provider": "northwind-ai", "page": {"url": "https://northwind.example", "text": "x"}}'),
    ("session", "POST", "/api/sessions/browser", b'{"provider": "mock", "browser_mode": "read"}'),
    ("session empty", "POST", "/api/sessions/browser", b"{}"),
    ("session broken", "POST", "/api/sessions/browser", b"{not json"),
    ("session bad provider", "POST", "/api/sessions/browser", b'{"provider": "northwind-ai"}'),
    ("session bad mode", "POST", "/api/sessions/browser", b'{"provider": "mock", "browser_mode": "off"}'),
    ("session bad budget", "POST", "/api/sessions/browser", b'{"provider": "mock", "budget_cost_cents": "500"}'),
    ("session bad iterations", "POST", "/api/sessions/browser", b'{"provider": "mock", "max_iterations": "many"}'),
    ("mode unknown", "POST", "/api/sessions/999999/browser-mode", b'{"browser_mode": "act"}'),
    ("mode broken", "POST", "/api/sessions/999999/browser-mode", b"{not json"),
    ("mode bad value", "POST", "/api/sessions/999999/browser-mode", b'{"browser_mode": "off"}'),
    ("approvals unknown", "GET", "/api/sessions/999999/browser-approvals", None),
    ("decide unknown", "POST", "/api/sessions/999999/browser-approvals", b'{"decision": "approve", "id": 1}'),
    ("decide broken", "POST", "/api/sessions/999999/browser-approvals", b"{not json"),
    ("decide bad decision", "POST", "/api/sessions/999999/browser-approvals", b'{"decision": "maybe", "id": 1}'),
    ("decide bad id", "POST", "/api/sessions/999999/browser-approvals", b'{"decision": "approve", "id": "first"}'),
)


@pytest.mark.parametrize("label,method,path,raw", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_route_of_the_browser_answers_with_a_server_error(server, label, method, path, raw):
    """Every route of the module answers with a status and never with the
    traceback of the server.

    A 500 in the browser is invisible: the window shows an empty page and
    the person has no way of knowing what went wrong.
    """
    status, headers, text = _request(server, method, path, raw=raw)
    assert status < 500, f"{method} {path} ({label}) answered {status}: {text[:300]}"
    assert not _looks_like_a_server_error(text), f"{method} {path} ({label}) leaked a traceback"
    if path.startswith("/api/"):
        assert "json" in headers.get("Content-Type", "").lower(), \
            f"{method} {path} ({label}) answered {headers.get('Content-Type')}"
        assert json.loads(text) is not None


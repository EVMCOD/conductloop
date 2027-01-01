"""The chat API over the wire, with the broken inputs (task #141).

The chat lives in ``ops_dashboard/routes_chat.py`` and ``ops_dashboard/team_chat.py``:
the roster of the agents, the list of the conversations, one conversation, the
pin of the sidebar, the delete of a conversation and the send of a message.

Every endpoint is asked here over HTTP — the real handler on an ephemeral
port — with the bodies a request can carry: the empty ones, the broken ones (a
body that is not JSON, a body that is not an object, a name where an id
belongs) and the ids that no row can ever have. Every answer must be a status
of its own (200, 400, 404), never a 500 with the traceback of the server: the
chat page asks these answers on every visit.

The export of a conversation is not a route of its own: the Markdown is built
in the browser from the answer of ``GET /api/chat/threads/<id>`` (the export
button of ``web/chat.js``), so that answer is the one that is tested here.

The server of these tests stays on this machine: no provider, no key, no
network and no credit are ever spent here — the only answer that is written
comes from the mock provider, which never leaves the machine. The people in
the fixtures are fictional (``alex``, ``northwind``): no name of the team.
"""
from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")

ALEX = "alex"                    # the name that is not there
NORTHWIND = "northwind"          # the name that is not there
MISSING = 999999                 # the id of a conversation that is not there
HUGE = "99999999999999999999"    # the id no row of the database can ever have
GONE = "nonexistent-thread-999"  # a thread id that is not a number at all

# Every route of the group, as the registry of the app declares it.
CHAT_ROUTES = (
    "/api/chat/agents",
    "/api/chat/threads",
    "/api/chat/search",
    "/api/chat/threads/<thread_id>",
    "/api/chat/threads/<thread_id>/delete",
    "/api/chat/threads/<thread_id>/pin",
    "/api/chat/threads/<thread_id>/fork",
    "/api/chat/threads/<thread_id>/project",
    "/api/chat/delegate",
    "/api/chat/send",
)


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
    database, its own secrets, its own config and its own vault. The vault of
    the machine that runs the test is never touched."""
    from ops_dashboard import db as _db
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "chat.db")
    _db.init_db()
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPS_CONFIG_PATH", str(tmp_path / "config.json"))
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
# ones, the broken ones and the ids that no row can ever have.
SWEEP = (
    # ---- the reads ----
    ("the agents of the chat", "GET", "/api/chat/agents", None, 200, None),
    ("the conversations", "GET", "/api/chat/threads", None, 200, None),
    ("the conversations of an agent", "GET", "/api/chat/threads?agent=builtin:ceo", None, 200, None),
    ("the conversations of an agent that is not there", "GET", "/api/chat/threads?agent=northwind", None, 200, None),
    ("the search of a conversation", "GET", "/api/chat/threads?q=northwind", None, 200, None),
    ("the search of nothing", "GET", "/api/chat/threads?q=", None, 200, None),
    # ---- the instant search of every chat (task #275) ----
    ("the instant search of a word", "GET", "/api/chat/search?q=northwind", None, 200, None),
    ("the instant search of nothing", "GET", "/api/chat/search?q=", None, 200, None),
    ("the instant search without a word", "GET", "/api/chat/search", None, 200, None),
    ("the instant search with a limit that is not a number", "GET",
     "/api/chat/search?q=northwind&limit=abc", None, 400, "bad_request"),
    ("the instant search with a negative limit", "GET",
     "/api/chat/search?q=northwind&limit=-1", None, 400, "bad_request"),
    ("a conversation that is not there", "GET", f"/api/chat/threads/{MISSING}", None, 404, "not_found"),
    ("a conversation whose id is a name", "GET", f"/api/chat/threads/{ALEX}", None, 404, "not_found"),
    ("a conversation whose id is not a number", "GET", f"/api/chat/threads/{GONE}", None, 404, "not_found"),
    ("a conversation whose id is too big", "GET", f"/api/chat/threads/{HUGE}", None, 404, "not_found"),
    # ---- the delete of a conversation ----
    ("delete a conversation that is not there", "POST", f"/api/chat/threads/{MISSING}/delete", None, 404, "not_found"),
    ("delete a conversation whose id is a name", "POST", f"/api/chat/threads/{GONE}/delete", None, 404, "not_found"),
    ("delete a conversation whose id is too big", "POST", f"/api/chat/threads/{HUGE}/delete", None, 404, "not_found"),
    # ---- the pin of the sidebar ----
    ("pin a conversation that is not there", "POST", f"/api/chat/threads/{MISSING}/pin",
     _b(pinned=True), 404, "not_found"),
    ("pin a conversation whose id is a name", "POST", f"/api/chat/threads/{GONE}/pin",
     _b(pinned=True), 404, "not_found"),
    ("pin a conversation whose id is too big", "POST", f"/api/chat/threads/{HUGE}/pin",
     _b(pinned=True), 404, "not_found"),
    ("pin with a broken body", "POST", f"/api/chat/threads/{MISSING}/pin", b"not json", 400, "bad_json"),
    ("pin with a body that is not an object", "POST", f"/api/chat/threads/{MISSING}/pin",
     b"[1, 2]", 400, "body must be a JSON object"),
    ("pin with a pinned that is not a bool", "POST", f"/api/chat/threads/{MISSING}/pin",
     _b(pinned=NORTHWIND), 400, "bad_request"),
    # ---- the branch of a conversation ----
    ("branch a conversation that is not there", "POST", f"/api/chat/threads/{MISSING}/fork",
     None, 404, "not_found"),
    ("branch a conversation whose id is a name", "POST", f"/api/chat/threads/{GONE}/fork",
     None, 404, "not_found"),
    ("branch a conversation whose id is too big", "POST", f"/api/chat/threads/{HUGE}/fork",
     None, 404, "not_found"),
    ("branch with a broken body", "POST", f"/api/chat/threads/{MISSING}/fork",
     b"not json", 400, "bad_json"),
    ("branch with a body that is not an object", "POST", f"/api/chat/threads/{MISSING}/fork",
     b"[1, 2]", 400, "body must be a JSON object"),
    ("branch with a message that is not a number", "POST", f"/api/chat/threads/{MISSING}/fork",
     _b(message_id=NORTHWIND), 400, "bad_request"),
    ("branch with a title that is not a string", "POST", f"/api/chat/threads/{MISSING}/fork",
     _b(title=42), 400, "bad_request"),
    # ---- the project of a conversation (task #272) ----
    ("the project of a conversation that is not there", "POST", f"/api/chat/threads/{MISSING}/project",
     _b(project_key="mosaic"), 404, "not_found"),
    ("the project of a conversation whose id is a name", "POST", f"/api/chat/threads/{GONE}/project",
     _b(project_key="mosaic"), 404, "not_found"),
    ("the project of a conversation whose id is too big", "POST", f"/api/chat/threads/{HUGE}/project",
     _b(project_key="mosaic"), 404, "not_found"),
    ("the project with a broken body", "POST", f"/api/chat/threads/{MISSING}/project",
     b"not json", 400, "bad_json"),
    ("the project with a body that is not an object", "POST", f"/api/chat/threads/{MISSING}/project",
     b"[1, 2]", 400, "body must be a JSON object"),
    ("the project with a key that is not text", "POST", f"/api/chat/threads/{MISSING}/project",
     _b(project_key=42), 400, "bad_request"),
    # ---- the send of a message ----
    ("send with a broken body", "POST", "/api/chat/send", b"not json", 400, "bad_json"),
    ("send with a body that is not an object", "POST", "/api/chat/send", b"[1, 2]", 400,
     "body must be a JSON object"),
    ("send with an empty body", "POST", "/api/chat/send", _b(), 400, "bad_request"),
    ("send without a message", "POST", "/api/chat/send", _b(agent="brain"), 400, "bad_request"),
    ("send with a message of spaces", "POST", "/api/chat/send",
     _b(agent="brain", message="   "), 400, "bad_request"),
    ("send with a message that is too long", "POST", "/api/chat/send",
     _b(agent="brain", message="x" * 8001), 400, "bad_request"),
    ("send with an agent that is not there", "POST", "/api/chat/send",
     _b(agent=NORTHWIND, message="hello"), 404, "not_found"),
    ("send with a thread that is not a number", "POST", "/api/chat/send",
     _b(agent="brain", message="hello", thread_id=NORTHWIND), 400, "bad_request"),
    ("send with a thread whose id is too big", "POST", "/api/chat/send",
     _b(agent="brain", message="hello", thread_id=int(HUGE)), 404, "not_found"),
    # ---- the handoff to a code session (task #304) ----
    ("the handoff with a broken body", "POST", "/api/chat/delegate", b"not json", 400, "bad_json"),
    ("the handoff with a body that is not an object", "POST", "/api/chat/delegate", b"[1, 2]", 400,
     "body must be a JSON object"),
    ("the handoff with an empty body", "POST", "/api/chat/delegate", _b(), 400, "bad_request"),
    ("the handoff without a prompt", "POST", "/api/chat/delegate", _b(prompt=None), 400, "bad_request"),
    ("the handoff with a prompt of spaces", "POST", "/api/chat/delegate", _b(prompt="   "), 400,
     "bad_request"),
    ("the handoff with a prompt that is not text", "POST", "/api/chat/delegate", _b(prompt=42), 400,
     "bad_request"),
    ("the handoff with a prompt that is too long", "POST", "/api/chat/delegate",
     _b(prompt="x" * 9000), 400, "bad_request"),
    ("the handoff with a repository that is not text", "POST", "/api/chat/delegate",
     _b(prompt="fix it", repo_path=42), 400, "bad_request"),
    ("the handoff with a conversation that is not a number", "POST", "/api/chat/delegate",
     _b(prompt="fix it", thread_id=NORTHWIND), 400, "bad_request"),
    ("the handoff with a conversation whose id is too big", "POST", "/api/chat/delegate",
     _b(prompt="fix it", thread_id=int(HUGE)), 404, "not_found"),
    ("the handoff without a repository marked", "POST", "/api/chat/delegate",
     _b(prompt="fix it"), 409, "no_repo"),
)


@pytest.mark.parametrize("label,method,path,raw,status,error", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_endpoint_of_the_chat_api_answers_with_a_server_error(server, label, method, path,
                                                                 raw, status, error):
    """Every answer of the chat API is a status of its own and never the
    traceback of the server: a 500 in the chat page is a broken page of the
    dashboard, and the dashboard asks these answers on every visit."""
    if sys.platform == "win32" and path == "/api/chat/delegate":
        pytest.skip("the handoff opens a code session; code sessions are turned off on Windows")
    st, body, ctype = _req(server, path, method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st < 500, f"{method} {path} ({label}) answered {st}: {text[:200]}"
    assert st == status, f"{method} {path} ({label}) answered {st}: {text[:200]}"
    assert not any(m in text for m in _ERROR_MARKERS), \
        f"{method} {path} ({label}) leaked a traceback: {text[:200]}"
    assert ctype and "json" in ctype, f"{method} {path} ({label}) answered {ctype}"
    data = json.loads(text)  # a raise here is the failure
    if error is None:
        assert data.get("ok") is True, f"{method} {path} ({label}) answered {text[:200]}"
    else:
        assert data.get("ok") is False, f"{method} {path} ({label}) answered {text[:200]}"
        assert data.get("error") == error, f"{method} {path} ({label}) answered {text[:200]}"


def test_every_chat_route_of_the_registry_is_asked_here():
    """A route of the chat that no case of this file asks is a route nobody
    watches: the sweep grows with the group."""
    from ops_dashboard import routes_chat  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = {path for _method, path in router.registered() if path.startswith("/api/chat")}
    assert registered == set(CHAT_ROUTES)
    for template in CHAT_ROUTES:
        path = template.replace("<thread_id>", str(MISSING))
        assert any(case[2].split("?")[0] == path for case in SWEEP), \
            f"no case of the sweep asks {template}"


def test_the_empty_machine_has_no_conversation(server):
    """The sidebar of a machine that never had a chat is empty, and the answer
    is the one the page expects."""
    st, body, ctype = _req(server, "/api/chat/threads")
    assert st == 200
    assert "json" in ctype
    data = json.loads(body)
    assert data["ok"] is True
    assert data["threads"] == []
    assert data["groups"] == []


def test_the_wrong_method_of_a_chat_path_is_a_clean_404(server):
    """The chat writes with POST and reads with GET: another method is a clean
    404, never a crash of the server."""
    cases = (
        ("DELETE", f"/api/chat/threads/{MISSING}"),
        ("DELETE", f"/api/chat/threads/{MISSING}/delete"),
        ("GET", f"/api/chat/threads/{MISSING}/delete"),
        ("GET", f"/api/chat/threads/{MISSING}/pin"),
        ("POST", f"/api/chat/threads/{MISSING}"),
    )
    for method, path in cases:
        st, body, _ = _req(server, path, method)
        text = body.decode("utf-8", "replace")
        assert st == 404, f"{method} {path} answered {st}: {text[:200]}"
        assert not any(m in text for m in _ERROR_MARKERS), \
            f"{method} {path} leaked a traceback: {text[:200]}"


def test_the_export_of_a_conversation_reads_the_thread_it_writes_down(server):
    """The export of the page (the Markdown of a conversation) is built in the
    browser from the answer of the thread: that answer carries the turns, and
    a conversation that is not there is a clean 404."""
    from ops_dashboard import team_chat

    tid = team_chat._new_thread("builtin:ceo", "direct", "alex asks about the roadmap")
    team_chat._save(tid, "user", "alex asks about the roadmap")

    st, body, ctype = _req(server, f"/api/chat/threads/{tid}")
    assert st == 200, body
    assert "json" in ctype
    data = json.loads(body)
    assert data["ok"] is True
    thread = data["thread"]
    assert thread["id"] == tid
    assert thread["agent"] == "builtin:ceo"
    assert [m["role"] for m in thread["messages"]] == ["user"]
    assert "roadmap" in thread["messages"][0]["content"]

    st, body, _ = _req(server, f"/api/chat/threads/{MISSING}")
    assert st == 404
    assert json.loads(body)["error"] == "not_found"


def test_the_pin_the_unpin_and_the_delete_of_a_conversation_answer_cleanly(server):
    """The two clicks of the sidebar on a conversation that is there: the tack
    puts it on top and lets it go again, the bin removes it."""
    from ops_dashboard import team_chat

    tid = team_chat._new_thread("builtin:ceo", "direct", "northwind and the release")
    path = f"/api/chat/threads/{tid}/pin"

    st, body, _ = _req(server, path, "POST", raw=_b(pinned=True))
    assert st == 200, body
    assert json.loads(body)["pinned"] is True
    st, body, _ = _req(server, path, "POST", raw=_b(pinned=False))
    assert st == 200, body
    assert json.loads(body)["pinned"] is False
    # The tack without a state wanted: the other one.
    st, body, _ = _req(server, path, "POST", raw=_b())
    assert st == 200, body
    assert json.loads(body)["pinned"] is True

    st, body, _ = _req(server, f"/api/chat/threads/{tid}/delete", "POST")
    assert st == 200, body
    # A conversation that is gone says so, and does not crash.
    st, body, _ = _req(server, f"/api/chat/threads/{tid}/delete", "POST")
    assert st == 404, body
    assert json.loads(body)["error"] == "not_found"


def test_the_send_of_a_message_answers_with_a_stream_and_not_with_a_crash(server):
    """The one answer that is not an error: the stream of the send. It is
    written by the mock provider, so nothing leaves this machine."""
    from ops_dashboard import team_chat

    st, body, ctype = _req(server, "/api/chat/send",
                            "POST", raw=_b(agent="brain", message="hello", provider="mock"))
    text = body.decode("utf-8", "replace")
    assert st == 200, text[:200]
    assert ctype and "event-stream" in ctype
    assert not any(m in text for m in _ERROR_MARKERS), text[:200]
    frames = [json.loads(line[len("data: "):]) for line in text.splitlines()
              if line.startswith("data: ")]
    assert frames, text[:200]
    assert frames[-1].get("type") == "done", frames[-1]
    # The conversation of the send is a row of the database, not a memory.
    assert team_chat.list_threads()

"""The zero-500 guard of the brain, the memory, the inbox and the vault
(task #274).

No body a client can send turns into a 500 of the server: a body that is
not JSON, a body that is JSON but not an object, a number where a text
belongs, a text where a number belongs, an id that is not a number, a
query parameter that is not a number. Every one of them is an answer of
its own (a 400, a 404) with a reason the client can read, and never a
traceback of the server.

The server of these tests stays on this machine: its own database, its
own secrets, its own config and its own vault. No provider of the person
who runs them is ever called, and no key of theirs is ever read.
"""
from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")

# The reads of the four groups.
GETS = (
    "/api/brain/provider-events",
    "/api/brain/analytics",
    "/api/brain/cache-stats",
    "/api/brain/conversations",
    "/api/brain/conversation",
    "/api/brain/conversation/export",
    "/api/brain/briefing",
    "/api/brain/providers",
    "/api/brain/templates",
    "/api/brain/memory",
    "/api/brain/memories",
    "/api/brain/grafo",
    "/api/brain/search",
    "/api/brain/ask",
    "/api/brain/ask-tools",
    "/api/brain/keys/status",
    "/api/obsidian/status",
    "/api/capture",
    "/api/memory/recall",
)

# The writes of the four groups.
POSTS = (
    "/api/brain/ask",
    "/api/brain/ask-tools",
    "/api/brain/memory",
    "/api/brain/memories",
    "/api/brain/providers/key",
    "/api/brain/keys/migrate",
    "/api/brain/keys/revert",
    "/api/brain/keys/dismiss",
    "/api/brain/citation-open",
    "/api/brain/ask-page",
    "/api/obsidian/export",
    "/api/obsidian/import",
    "/api/capture",
    "/api/capture/1/process",
    "/api/memory/propose",
)

# The bodies a client can send that are not the body of a route.
MALFORMED = (
    b"{not json",
    b"",
    b"null",
    b"[1,2]",
    json.dumps("a string").encode(),
    b"123",
    b'{"a": tru}',
    b'{"a": NaN}',
    b'{"a": Infinity}',
    b'{"a": -Infinity}',
    b'{"a": 1e400}',
    b"\xff\xfe not utf-8",
)

# The query parameters a client can send that are not a number (or that
# are a number that does not mean anything).
BAD_QUERIES = (
    "?limit=abc",
    "?limit=-5",
    "?limit=0",
    "?days=abc",
    "?days=-5",
    "?days=0",
    "?id=abc",
    "?id=-1",
    "?top_k=abc",
    "?top_k=-1",
    "?member_id=abc",
)


def _req(base, path, method="POST", raw=b"{}"):
    """The answer of a request: (status, the body, the content type).

    A 4xx and a 5xx are statuses and not exceptions: the tests are
    about them.
    """
    url = base + urllib.parse.quote(path.partition("?")[0], safe="/")
    query = path.partition("?")[2]
    if query:
        url += "?" + query
    req = urllib.request.Request(url, data=raw, method=method)
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _json(raw):
    """The body of an answer, as an object (empty when it is not one)."""
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _list(raw):
    """The body of an answer, as a list (empty when it is not one)."""
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def _is_json_error(raw, ctype) -> bool:
    """The answer is a JSON with a code the client can read."""
    if not ctype or "json" not in ctype:
        return False
    data = _json(raw)
    return bool(data.get("error") or data.get("code"))


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine: its
    own database, its own secrets, its own config and its own vault.

    The keychain of the machine that runs the test is never touched, and
    no vault of the person who runs it is ever written.
    """
    from ops_dashboard import db as _db
    from ops_dashboard import embeddings
    from ops_dashboard.server import DashboardHandler

    dbp = tmp_path / "zero500.db"
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPS_CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("OPS_MEMORY_VAULT_DIR", str(vault))
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")
    monkeypatch.setattr(_db, "DB_PATH", dbp)
    _db.init_db()

    # No model of embeddings is loaded here: the recall falls back to its
    # keyword search, and the test never waits for a download.
    def _no_embeddings(*args, **kwargs):
        raise embeddings.EmbeddingsUnavailable("no model in the tests")

    monkeypatch.setattr(embeddings, "embed", _no_embeddings)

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
        yield {"base": "http://127.0.0.1:" + str(port), "tmp": tmp_path}
    finally:
        httpd.shutdown()
        httpd.server_close()


# ── the bodies that are not bodies ────────────────────────────────────────

def test_no_malformed_body_is_a_500(server):
    """Every write of the four groups, with every body a client can send:
    the answer is a status of its own (a 4xx, or the 200 of a route that
    needs no body) and never a 500 of the server."""
    base = server["base"]
    for path in POSTS:
        for raw in MALFORMED:
            status, body, ctype = _req(base, path, "POST", raw)
            assert status < 500, (path, raw, status, body[:200])
            text = body.decode("utf-8", "replace")
            assert not any(m in text for m in _ERROR_MARKERS), (path, raw, text[:200])
            if status >= 400:
                assert _is_json_error(body, ctype), (path, raw, status, body[:200])


def test_no_bad_query_is_a_500(server):
    """Every read of the four groups, with the query parameters that are
    not numbers (or that are numbers that do not mean anything): the
    answer is a status of its own and never a 500 of the server."""
    base = server["base"]
    for path in GETS:
        for query in BAD_QUERIES:
            status, body, ctype = _req(base, path + query, "GET", None)
            assert status < 500, (path, query, status, body[:200])
            text = body.decode("utf-8", "replace")
            assert not any(m in text for m in _ERROR_MARKERS), (path, query, text[:200])
            if status >= 400:
                assert _is_json_error(body, ctype), (path, query, status, body[:200])


def test_the_stream_is_not_a_500(server):
    """The stream of the brain answers with its own format (events, and a
    plain "missing question"), and never with a traceback."""
    base = server["base"]
    for query in ("", "?question=", "?question=hello"):
        status, body, ctype = _req(base, "/api/brain/stream" + query, "GET", None)
        assert status < 500, (query, status, body[:200])
        text = body.decode("utf-8", "replace")
        assert not any(m in text for m in _ERROR_MARKERS), (query, text[:200])


# ── the types that are not the types ──────────────────────────────────────

def test_the_wrong_types_are_a_400(server):
    """A text where a number belongs, a number where a text belongs, an
    object where anything belongs: a 400 of the route, never a 500."""
    cases = (
        ("/api/capture", {"content": ["a"]}),
        ("/api/capture", {"content": 123}),
        ("/api/capture", {"content": {"a": 1}}),
        ("/api/capture", {"content": True}),
        ("/api/capture", {"content": "x", "kind": ["note"]}),
        ("/api/capture", {"content": "x", "kind": 5}),
        ("/api/capture", {"content": "x", "kind": True}),
        ("/api/capture", {"content": "x", "url": ["u"]}),
        ("/api/capture", {"content": "x", "source": {"a": 1}}),
        ("/api/memory/propose", {"text": 123}),
        ("/api/memory/propose", {"text": ["a"]}),
        ("/api/memory/propose", {"text": {"a": 1}}),
        ("/api/memory/propose", {"text": "x", "save": "yes"}),
        ("/api/memory/propose", {"text": "x", "save": 1}),
        ("/api/brain/memory", {"key": 1, "value": "v"}),
        ("/api/brain/memory", {"key": "k", "value": ["v"]}),
        ("/api/brain/ask", {"question": 123}),
        ("/api/brain/ask", {"question": ["x"]}),
        ("/api/brain/ask", {"question": "x", "conversation_id": "abc"}),
        ("/api/brain/ask", {"question": "x", "conversation_id": 1.5}),
        ("/api/capture/1/process", {"route": ["idea"]}),
        ("/api/brain/keys/migrate", {"consent": "true"}),
        ("/api/brain/keys/migrate", {"consent": True, "providers": "x"}),
        ("/api/brain/keys/revert", {"consent": True, "providers": [1]}),
        ("/api/brain/citation-open", {"path": 5}),
        ("/api/brain/ask-page", {"question": 5}),
        ("/api/brain/ask-page", {"question": "x", "page": "a page"}),
    )
    base = server["base"]
    for path, body in cases:
        status, raw, _ = _req(base, path, "POST", json.dumps(body).encode())
        assert status == 400, (path, body, status, raw[:200])
        assert _json(raw).get("error"), (path, body, raw[:200])


def test_the_missing_fields_are_a_400(server):
    """A write that needs a field and does not get it says what it needs:
    a 400 of the route, never a 500."""
    cases = (
        "/api/capture",
        "/api/memory/propose",
        "/api/brain/memory",
        "/api/brain/ask",
        "/api/brain/ask-tools",
        "/api/brain/providers/key",
        "/api/brain/keys/migrate",
        "/api/brain/keys/revert",
        "/api/brain/citation-open",
        "/api/brain/ask-page",
    )
    base = server["base"]
    for path in cases:
        status, raw, _ = _req(base, path, "POST", b"{}")
        assert status == 400, (path, status, raw[:200])
        assert _json(raw).get("error"), (path, raw[:200])


def test_the_ids_that_are_not_numbers_are_a_400(server):
    """An id that is not a number is a bad id, not a missing row: a 400
    of the route, never a 500."""
    base = server["base"]
    for path in ("/api/capture/abc/process", "/api/capture/1.5/process",
                 "/api/capture/1e5/process"):
        status, raw, _ = _req(base, path, "POST", b"{}")
        assert status == 400, (path, status, raw[:200])
        assert _json(raw).get("error"), (path, raw[:200])
    for query in ("?id=abc", "?id=1.5", "?id=1e5"):
        status, raw, _ = _req(base, "/api/brain/conversation" + query, "GET", None)
        assert status == 400, (query, status, raw[:200])
        assert _json(raw).get("error"), (query, raw[:200])


def test_the_ids_that_are_not_there_are_a_404(server):
    """An id of a row that is not there is a 404 with its reason."""
    base = server["base"]
    status, raw, _ = _req(base, "/api/capture/999999/process", "POST", b"{}")
    assert status == 404, raw[:200]
    assert _json(raw).get("error") == "not found", raw[:200]
    for path in ("/api/brain/conversation?id=999999",
                 "/api/brain/conversation/export?id=999999"):
        status, raw, _ = _req(base, path, "GET", None)
        assert status == 404, (path, status, raw[:200])
        assert _json(raw).get("error"), (path, raw[:200])


# ── the hardening does not close the door ─────────────────────────────────

def test_the_good_paths_still_answer(server):
    """Everything that worked before still works: a capture is taken,
    listed and processed; a memory is proposed, saved and recalled; the
    analytics and the vault answer as they did."""
    base = server["base"]

    # the inbox
    status, raw, _ = _req(base, "/api/capture", "POST",
                           json.dumps({"content": "buy milk", "kind": "task"}).encode())
    assert status == 200, raw[:200]
    cid = _json(raw)["id"]
    assert cid > 0
    status, raw, _ = _req(base, "/api/capture", "GET", None)
    assert status == 200 and any(c["id"] == cid for c in _json(raw)["captures"])
    status, raw, _ = _req(base, "/api/capture/" + str(cid) + "/process",
                           "POST", b"{}")
    assert status == 200 and _json(raw)["ok"] is True, raw[:200]
    status, raw, _ = _req(base, "/api/capture", "GET", None)
    assert not any(c["id"] == cid for c in _json(raw)["captures"])

    # the memory
    status, raw, _ = _req(base, "/api/memory/propose", "POST",
                           json.dumps({"text": "I use Python every day"}).encode())
    assert status == 200 and _json(raw)["proposals"], raw[:200]
    status, raw, _ = _req(base, "/api/memory/propose", "POST",
                           json.dumps({"text": "I use Python every day", "save": True}).encode())
    assert status == 200 and _json(raw)["saved"] >= 1, raw[:200]
    status, raw, _ = _req(base, "/api/memory/recall?q=python", "GET", None)
    assert status == 200 and "results" in _json(raw), raw[:200]

    # the analytics of the brain
    status, raw, _ = _req(base, "/api/brain/analytics", "GET", None)
    assert status == 200 and "llm" in _json(raw), raw[:200]
    status, raw, _ = _req(base, "/api/brain/analytics?days=7", "GET", None)
    assert status == 200 and _json(raw)["days"] == 7, raw[:200]
    status, raw, _ = _req(base, "/api/brain/provider-events?limit=5", "GET", None)
    assert status == 200 and "events" in _json(raw), raw[:200]

    # the preferences of the brain
    status, raw, _ = _req(base, "/api/brain/memory", "POST",
                           json.dumps({"key": "language", "value": "es"}).encode())
    assert status == 200, raw[:200]
    status, raw, _ = _req(base, "/api/brain/memory", "GET", None)
    assert status == 200 and any(m["key"] == "language" for m in _list(raw))

    # the vault
    status, raw, _ = _req(base, "/api/obsidian/export", "POST", b"{}")
    assert status == 200 and _json(raw)["ok"] is True, raw[:200]
    status, raw, _ = _req(base, "/api/obsidian/import", "POST", b"{}")
    assert status == 200 and _json(raw)["ok"] is True, raw[:200]
    status, raw, _ = _req(base, "/api/obsidian/status", "GET", None)
    assert status == 200 and "memory_count" in _json(raw), raw[:200]

    # the conversations of the brain
    status, raw, _ = _req(base, "/api/brain/conversations", "GET", None)
    assert status == 200, raw[:200]
    status, raw, _ = _req(base, "/api/brain/search?q=northwind", "GET", None)
    assert status == 200 and "rows" in _json(raw), raw[:200]

"""Hostile HTTP requests: the server answers, and it never crashes.

The dashboard listens on the loopback, but a browser, a script or a stray
program can still send it a broken request: a body that is not UTF-8, a
``Content-Length`` that is not a number of bytes, a body bigger than the
limit, a parameter of the query that is not a number, a path that does not
exist, a method the server does not know.

None of those may crash the server: a 500 is a failure of the program, and
a request that hangs is worse (it keeps a thread of the server busy
forever, and the caller decides how long).

These tests speak HTTP by hand, byte by byte, because the broken requests
are broken in the headers: a client library would not write them.

    pytest tests/test_http_edge_cases.py -v
"""
from __future__ import annotations

import json
import socket
import threading
from http.server import ThreadingHTTPServer

import pytest
from platform_refusal import REFUSAL_ERROR, REFUSAL_STATUS, refuses

# A path that no route of the dashboard knows.
UNKNOWN_PATH = "/api/does-not-exist-xyz"

# The largest body the server reads (ops_dashboard/server_http.py).
MAX_BODY_BYTES = 1024 * 1024


@pytest.fixture(scope="module")
def port(tmp_path_factory):
    """The real handler on an ephemeral port, with a throwaway database.

    The pattern of the other server tests: a temporary database, its
    schema, and the handler of the product on a port the operating system
    gives away. The environment is restored when the module is done.
    """
    data_dir = tmp_path_factory.mktemp("http-edge-cases")
    db_path = data_dir / "edge-cases.db"
    patch = pytest.MonkeyPatch()
    patch.setenv("CONDUCTLOOP_DB_PATH", str(db_path))
    patch.setenv("OPS_DATA_DIR", str(data_dir))

    from ops_dashboard import db
    from ops_dashboard.server import DashboardHandler

    patch.setattr(db, "DB_PATH", db_path)
    db.init_db()

    class _Quiet(DashboardHandler):
        def log_message(self, *_a):  # silence the log of the server
            pass

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    free_port = sock.getsockname()[1]
    sock.close()
    server = ThreadingHTTPServer(("127.0.0.1", free_port), _Quiet)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield free_port
    finally:
        server.shutdown()
        server.server_close()
        patch.undo()


# ── the requests, written by hand ──────────────────────────────────────────

def _send(port: int, payload: bytes, timeout: float = 10.0) -> tuple[int, str]:
    """Send a request written by hand and read the answer of the server.

    The bytes travel in another thread: a server that refuses a request
    before reading its body closes the connection, and the answer must
    still reach the client — that is the whole point of the test.

    Returns the status of the answer (0 when the server did not answer at
    all) and the body of the answer, as text.
    """
    chunks: list[bytes] = []
    conn = socket.create_connection(("127.0.0.1", port), timeout=timeout)

    def _push() -> None:
        try:
            conn.sendall(payload)
        except OSError:
            pass  # the server refused the request and closed the socket

    threading.Thread(target=_push, daemon=True).start()
    try:
        conn.settimeout(timeout)
        while True:
            try:
                chunk = conn.recv(65536)
            except TimeoutError:
                chunks.append(b"<<TIMEOUT>>")
                break
            except OSError:
                break  # the socket is gone: the answer (if any) is in
            if not chunk:
                break
            chunks.append(chunk)
    finally:
        conn.close()
    raw = b"".join(chunks)
    status = 0
    if raw.startswith(b"HTTP/"):
        try:
            status = int(raw.split(b" ", 2)[1])
        except (IndexError, ValueError):
            status = 0
    text = raw.split(b"\r\n\r\n", 1)[1] if b"\r\n\r\n" in raw else b""
    return status, text.decode("utf-8", "replace")


def _request(port: int, method: str, path: str, body: bytes = b"",
             content_length: str | None = None) -> tuple[int, str]:
    """A request with exactly the headers the test asks for.

    The ``Content-Length`` may be written by hand (``content_length``):
    that is the whole point of these tests.
    """
    head = (f"{method} {path} HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            "Content-Type: application/json\r\n")
    if content_length is not None:
        head += f"Content-Length: {content_length}\r\n"
    elif body:
        head += f"Content-Length: {len(body)}\r\n"
    head += "\r\n"
    return _send(port, head.encode() + body)


def _assert_no_crash(status: int, body: str) -> None:
    """The server answered, and the answer is not a crash of the server."""
    assert status, f"the server did not answer: {body[:200]}"
    assert "Traceback (most recent call last)" not in body
    assert "internal server error" not in body.lower()


def _assert_clean(status: int, body: str) -> None:
    """A refusal of the server: a 4xx that says what is wrong."""
    _assert_no_crash(status, body)
    assert 400 <= status < 500, f"the server answered {status}: {body[:200]}"


# ── the body of a request ──────────────────────────────────────────────────

@pytest.mark.parametrize("path", ["/api/leads", "/api/sessions"])
def test_a_body_that_is_not_utf8_is_refused(port, path):
    """Bytes that are not UTF-8 are not JSON: a 400, never a 500.

    Where the platform cannot run the code of the sessions (Windows has no
    OS sandbox yet), the route that creates a code session refuses with a
    clean 409 before it looks at the body: that refusal is the right
    answer there, and it is a 4xx all the same.
    """
    status, body = _request(port, "POST", path, b'{"name": "\xff\xfe"}')
    _assert_clean(status, body)
    if refuses("POST", path):
        assert status == REFUSAL_STATUS, body[:200]
        assert json.loads(body)["error"] == REFUSAL_ERROR
    else:
        assert status == 400, body[:200]
        assert json.loads(body)["error"]


@pytest.mark.parametrize("length", ["abc", "-1", "1.5", "", "12 bytes"])
def test_a_content_length_that_is_not_a_number_is_refused(port, length):
    """A broken length is a broken request: a 400, never a 500."""
    status, body = _request(port, "POST", "/api/leads", b'{"name": "x"}',
                             content_length=length)
    _assert_clean(status, body)
    assert status == 400, body[:200]
    assert json.loads(body)["error"]


def test_a_body_bigger_than_the_limit_is_refused(port):
    """A body that does not fit is refused before it is read: a 413."""
    status, body = _request(port, "POST", "/api/leads",
                             content_length=str(MAX_BODY_BYTES + 1))
    _assert_clean(status, body)
    assert status == 413, body[:200]


def test_a_body_that_is_really_too_big_is_refused(port):
    """The same, with the bytes of the body: the answer still comes."""
    body = b'{"name": "' + b"x" * (MAX_BODY_BYTES + 1024) + b'"}'
    status, text = _request(port, "POST", "/api/leads", body)
    _assert_clean(status, text)
    assert status in (400, 413), text[:200]


def test_a_request_that_promises_a_body_it_never_sends_is_refused(port):
    """A promise of a hundred megabytes must not keep the server waiting.

    The server used to read the number of bytes the caller promised, so a
    caller that promised a lot and sent nothing kept a thread of the
    server busy until the socket gave up.
    """
    status, body = _request(port, "POST", "/api/tasks",
                             content_length="100000000")
    _assert_clean(status, body)
    assert status == 413, body[:200]


# ── the paths, the parameters and the methods ──────────────────────────────

@pytest.mark.parametrize("method", ["GET", "POST", "PATCH", "DELETE"])
def test_an_unknown_path_is_a_clean_404(port, method):
    """A path that does not exist is a 404, never a 500."""
    body = b"" if method == "GET" else b"{}"
    status, text = _request(port, method, UNKNOWN_PATH, body)
    _assert_clean(status, text)
    assert status == 404, text[:200]


@pytest.mark.parametrize("path", ["/api/graph?limit=abc", "/api/find?q=x&n=abc",
                                  "/api/find/recent?n=abc"])
def test_a_parameter_of_the_query_that_is_not_a_number_is_not_a_500(port, path):
    """A number that is not a number is not a failure of the server."""
    status, body = _request(port, "GET", path)
    _assert_no_crash(status, body)
    assert status < 500, body[:200]


def test_an_unknown_method_is_refused(port):
    """A method the server does not know is refused, and it does not crash.

    The answer is the one of the HTTP layer (the method is not
    implemented): what matters is that the server answers instead of
    falling over.
    """
    payload = f"FROB /api/health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode()
    status, body = _send(port, payload)
    _assert_no_crash(status, body)
    assert status in (400, 405, 501), body[:200]

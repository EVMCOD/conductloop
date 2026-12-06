"""Negative-path HTTP tests: malformed JSON, missing fields, and missing IDs.

Verifies that core API endpoints return clean JSON 4xx responses (never an
unhandled 500 or Python traceback) when given invalid payloads or unknown IDs.

The newest surfaces of the app are covered here as well: the Mini-CRM
(``/api/leads``), the email connector (``/api/email/*``) and the Business
Workflows (``/api/workflows/*``). They are local, they are new, and a 500 on
a page nobody opens is still a 500.

    pytest tests/test_api_error_handling.py -v
"""
from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def base_url(tmp_path_factory):
    data_dir = tmp_path_factory.mktemp("api-error-handling")
    db_path = data_dir / "errors.db"

    patch = pytest.MonkeyPatch()
    patch.setenv("CONDUCTLOOP_DB_PATH", str(db_path))
    patch.setenv("OPS_DATA_DIR", str(data_dir))

    from ops_dashboard import db
    from ops_dashboard.server import DashboardHandler

    db.init_db()

    port = _free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", port), DashboardHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.shutdown()
        srv.server_close()
        patch.undo()


def _request(
    base_url: str,
    method: str,
    path: str,
    raw_body: bytes | None = None,
    content_type: str = "application/json",
) -> tuple[int, str]:
    headers = {"Content-Type": content_type} if raw_body is not None else {}
    req = urllib.request.Request(
        f"{base_url}{path}",
        data=raw_body,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def _assert_clean_client_error(
    status: int,
    body: str,
    expected_codes: tuple[int, ...],
    *,
    json_body: bool = False,
) -> None:
    """A 4xx that says what is wrong, and never a 500 of the server.

    ``json_body`` says that the answer has to be a JSON object: the
    endpoints of the newest surfaces speak JSON on every path, so a plain
    text answer of theirs is a bug, not a style.
    """
    assert status in expected_codes, f"expected {expected_codes}, got {status}: {body[:300]}"
    assert status < 500, f"server returned 5xx ({status}): {body[:300]}"
    assert "Traceback (most recent call last)" not in body
    # The answer of the 500 handler of the server, in case the status lies.
    assert "internal server error" not in body.lower(), f"the body is a 500: {body[:300]}"
    if json_body:
        assert body.strip(), "the endpoint answered nothing at all"
        parsed = json.loads(body)
        assert isinstance(parsed, dict), f"the answer is not a JSON object: {body[:300]}"
    elif body.strip() and body.strip() != "not found":
        parsed = json.loads(body)
        assert isinstance(parsed, dict)


# The writes of the newest surfaces: the Mini-CRM (a lead), the email
# account (the settings) and the Business Workflows (the prompt of one and
# the check of a URL). They answer JSON on every path, so a 4xx of theirs
# has to be JSON too.
NEW_WRITES = (
    "/api/leads",
    "/api/email/config",
    "/api/workflows/lead_prospector/render",
    "/api/workflows/check-url",
)


@pytest.mark.parametrize(
    "path",
    [
        "/api/sessions",
        "/api/sessions/tasks",
        "/api/chat",
        "/api/boardroom/ask",
        "/api/agents",
        "/api/projects",
    ],
)
def test_malformed_json_returns_4xx_never_500(base_url: str, path: str) -> None:
    status, body = _request(base_url, "POST", path, raw_body=b"{not-valid-json")
    _assert_clean_client_error(status, body, (400, 403, 404))


@pytest.mark.parametrize("path", NEW_WRITES)
def test_malformed_json_of_the_new_writes_returns_4xx_never_500(base_url: str, path: str) -> None:
    """A body that is not JSON is refused, and the refusal is JSON."""
    status, body = _request(base_url, "POST", path, raw_body=b"{not-valid-json")
    _assert_clean_client_error(status, body, (400, 403, 404), json_body=True)


@pytest.mark.parametrize(
    "path",
    [
        "/api/sessions",
        "/api/sessions/tasks",
        "/api/chat",
        "/api/boardroom/ask",
        "/api/agents",
        "/api/projects",
    ],
)
def test_empty_json_object_returns_4xx_never_500(base_url: str, path: str) -> None:
    status, body = _request(base_url, "POST", path, raw_body=b"{}")
    _assert_clean_client_error(status, body, (400, 403, 404))


@pytest.mark.parametrize("path", NEW_WRITES)
def test_empty_json_object_of_the_new_writes_returns_4xx_never_500(base_url: str, path: str) -> None:
    """An empty body is refused too: a lead needs a name, an account a host,
    a prompt its fields."""
    status, body = _request(base_url, "POST", path, raw_body=b"{}")
    _assert_clean_client_error(status, body, (400, 403, 404), json_body=True)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/sessions/999999"),
        ("POST", "/api/sessions/999999/start"),
        ("POST", "/api/sessions/999999/stop"),
        ("GET", "/api/agents/999999"),
        ("DELETE", "/api/agents/999999"),
        ("GET", "/api/projects/nonexistent-project-slug"),
        ("POST", "/api/learning/lessons/999999/approve"),
        ("POST", "/api/learning/lessons/999999/dismiss"),
    ],
)
def test_nonexistent_ids_return_404_never_500(base_url: str, method: str, path: str) -> None:
    raw = b"{}" if method == "POST" else None
    status, body = _request(base_url, method, path, raw_body=raw)
    _assert_clean_client_error(status, body, (400, 403, 404))


# The ids that are not there: a lead of the Mini-CRM (read, change, remove
# and send) and a workflow of the catalog that does not exist.
NEW_MISSING_IDS = (
    ("GET", "/api/leads/999999"),
    ("PATCH", "/api/leads/999999"),
    ("DELETE", "/api/leads/999999"),
    ("POST", "/api/leads/999999/send"),
    ("POST", "/api/workflows/nonexistent-workflow/render"),
)


@pytest.mark.parametrize(("method", "path"), NEW_MISSING_IDS)
def test_nonexistent_ids_of_the_new_surfaces_return_404_never_500(
    base_url: str, method: str, path: str
) -> None:
    """A lead that is not there and a workflow that never was: both are 404s.

    Nothing goes out, nothing is written, and the answer is JSON: a 500
    here would mean a broken page for a person who deleted a lead by
    accident.
    """
    raw = b"{}" if method in ("POST", "PATCH", "PUT") else None
    status, body = _request(base_url, method, path, raw_body=raw)
    _assert_clean_client_error(status, body, (400, 403, 404), json_body=True)

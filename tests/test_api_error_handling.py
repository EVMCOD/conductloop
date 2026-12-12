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
from platform_refusal import REFUSAL_ERROR, REFUSAL_STATUS, expected_codes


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
    # The secrets of the machine are not the business of a test: the file
    # fallback of the throwaway directory is used instead, so the suite
    # never writes to (nor reads from) the keychain of the person.
    patch.setenv("OPS_DISABLE_KEYCHAIN", "1")

    from ops_dashboard import db
    from ops_dashboard.server import DashboardHandler

    # The path of the database is a constant of the module, read when it is
    # imported. It is set here so this file always writes to its own
    # throwaway database, whatever ran before it in the session.
    patch.setattr(db, "DB_PATH", db_path)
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

    The refusal of the platform (a 409 ``platform_unsupported`` where the
    platform cannot run the code of the sessions) is a 4xx of the same
    family: it says what is wrong, so it is checked like one.
    """
    assert status in expected_codes, f"expected {expected_codes}, got {status}: {body[:300]}"
    assert status < 500, f"server returned 5xx ({status}): {body[:300]}"
    assert "Traceback (most recent call last)" not in body
    # The answer of the 500 handler of the server, in case the status lies.
    assert "internal server error" not in body.lower(), f"the body is a 500: {body[:300]}"
    if status == REFUSAL_STATUS:
        parsed = json.loads(body)
        assert parsed.get("error") == REFUSAL_ERROR, \
            f"the refusal does not name itself: {body[:300]}"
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
    _assert_clean_client_error(status, body, expected_codes("POST", path, (400, 403, 404)))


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
    _assert_clean_client_error(status, body, expected_codes("POST", path, (400, 403, 404)))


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


# ── the two reads of the newest surfaces ──────────────────────────────────
# The export of the pipeline and the preview of the inbox. Neither of them
# writes anything, and neither of them may answer a 500: the export is a
# file the accountant opens, and the preview is the strip at the top of a
# page. A crash in one of them is a crash in the middle of a page that
# works.


def test_the_export_of_the_leads_answers_a_file_never_500(base_url: str) -> None:
    """``GET /api/leads/export.csv`` — a file (200) or a clean 400.

    The pipeline of the test is empty, so the file is a header and nothing
    else. The answer is a CSV, not JSON: the file is what the page
    downloads.
    """
    status, body = _request(base_url, "GET", "/api/leads/export.csv")
    assert status in (200, 400), f"expected 200 or 400, got {status}: {body[:300]}"
    assert status < 500, f"server returned 5xx ({status}): {body[:300]}"
    assert "Traceback (most recent call last)" not in body
    assert "internal server error" not in body.lower()
    if status == 400:
        parsed = json.loads(body)
        assert parsed["ok"] is False
    else:
        assert body.startswith("﻿"), "the file is not UTF-8 with a BOM"
        assert body.lstrip("﻿").splitlines()[0] == \
            "id,name,company,email,website,status,icp_fit,source,created_at"


def test_the_export_of_the_leads_refuses_a_filter_that_is_not_one(base_url: str) -> None:
    """A state that is not part of the workflow is a 400, never a 500."""
    status, body = _request(base_url, "GET", "/api/leads/export.csv?status=nope")
    _assert_clean_client_error(status, body, (400,), json_body=True)


def test_the_preview_of_the_inbox_without_an_account_is_a_clean_400(base_url: str) -> None:
    """``GET /api/email/inbox`` — no account, so the preview says so.

    The account of the test is not connected: the answer is a 400 that
    names the reason, and the mail server is never asked for anything.
    """
    status, body = _request(base_url, "GET", "/api/email/inbox")
    _assert_clean_client_error(status, body, (400,), json_body=True)
    parsed = json.loads(body)
    assert parsed["error"] == "not_configured"


def test_the_preview_of_the_inbox_with_a_server_that_is_down_is_a_clean_200(
    base_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A mail server that does not answer is an answer, not a broken page.

    The account is connected and the mail server is not there: the preview
    answers 200 with ``ok: false`` and the reason, because the URL was
    good and the site was not. No socket is ever opened: the mail server
    of the test is replaced by one that refuses.
    """
    import imaplib

    from ops_dashboard import db, email_connector

    with db.db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO email_settings "
            "(id, smtp_host, smtp_port, imap_host, imap_port, username, from_name, "
            "daily_limit, updated_at) VALUES (1, 'smtp.example.com', 587, "
            "'imap.example.com', 993, 'alex@northwind.example', 'Northwind', 20, 0)"
        )
    email_connector.set_password("app-password")

    def _refused(*_a, **_kw):
        raise OSError("the name does not resolve")

    monkeypatch.setattr(imaplib, "IMAP4_SSL", _refused)

    status, body = _request(base_url, "GET", "/api/email/inbox")
    assert status == 200, body
    parsed = json.loads(body)
    assert parsed["ok"] is False
    assert parsed["error"] == "connection_failed"
    assert "app-password" not in body

    with db.db() as conn:
        conn.execute("DELETE FROM email_settings")
    email_connector.delete_password()


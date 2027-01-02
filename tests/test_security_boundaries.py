"""The security boundary of the surfaces added lately: /leads, /workflows and
/api/email/*.

The new surfaces answer to the same rules as the rest of the local server,
and this file is where those rules are written down:

* the pages of /leads and /workflows are served with the strict policy of the
  server (Content-Security-Policy) and every answer of the new surfaces
  carries the security headers (X-Content-Type-Options, X-Frame-Options,
  Referrer-Policy);
* no endpoint of the new surfaces opens itself to every origin: the CORS
  answer names an origin or names none, never a wildcard;
* the password of the email account never comes back: not in the settings of
  the account, not in the health check, not in the numbers of the day, and
  not in the local database;
* the checker of a URL refuses the addresses that point inside (the loopback,
  a private range, the metadata of the clouds) with a 400, before a single
  byte goes out;
* the exports of the CSV cannot run a formula: a name that is a formula is
  written as the text it is.

    pytest tests/test_security_boundaries.py -v
"""
from __future__ import annotations

import csv
import io
import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

# The password of the tests: a string that must never come back in an answer.
TEST_PASSWORD = "super-secret-app-pass-999"

# The account of the tests: nothing here is a real one.
SMTP_HOST = "smtp.northwind.example"
IMAP_HOST = "imap.northwind.example"
ACCOUNT_USER = "owner@northwind.example"

# The prospect of the tests: nobody real, nothing that leaves the machine.
LEAD_NAME = "Alex Marlow"
LEAD_COMPANY = "Northwind"

# The formula of the tests: the payload a spreadsheet would run if the cell
# were written as it is.
FORMULA_PAYLOAD = "=CMD|' /C calc'!A0"

# The characters that make a spreadsheet read a cell as a formula and not as
# text (the same list the exporter of the app uses).
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")

# The origins of the tests: one of the app, one of nobody.
APP_ORIGIN = "http://localhost:7777"
FOREIGN_ORIGIN = "https://stranger.example"

# The pages of the new surfaces.
PAGES = ("/leads", "/workflows")

# Every endpoint of the new surfaces, with the method that reaches it.
NEW_SURFACES = (
    ("GET", "/leads"),
    ("GET", "/leads.js"),
    ("GET", "/leads.css"),
    ("GET", "/workflows"),
    ("GET", "/workflows.js"),
    ("GET", "/workflows.css"),
    ("GET", "/api/leads"),
    ("GET", "/api/leads/export.csv"),
    ("GET", "/api/workflows"),
    ("GET", "/api/briefing/daily"),
    ("GET", "/api/nudges"),
    ("GET", "/api/email/config"),
    ("GET", "/api/email/inbox"),
)

# The addresses that point inside: the check of a URL must refuse them.
INSIDE_URLS = (
    "http://127.0.0.1:7777",
    "http://localhost/",
    "http://169.254.169.254/latest/meta-data/",
)

# The keys the public health check may answer with. Nothing else: it is read
# from anywhere, so it may not carry the state of the machine.
HEALTH_KEYS = {"ok", "service", "db", "version", "schema_version", "ts", "instance"}


# ── the server of the tests ───────────────────────────────────────────────

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """The real handler on an ephemeral port, with a throwaway database.

    The pattern of the other server tests: a temporary path for the
    database, the schema of that database, and the handler of the product
    on a port nobody else has. The environment is restored when the module
    is done, so the rest of the suite never sees this database.
    """
    data_dir = tmp_path_factory.mktemp("security-boundaries")
    db_path = data_dir / "boundaries.db"

    patch = pytest.MonkeyPatch()
    patch.setenv("CONDUCTLOOP_DB_PATH", str(db_path))
    patch.setenv("OPS_DATA_DIR", str(data_dir))

    from ops_dashboard import db
    from ops_dashboard.server import DashboardHandler

    patch.setattr(db, "DB_PATH", db_path)
    db.init_db()

    class _Quiet(DashboardHandler):
        def log_message(self, *_a):  # silence per-request stderr noise
            pass

    port = _free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _Quiet)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        patch.undo()


@pytest.fixture(autouse=True)
def _no_password_left_behind():
    """The password of the tests never stays in the secrets store.

    The secrets store is one place for the whole session: a password left
    there would still be there for the tests that come after.
    """
    from ops_dashboard import email_connector

    email_connector.delete_password()
    yield
    email_connector.delete_password()


@pytest.fixture()
def account(server):
    """The email account of the tests, with its password saved.

    The password goes to the secrets store, as it does for the owner: the
    answer of the endpoint says that there is one and nothing more.
    """
    status, body, _headers = _post(server, "/api/email/config", {
        "smtp_host": SMTP_HOST,
        "smtp_port": 587,
        "imap_host": IMAP_HOST,
        "imap_port": 993,
        "username": ACCOUNT_USER,
        "from_name": LEAD_COMPANY,
        "daily_limit": 20,
        "password": TEST_PASSWORD,
    })
    assert status == 200, body
    assert TEST_PASSWORD not in body, "the password of the account came back in the answer"
    return json.loads(body)


# ── the door of the tests ─────────────────────────────────────────────────

def _request(base: str, method: str, path: str, payload=None, headers=None) -> tuple[int, str, object]:
    """(status, the body as text, the headers of the answer).

    A 400 or a 403 is a status and not an exception: the tests are about
    them.
    """
    data = None
    hdrs = dict(headers or {})
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    request = urllib.request.Request(base + path, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read().decode("utf-8", "replace"), response.headers
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace"), exc.headers


def _get(base: str, path: str, headers=None) -> tuple[int, str, object]:
    return _request(base, "GET", path, None, headers)


def _post(base: str, path: str, payload=None, headers=None) -> tuple[int, str, object]:
    return _request(base, "POST", path, payload, headers)


def _header(headers, name: str) -> str:
    """One header of an answer, or an empty string."""
    return str(headers.get(name) or "")


def _rows(body: str) -> list[list[str]]:
    """The lines of a CSV answer, without the BOM Excel needs."""
    return list(csv.reader(io.StringIO(body.lstrip("\ufeff"))))


# ── the headers of the pages ──────────────────────────────────────────────

@pytest.mark.parametrize("path", PAGES)
def test_the_pages_of_the_new_surfaces_carry_the_strict_policy(server, path):
    """A page of the new surfaces: the strict policy of the server.

    The pages ship no inline code (the script and the styles are files of
    their own), so the policy that governs them is the strict one: no
    'unsafe-inline', no frame, no plugin, and nothing from outside the
    local server.
    """
    status, _body, headers = _get(server, path)
    assert status == 200
    assert _header(headers, "Content-Type").startswith("text/html")
    policies = headers.get_all("Content-Security-Policy") or []
    assert len(policies) == 1, "one policy, not two: the strict one and the legacy one"
    csp = policies[0]
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "style-src 'self'" in csp
    assert "object-src 'none'" in csp
    assert "base-uri 'none'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "'unsafe-inline'" not in csp
    assert "'unsafe-eval'" not in csp
    assert "*" not in csp.replace("'self'", "")


@pytest.mark.parametrize("method,path", NEW_SURFACES)
def test_every_answer_of_the_new_surfaces_carries_the_security_headers(server, method, path):
    """The headers of every answer, not only of the pages.

    X-Content-Type-Options stops the browser from guessing the type of a
    file (a CSV that is really something else), X-Frame-Options keeps the
    answer out of a frame of another site, and Referrer-Policy keeps the
    paths (which carry ids) out of the Referer of a third party.
    """
    status, _body, headers = _request(server, method, path)
    assert status in (200, 400), (path, status)
    assert _header(headers, "X-Content-Type-Options") == "nosniff"
    assert _header(headers, "X-Frame-Options") == "DENY"
    assert _header(headers, "Referrer-Policy") == "no-referrer"


@pytest.mark.parametrize("path", ("/api/leads", "/api/workflows", "/api/email/config"))
def test_the_preflight_of_the_new_surfaces_carries_the_security_headers(server, path):
    """The answer of the preflight is an answer of the server like any other.

    A browser asks for the permission of a cross-origin request with an
    OPTIONS: that answer carries the same security headers as the rest, so
    the policy of the server does not depend on the verb of the request.
    """
    status, _body, headers = _request(server, "OPTIONS", path, None, {"Origin": FOREIGN_ORIGIN})
    assert status == 204
    assert _header(headers, "X-Content-Type-Options") == "nosniff"
    assert _header(headers, "X-Frame-Options") == "DENY"
    assert _header(headers, "Referrer-Policy") == "no-referrer"
    # And a foreign origin gets no permission at all.
    assert _header(headers, "Access-Control-Allow-Origin") == ""


# ── the origins: nobody reads the answers of the local server ────────────

@pytest.mark.parametrize("method,path", NEW_SURFACES)
def test_no_endpoint_of_the_new_surfaces_answers_with_a_wildcard_origin(server, method, path):
    """A wildcard says to every site of the world "you may read this".

    The answers of the new surfaces name the origin of the request (the
    app itself) or name none at all: never a wildcard, and never a wildcard
    with the credentials of the owner.
    """
    status, _body, headers = _request(server, method, path)
    assert _header(headers, "Access-Control-Allow-Origin") != "*"
    assert not (_header(headers, "Access-Control-Allow-Origin") == "*"
                and _header(headers, "Access-Control-Allow-Credentials") == "true")


def test_a_foreign_origin_gets_no_cors_header_at_all(server):
    """A page of another site cannot read the answers of the local server.

    The pages are still served (a browser may open them), but no CORS
    header names the foreign origin: the browser refuses to hand the
    answer over. The API refuses it outright.
    """
    for path in PAGES:
        status, _body, headers = _get(server, path, {"Origin": FOREIGN_ORIGIN})
        assert status == 200, path
        assert _header(headers, "Access-Control-Allow-Origin") == "", path
    status, body, headers = _get(server, "/api/leads", {"Origin": FOREIGN_ORIGIN})
    assert status == 403
    assert json.loads(body)["error"] == "forbidden_origin"
    assert _header(headers, "Access-Control-Allow-Origin") == ""


def test_the_allowlisted_origin_is_named_and_never_wildcarded(server):
    """The origin of the app is named in the answer: not a wildcard."""
    status, _body, headers = _get(server, "/api/leads", {"Origin": APP_ORIGIN})
    assert status == 200
    assert _header(headers, "Access-Control-Allow-Origin") == APP_ORIGIN
    assert _header(headers, "Access-Control-Allow-Credentials") == "true"


def test_a_cross_site_write_is_refused_and_nothing_is_written(server):
    """A page of another site cannot change the account of the owner.

    The refusal happens before the endpoint runs: the account is not
    touched and no password reaches the secrets store.
    """
    status, body, _headers = _post(server, "/api/email/config", {
        "smtp_host": SMTP_HOST,
        "smtp_port": 587,
        "username": ACCOUNT_USER,
        "password": TEST_PASSWORD,
    }, {"Origin": FOREIGN_ORIGIN, "Sec-Fetch-Site": "cross-site"})
    assert status == 403
    assert json.loads(body)["error"] == "forbidden_origin"
    # Nothing was written: there is no account and no password.
    status, body, _headers = _get(server, "/api/email/config")
    data = json.loads(body)
    assert data["smtp_host"] == ""
    assert data["has_password"] is False


def test_the_pipeline_of_the_owner_is_not_served_to_another_machine(server):
    """A request that does not come from this machine is refused.

    The X-Forwarded-For header is what a relay (a tunnel, a phone paired
    on the network) adds: with it the request is not local any more, and
    the data of the owner needs a session.
    """
    for path in ("/api/leads", "/api/workflows", "/api/email/config"):
        status, body, _headers = _get(server, path, {"X-Forwarded-For": "203.0.113.7"})
        assert status == 401, (path, status)
        assert json.loads(body)["error"] == "authentication required"


def test_the_public_health_endpoint_keeps_its_wildcard_without_credentials(server):
    """The one endpoint that answers with a wildcard, and it is a public one.

    /api/health is published for the health checks of the desktop shell and
    for the status pages of the outside world: it carries the version of
    the code and nothing else, and the wildcard never comes with
    credentials. It is written down here so that a second wildcard is never
    added by accident.
    """
    status, body, headers = _get(server, "/api/health")
    assert status == 200
    assert _header(headers, "Access-Control-Allow-Origin") == "*"
    assert _header(headers, "Access-Control-Allow-Credentials") == ""
    # It is read from anywhere: it may not carry the state of the machine.
    assert set(json.loads(body)) <= HEALTH_KEYS


# ── the password of the account: it never comes back ─────────────────────

def test_the_password_of_the_email_account_never_comes_back(server, account):
    """The password goes to the secrets store and never comes back.

    Not in the answer of the settings, not in the health check, not in the
    numbers of the day: the page only learns whether there is a password.
    """
    assert account["has_password"] is True
    for path in ("/api/email/config", "/api/health", "/api/briefing/daily"):
        status, body, headers = _get(server, path)
        assert status == 200, (path, status)
        assert TEST_PASSWORD not in body, path
        assert TEST_PASSWORD not in json.dumps(dict(headers)), path
    # The settings say that there is a password, and nothing more.
    status, body, _headers = _get(server, "/api/email/config")
    data = json.loads(body)
    assert data["has_password"] is True
    assert "password" not in data
    assert set(data["config"]) == {"smtp_host", "smtp_port", "imap_host", "imap_port",
                                   "username", "from_name", "daily_limit"}


def test_the_password_of_the_email_account_is_not_written_in_the_database(server, account):
    """The database holds the settings; the password is not one of them.

    The password lives in the secrets store (the keychain, or a file of
    0600 where there is no keychain). The database of the app is a file
    that anybody with the account can read: the password must not be in
    it, not even in the part of it that the log of the transactions keeps.
    """
    from ops_dashboard import db

    path = Path(db.DB_PATH)
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            assert TEST_PASSWORD.encode("utf-8") not in candidate.read_bytes(), candidate
    with db.db() as conn:
        rows = conn.execute("SELECT * FROM email_settings").fetchall()
    for row in rows:
        assert TEST_PASSWORD not in " ".join(str(value) for value in tuple(row))


def test_the_refusal_of_the_account_does_not_carry_the_password(server, account):
    """Even a refusal says nothing about the password.

    A lead without a draft is refused before the mail server is asked, and
    the answer of the refusal names the missing field, never the secret.
    """
    status, body, _headers = _post(server, "/api/leads", {"name": LEAD_NAME})
    assert status == 201, body
    lead_id = json.loads(body)["lead"]["id"]
    status, body, _headers = _post(server, f"/api/leads/{lead_id}/send", {})
    assert status == 400
    assert json.loads(body)["error"] == "missing_email"
    assert TEST_PASSWORD not in body


# ── the check of a URL: never inside ──────────────────────────────────────

@pytest.mark.parametrize("url", INSIDE_URLS)
def test_the_check_of_a_url_refuses_the_addresses_that_point_inside(server, url):
    """The check of a URL never reaches inside the machine.

    The loopback, the private ranges and the metadata of the clouds are
    refused with a 400 before the request is made: the answer of the
    endpoint is the refusal, not a page of the local network.
    """
    status, body, _headers = _post(server, "/api/workflows/check-url", {"url": url})
    assert status == 400, (url, body)
    data = json.loads(body)
    assert data["ok"] is False
    assert data["error"] == "host_not_public"
    assert "public" in data["message"]


# ── the exports: a file cannot run a formula ─────────────────────────────

def test_the_export_of_the_leads_cannot_run_a_formula(server):
    """A name that is a formula is written as the text it is.

    The spreadsheet of the accountant reads a cell that starts with "=" as
    a formula: a name that comes from a web page or from a form would run
    when the file is opened. The export quotes the cell, so the file shows
    the text and runs nothing.
    """
    status, body, _headers = _post(server, "/api/leads", {
        "name": FORMULA_PAYLOAD,
        "company": FORMULA_PAYLOAD,
    })
    assert status == 201, body
    # A lead with an ordinary name, to see that the rule touches only the
    # cells that could be a formula.
    status, body, _headers = _post(server, "/api/leads", {
        "name": LEAD_NAME,
        "company": LEAD_COMPANY,
    })
    assert status == 201, body

    status, body, headers = _get(server, "/api/leads/export.csv")
    assert status == 200
    assert _header(headers, "Content-Type").startswith("text/csv")
    assert "attachment" in _header(headers, "Content-Disposition")
    # The payload never appears without the quote that turns it into text.
    assert body.count(FORMULA_PAYLOAD) == body.count("'" + FORMULA_PAYLOAD)

    rows = _rows(body)
    header, *data = rows
    assert header[:3] == ["id", "name", "company"]
    row = next(row for row in data if row[1] == "'" + FORMULA_PAYLOAD)
    assert row[2] == "'" + FORMULA_PAYLOAD
    # An ordinary name is written as it is: the rule does not touch it.
    ordinary = next(row for row in data if row[1] == LEAD_NAME)
    assert ordinary[2] == LEAD_COMPANY
    # No cell of the file is a formula.
    for row in data:
        for cell in row:
            if cell and cell[0] in FORMULA_STARTS:
                assert cell.startswith("'"), cell


def test_the_export_of_the_invoices_cannot_run_a_formula(server):
    """The same rule for the file of accounting."""
    status, body, headers = _post(server, "/api/workflows/invoices-csv", {
        "invoices": [{"date": "2026-12-01", "vendor": FORMULA_PAYLOAD, "net": "120.00"}],
    })
    assert status == 200, body
    assert _header(headers, "Content-Type").startswith("text/csv")
    rows = _rows(body)
    header, *data = rows
    assert header[:3] == ["date", "vendor", "invoice_no"]
    assert data[0][1] == "'" + FORMULA_PAYLOAD
    for row in data:
        for cell in row:
            if cell and cell[0] in FORMULA_STARTS:
                assert cell.startswith("'"), cell


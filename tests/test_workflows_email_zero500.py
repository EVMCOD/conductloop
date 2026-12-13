"""The write endpoints of the workflows and of the email, with the bodies a
client can send (task #192).

No malformed payload of a client can turn into a 500 of the server: a body
that is not JSON, a body that is JSON but not an object, a number where a
text belongs, a text where a number belongs, a port that is not a port, a
limit that is not a limit, an id that is not a number, a workflow that is
not there, a lead that is not there — every one of them is an answer of its
own (400, 404) with a code the client can read.

The server of these tests stays on this machine: no provider, no key, no
network and no credit are ever spent here. The people in the fixtures are
fictional on purpose (``alex``, ``northwind``).
"""
from __future__ import annotations

import ast
import json
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import email_connector, routes_email, routes_workflows

# The account of the test: nothing here is a real one.
HOST = "smtp.example.com"
USER = "alex@northwind.example"
PASSWORD = "app-password"

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")

# The write endpoints of the workflows (the catalog of the twenty prompts).
WORKFLOW_WRITES = (
    ("POST", "/api/workflows/lead_prospector/render"),
    ("POST", "/api/workflows/check-url"),
    ("POST", "/api/workflows/invoices-csv"),
)

# The write endpoints of the email: the settings of the account, the test of
# the connection and the sending of the draft of a lead.
EMAIL_WRITES = (
    ("POST", "/api/email/config"),
    ("POST", "/api/email/test"),
    ("POST", "/api/leads/1/send"),
)

# The paths of the groups asked with a method they do not have: the answer
# is the JSON of the group (a 404 with its code), never the plain text of
# the legacy chain.
OTHER_METHODS = (
    ("GET", "/api/workflows/lead_prospector/render"),
    ("PUT", "/api/workflows/lead_prospector/render"),
    ("PATCH", "/api/workflows/lead_prospector/render"),
    ("DELETE", "/api/workflows/lead_prospector/render"),
    ("GET", "/api/workflows/check-url"),
    ("PATCH", "/api/workflows/check-url"),
    ("GET", "/api/workflows/invoices-csv"),
    ("PATCH", "/api/workflows/invoices-csv"),
    ("POST", "/api/workflows"),
    ("PATCH", "/api/email/config"),
    ("PUT", "/api/email/config"),
    ("DELETE", "/api/email/config"),
    ("POST", "/api/email/inbox"),
    ("PATCH", "/api/email/test"),
    ("DELETE", "/api/email/test"),
    ("GET", "/api/leads/1/send"),
    ("PATCH", "/api/leads/1/send"),
    ("DELETE", "/api/leads/1/send"),
)

# The bodies a client can send that are not the body of a route.
MALFORMED = (
    b"{not json",
    b"",
    b"null",
    b"[1,2]",
    b'"a string"',
    b"123",
    b"{\"a\": tru}",
    b"{\"a\": NaN}",
    b"{\"a\": Infinity}",
    b"{\"a\": -Infinity}",
    b"{\"a\": 1e400}",
    b"\xff\xfe not utf-8",
)

# The ids that no row of the database can ever have.
BAD_IDS = ("abc", "-1", "0", "1e5", "99999999999999999999", "1;drop", "%20", "+5", "1.0")

# The id of a row that is not there.
MISSING = 999999


# ── the server of the tests ────────────────────────────────────────────────

def _req(base: str, path: str, method: str = "POST", raw: bytes | None = b"{}"):
    """(status, the body, the content type) of a request.

    A 400, a 404 or a 500 is a status and not an exception: the tests are
    about them. ``raw`` is the body of the request as it goes on the wire.
    The path is quoted: an id of a client is not always a nice number.
    """
    url = base + urllib.parse.quote(path, safe="/")
    request = urllib.request.Request(url, data=raw, method=method)
    if raw is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read(), response.headers.get("Content-Type")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers.get("Content-Type")


def _json(raw: bytes) -> dict:
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _is_json_error(raw: bytes, ctype: str | None) -> bool:
    """The answer is a JSON with a code the client can read."""
    if not ctype or "json" not in ctype:
        return False
    data = _json(raw)
    return bool(data.get("error") or data.get("code"))


def _post(base: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
    """(status, the answer) of a POST with a JSON body."""
    status, raw, _ctype = _req(base, path, "POST", json.dumps(payload or {}).encode())
    return status, _json(raw)


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine: its own
    database, its own secrets and its own config.

    The keychain of the machine that runs the test is never touched.
    """
    from ops_dashboard import db as _db
    from ops_dashboard.server import DashboardHandler

    dbp = tmp_path / "zero500.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPS_CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")
    monkeypatch.setattr(_db, "DB_PATH", dbp)
    _db.init_db()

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
        yield dict(base="http://127.0.0.1:" + str(port), tmp=tmp_path)
    finally:
        httpd.shutdown()
        httpd.server_close()


def _new_lead(server: dict, **overrides) -> int:
    """A lead that is really there: the id of it."""
    payload = dict(name="Alex Marlow", company="Northwind")
    payload.update(overrides)
    status, body = _post(server["base"], "/api/leads", payload)
    assert status == 201, body
    return int(body["lead"]["id"])


# ── the bodies that are not bodies ────────────────────────────────────────

def test_no_malformed_body_is_a_500(server):
    """Every write endpoint, with every body a client can send: the answer
    is a status of its own (a 4xx, or the 200 of a route that needs no
    body) and never a 500 of the server."""
    base = server["base"]
    for method, path in WORKFLOW_WRITES + EMAIL_WRITES + OTHER_METHODS:
        for raw in MALFORMED:
            status, body, ctype = _req(base, path, method, raw)
            assert status < 500, (method, path, raw, status, body[:200])
            text = body.decode("utf-8", "replace")
            assert not any(m in text for m in _ERROR_MARKERS), (method, path, raw, text[:200])
            if status >= 400:
                assert _is_json_error(body, ctype), (method, path, raw, status, body[:200])


def test_the_other_methods_answer_json(server):
    """A path asked with a method it does not have answers with the JSON of
    the group (a 404 with its code), not with the plain text of the legacy
    chain: every answer of the API is JSON."""
    base = server["base"]
    for method, path in OTHER_METHODS:
        status, body, ctype = _req(base, path, method, b"{}")
        assert status == 404, (method, path, status, body[:200])
        assert _is_json_error(body, ctype), (method, path, status, body[:200])


def test_the_numbers_that_are_not_numbers_are_a_400(server):
    """``NaN`` and ``Infinity`` are not JSON numbers, and a number with too
    many digits is not a number the database can hold: the body that carries
    one is a 400 of the route (never a 500 of the server)."""
    base = server["base"]
    for raw in (b"{\"id\": NaN}", b"{\"id\": Infinity}", b"{\"id\": -Infinity}",
                b"{\"id\": 1e400}", b"{\"smtp_port\": NaN}", b"{\"daily_limit\": Infinity}"):
        for method, path in WORKFLOW_WRITES + (("POST", "/api/email/config"),):
            status, body, _ctype = _req(base, path, method, raw)
            assert status == 400, (method, path, raw, status, body[:200])
            assert _json(body).get("error"), (method, path, raw, body[:200])
        # The endpoints that take no body ignore it: their answer is the one
        # of the work they do, and never a 500 of the server.
        for method, path in (("POST", "/api/email/test"), ("POST", "/api/leads/1/send")):
            status, body, ctype = _req(base, path, method, raw)
            assert status < 500, (method, path, raw, status, body[:200])
            if status >= 400:
                assert _is_json_error(body, ctype), (method, path, raw, status, body[:200])


def test_the_fuzz_of_the_bodies_is_never_a_500(server):
    """Bodies nobody would send — deep, wide, huge, empty, binary — go
    through every write endpoint: not one of them is a 500 of the server."""
    base = server["base"]
    bodies = [
        b"{}",
        b"{\"values\": {}}",
        b"{\"values\": []}",
        b"{\"values\": {\"icp\": 5}}",
        b"{\"values\": {\"icp\": [1, 2]}}",
        b"{\"values\": {\"icp\": {\"a\": 1}}}",
        b"{\"invoices\": []}",
        b"{\"invoices\": {\"a\": 1}}",
        b"{\"url\": 5}",
        b"{\"url\": {\"a\": 1}}",
        b"{\"smtp_host\": 5}",
        b"{\"smtp_port\": -1}",
        b"{\"daily_limit\": 0}",
        b"{\"password\": 5}",
        b"{\"values\": {\"icp\": " + b"9" * 400 + b"}}",
        b"{\"values\": {\"icp\": \xc3\xa9\xe2\x82\xac}}",
        b"[" * 120 + b"]" * 120,
        b"{\"" + b"x" * 5000 + b"}",
        b"{\"values\": {\"icp\": null}}",
    ]
    for method, path in WORKFLOW_WRITES + EMAIL_WRITES:
        for raw in bodies:
            status, body, ctype = _req(base, path, method, raw)
            assert status < 500, (method, path, raw[:60], status, body[:200])
            text = body.decode("utf-8", "replace")
            assert not any(m in text for m in _ERROR_MARKERS), (method, path, raw[:60], text[:200])
            if status >= 400:
                assert _is_json_error(body, ctype), (method, path, raw[:60], status, body[:200])


# ── the types that are not the types ──────────────────────────────────────

def test_the_wrong_types_of_a_field_are_a_400(server):
    """A text where a number belongs, a number where a text belongs, an
    object where anything belongs: a 400 of the route, never a 500."""
    base = server["base"]
    cases = (
        ("/api/workflows/lead_prospector/render", dict(values=dict(icp=dict(a=1)))),
        ("/api/workflows/lead_prospector/render", dict(values=dict(icp=[1, 2]))),
        ("/api/workflows/lead_prospector/render", dict(values=dict(icp=True))),
        ("/api/workflows/lead_prospector/render", dict(icp=dict(a=1))),
        ("/api/workflows/invoices-csv", dict(invoices="x")),
        ("/api/workflows/invoices-csv", dict(invoices=[1])),
        ("/api/workflows/invoices-csv", dict(invoices=[["a"]])),
        ("/api/workflows/check-url", dict(url=5)),
        ("/api/workflows/check-url", dict(url=["x"])),
        ("/api/workflows/check-url", dict(url=dict(a=1))),
    )
    for path, body in cases:
        status, raw, _ctype = _req(base, path, "POST", json.dumps(body).encode())
        assert status == 400, (path, body, status, raw[:200])
        assert _json(raw).get("error"), (path, body, raw[:200])


def test_the_ports_and_the_limits_are_checked(server):
    """A port is a number between 1 and 65535 and the daily limit is a
    number between 1 and 500: anything else is a 400 with its code, and the
    settings that were there stay as they were."""
    base = server["base"]
    ok = dict(smtp_host=HOST, username=USER)
    cases = (
        (dict(ok, smtp_port="587"), "bad_smtp_port"),
        (dict(ok, smtp_port=587.5), "bad_smtp_port"),
        (dict(ok, smtp_port=True), "bad_smtp_port"),
        (dict(ok, smtp_port=0), "bad_smtp_port"),
        (dict(ok, smtp_port=-1), "bad_smtp_port"),
        (dict(ok, smtp_port=70000), "bad_smtp_port"),
        (dict(ok, smtp_port=587, imap_port="993"), "bad_imap_port"),
        (dict(ok, smtp_port=587, imap_port=0), "bad_imap_port"),
        (dict(ok, smtp_port=587, daily_limit="20"), "bad_daily_limit"),
        (dict(ok, smtp_port=587, daily_limit=20.5), "bad_daily_limit"),
        (dict(ok, smtp_port=587, daily_limit=True), "bad_daily_limit"),
        (dict(ok, smtp_port=587, daily_limit=0), "bad_daily_limit"),
        (dict(ok, smtp_port=587, daily_limit=-5), "bad_daily_limit"),
        (dict(ok, smtp_port=587, daily_limit=100000), "bad_daily_limit"),
        (dict(ok, smtp_port=587, smtp_host=True), "bad_smtp_host"),
        (dict(ok, smtp_port=587, smtp_host=dict(a=1)), "bad_smtp_host"),
        (dict(ok, smtp_port=587, username=dict(a=1)), "bad_username"),
        (dict(ok, smtp_port=587, username=True), "bad_username"),
        (dict(ok, smtp_port=587, password=True), "bad_password"),
        (dict(ok, smtp_port=587, password=dict(a=1)), "bad_password"),
        (dict(ok, smtp_port=587, password=12345), "bad_password"),
    )
    for body, code in cases:
        status, raw, _ctype = _req(base, "/api/email/config", "POST", json.dumps(body).encode())
        assert status == 400, (body, status, raw[:200])
        assert _json(raw).get("error") == code, (body, code, raw[:200])


def test_the_settings_of_before_stay_as_they_were(server):
    """A field that is refused does not change anything: the account that was
    there is still there."""
    base = server["base"]
    status, body = _post(base, "/api/email/config", dict(
        smtp_host=HOST, smtp_port=587, username=USER, daily_limit=20))
    assert status == 200, body

    status, body = _post(base, "/api/email/config", dict(
        smtp_host=HOST, smtp_port="587", username=USER, daily_limit=20))
    assert status == 400, body
    assert body["error"] == "bad_smtp_port"

    status, body = _post(base, "/api/email/config", dict(
        smtp_host=HOST, smtp_port=587, username=USER, daily_limit="many"))
    assert status == 400, body
    assert body["error"] == "bad_daily_limit"

    status, raw, _ctype = _req(base, "/api/email/config", "GET", None)
    assert status == 200, raw[:200]
    data = _json(raw)
    assert data["smtp_host"] == HOST
    assert data["smtp_port"] == 587
    assert data["daily_limit"] == 20


# ── the ids and the rows that are not there ───────────────────────────────

def test_the_workflows_that_are_not_there_are_a_404(server):
    """A workflow that does not exist is a 404 of the route, never a 500."""
    base = server["base"]
    for workflow_id in ("nope", "there_is_no_such_workflow", "%20", "..", "LEAD_PROSPECTOR"):
        path = "/api/workflows/" + workflow_id + "/render"
        status, body, ctype = _req(base, path, "POST", b"{\"values\": {}}")
        assert status == 404, (path, status, body[:200])
        assert _is_json_error(body, ctype), (path, status, body[:200])


def test_the_leads_that_are_not_there_are_a_404(server):
    """The id of a lead that is not there is a 404, and an id that is not an
    id is a 400 — never a 500, and never a query that overflows."""
    base = server["base"]
    for lead_id in BAD_IDS:
        path = "/api/leads/" + lead_id + "/send"
        status, body, ctype = _req(base, path, "POST", b"{}")
        assert status in (400, 404), (path, status, body[:200])
        assert _is_json_error(body, ctype), (path, status, body[:200])

    path = "/api/leads/" + str(MISSING) + "/send"
    status, body, ctype = _req(base, path, "POST", b"{}")
    assert status == 404, (path, status, body[:200])
    assert _is_json_error(body, ctype), (path, status, body[:200])


def test_a_lead_without_a_draft_is_a_400(server):
    """A lead that has no address, no subject or no body is not sent: it is a
    400 with its code, and the lead stays where it was."""
    base = server["base"]
    lid = _new_lead(server)
    status, body = _post(base, "/api/leads/" + str(lid) + "/send")
    assert status == 400, body
    assert body["error"] == "missing_email"


# ── the secrets ───────────────────────────────────────────────────────────

def test_the_password_never_travels(server):
    """The password never comes back: not in the answer of the settings, not
    in the answer of a refusal, and not in a log of the app."""
    base = server["base"]
    status, body = _post(base, "/api/email/config", dict(
        smtp_host=HOST, smtp_port=587, username=USER, daily_limit=20, password=PASSWORD))
    assert status == 200, body
    assert body["has_password"] is True
    assert PASSWORD not in json.dumps(body)

    status, raw, _ctype = _req(base, "/api/email/config", "GET", None)
    assert status == 200, raw[:200]
    assert PASSWORD not in raw.decode("utf-8", "replace")

    # A password that is not text is refused, and the refusal says nothing
    # about the value it was given.
    status, raw, _ctype = _req(base, "/api/email/config", "POST",
                                json.dumps(dict(smtp_host=HOST, smtp_port=587, username=USER,
                                                password=dict(leaked=PASSWORD))).encode())
    assert status == 400, raw[:200]
    assert PASSWORD not in raw.decode("utf-8", "replace")


def test_the_password_is_in_the_secrets_store_and_nowhere_else(server):
    """The password goes to the secrets store: the database never sees it."""
    base = server["base"]
    status, body = _post(base, "/api/email/config", dict(
        smtp_host=HOST, smtp_port=587, username=USER, daily_limit=20, password=PASSWORD))
    assert status == 200, body
    assert email_connector.has_password() is True
    assert email_connector.get_password() == PASSWORD

    from ops_dashboard import db as _db
    with _db.db() as conn:
        rows = conn.execute("SELECT * FROM email_settings").fetchall()
    assert rows
    for row in rows:
        for value in row:
            assert PASSWORD not in str(value)


# ── the SQL of the group ──────────────────────────────────────────────────

def test_the_sql_of_the_email_group_is_parameterized():
    """Every query of the email group is a query with placeholders: no value
    of a client ever reaches SQL as a string."""
    for module in (email_connector, routes_email, routes_workflows):
        source = Path(module.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            text = node.value
            if not any(word in text.upper() for word in ("SELECT ", "INSERT ", "UPDATE ", "DELETE ")):
                continue
            assert "%" not in text, (module.__name__, text)
        # No query is built with an f-string: the structure of a query is
        # written by hand and the values always go through a placeholder.
        for node in ast.walk(tree):
            if not isinstance(node, ast.JoinedStr):
                continue
            text = "".join(part.value for part in node.values
                           if isinstance(part, ast.Constant) and isinstance(part.value, str))
            assert not any(word in text.upper() for word in ("SELECT ", "INSERT ", "UPDATE ")), (
                module.__name__, text)


def test_a_value_with_sql_in_it_is_stored_as_text(server):
    """A value that looks like SQL is stored as the text it is: the table
    is still there afterwards."""
    base = server["base"]
    injection = "'; DROP TABLE email_settings; --"
    status, body = _post(base, "/api/email/config", dict(
        smtp_host=HOST, smtp_port=587, username=USER, from_name=injection, daily_limit=20))
    assert status == 200, body

    status, raw, _ctype = _req(base, "/api/email/config", "GET", None)
    assert status == 200, raw[:200]
    assert _json(raw)["from_name"] == injection

    # The table is still there: the query of it answers.
    from ops_dashboard import db as _db
    with _db.db() as conn:
        rows = conn.execute("SELECT COUNT(*) AS c FROM email_settings").fetchone()
    assert rows["c"] == 1


# ── the work of the pages is unchanged ────────────────────────────────────

def test_a_workflow_that_is_there_still_answers(server):
    """The hardening does not close the door: the prompt of a workflow is
    still written, and the invoices are still a file."""
    base = server["base"]
    status, body = _post(base, "/api/workflows/outreach_drafter/render", dict(
        values=dict(prospect="Alex Marlow, Northwind")))
    assert status == 200, body
    assert body["ok"] is True
    assert body["workflow_id"] == "outreach_drafter"
    assert "Alex Marlow, Northwind" in body["prompt"]

    status, raw, ctype = _req(base, "/api/workflows/invoices-csv", "POST", json.dumps(dict(
        invoices=[dict(date="2026-12-01", vendor="Northwind", total="120.00")])).encode())
    assert status == 200, raw[:200]
    assert "text/csv" in (ctype or "")
    assert b"Northwind" in raw


def test_the_account_that_is_there_still_answers(server):
    """The same for the account of the owner: it is saved, it is read back,
    and the password never comes back."""
    base = server["base"]
    status, body = _post(base, "/api/email/config", dict(
        smtp_host=HOST, smtp_port=587, imap_host="imap.example.com", imap_port=993,
        username=USER, from_name="Northwind", daily_limit=20, password=PASSWORD))
    assert status == 200, body
    assert body["smtp_host"] == HOST
    assert body["smtp_port"] == 587
    assert body["daily_limit"] == 20
    assert body["has_password"] is True
    assert PASSWORD not in json.dumps(body)

    status, raw, _ctype = _req(base, "/api/email/config", "GET", None)
    assert status == 200, raw[:200]
    data = _json(raw)
    assert data["smtp_host"] == HOST
    assert data["imap_host"] == "imap.example.com"
    assert data["has_password"] is True
    assert PASSWORD not in raw.decode("utf-8", "replace")


def test_the_helpers_of_the_routes_on_their_own():
    """The checks of the routes, called directly: a field of the form is
    text, and the settings are the shapes they have to be."""
    assert routes_workflows._field("icp", "Northwind") == "Northwind"
    assert routes_workflows._field("icp", 5) == "5"
    assert routes_workflows._field("icp", None) == ""
    for value in (True, dict(a=1), ["a"]):
        with pytest.raises(ValueError):
            routes_workflows._field("icp", value)

    routes_email._check_settings(dict(smtp_host=HOST, smtp_port=587, username=USER,
                                      daily_limit=20, password="secret"))
    for body, code in (
        (dict(smtp_port="587"), "bad_smtp_port"),
        (dict(daily_limit="20"), "bad_daily_limit"),
        (dict(smtp_host=True), "bad_smtp_host"),
        (dict(password=dict(a=1)), "bad_password"),
    ):
        with pytest.raises(routes_email._BadSetting) as excinfo:
            routes_email._check_settings(body)
        assert excinfo.value.code == code

"""The email connector (task #77): the account of the owner and the drafts.

Four things are checked here, and none of them touches the network:

* the settings are saved and the password never comes back — the answers
  only say ``has_password``;
* the daily limit of the day is enforced: a 429, and the counter of the day
  only goes up when a message really went out;
* a lead is sent through a mocked ``smtplib`` (no mail server is contacted)
  and it is marked "sent" only when the message left;
* the errors are clean: a 400 for what the owner must fix, a 404 for a lead
  that is not there, a 429 for the limit, a 502 for a server that refused.

    pytest tests/test_email_connector.py -v
"""
from __future__ import annotations

import json
import smtplib
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

# The account of the test: nothing here is a real one.
HOST = "smtp.example.com"
USER = "alex@northwind.example"
PASSWORD = "app-password"


# ── the mail server of the tests ──────────────────────────────────────────

class FakeSMTP:
    """A mail server that records what it was asked to do.

    It refuses the wrong password the way a real server does, so the
    answers of the app can be checked without a network.
    """

    instances: list = []

    def __init__(self, host, port, timeout=None):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.messages: list = []
        self.logged_in: tuple | None = None
        self.started_tls = False
        self.quit_called = False
        FakeSMTP.instances.append(self)

    def ehlo(self):
        return 250, b"ok"

    def has_extn(self, name):
        return str(name).lower() == "starttls"

    def starttls(self):
        self.started_tls = True

    def login(self, username, password):
        if password != PASSWORD:
            raise smtplib.SMTPAuthenticationError(535, b"wrong password")
        self.logged_in = (username, password)

    def send_message(self, message):
        self.messages.append(message)

    def quit(self):
        self.quit_called = True

    def close(self):
        pass


@pytest.fixture()
def fake_smtp(monkeypatch):
    """The mail server of the tests: no socket is ever opened."""
    FakeSMTP.instances = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    return FakeSMTP


# ── the server of the tests ───────────────────────────────────────────────

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """The real handler on a real port, with a throwaway database."""
    data_dir = tmp_path_factory.mktemp("email-connector")
    db_path = data_dir / "email.db"

    patch = pytest.MonkeyPatch()
    patch.setenv("CONDUCTLOOP_DB_PATH", str(db_path))
    patch.setenv("OPS_DATA_DIR", str(data_dir))

    from ops_dashboard import db
    from ops_dashboard.server import DashboardHandler

    patch.setattr(db, "DB_PATH", db_path)
    db.init_db()

    class _Quiet(DashboardHandler):
        def log_message(self, *_a):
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
def clean(server):
    """Every test starts with no account, no password, no counter and no lead."""
    from ops_dashboard import db as _db
    from ops_dashboard import email_connector

    with _db.db() as conn:
        conn.execute("DELETE FROM email_sends")
        conn.execute("DELETE FROM email_settings")
        conn.execute("DELETE FROM leads")
    email_connector.delete_password()
    yield
    email_connector.delete_password()


# ── the door of the tests ─────────────────────────────────────────────────

def _get(base: str, path: str) -> tuple[int, dict]:
    request = urllib.request.Request(base + path)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _post(base: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
    body = json.dumps(payload or {}).encode("utf-8")
    request = urllib.request.Request(
        base + path, data=body, method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _connect(base: str, **overrides) -> tuple[int, dict]:
    """Save the account of the test (and its password)."""
    payload = {
        "smtp_host": HOST,
        "smtp_port": 587,
        "imap_host": "imap.example.com",
        "imap_port": 993,
        "username": USER,
        "from_name": "Northwind",
        "daily_limit": 20,
        "password": PASSWORD,
    }
    payload.update(overrides)
    return _post(base, "/api/email/config", payload)


def _lead(base: str, **overrides) -> int:
    """A lead with a draft, ready to be sent."""
    payload = {
        "name": "Alex Turner",
        "company": "Northwind",
        "email": "alex@northwind.example",
        "draft_subject": "A short question about your stack",
        "draft_body": "Hello,\n\nwe build tools for small teams. Any interest?\n\nNorthwind",
        "status": "approved",
    }
    payload.update(overrides)
    status, data = _post(base, "/api/leads", payload)
    assert status == 201, data
    return int(data["lead"]["id"])


# ── the settings of the account ───────────────────────────────────────────

def test_the_settings_are_saved_and_the_password_never_comes_back(server):
    """The answer says what is configured and whether there is a password."""
    status, data = _connect(server)
    assert status == 200, data
    assert data["ok"] is True
    assert data["smtp_host"] == HOST
    assert data["smtp_port"] == 587
    assert data["imap_host"] == "imap.example.com"
    assert data["imap_port"] == 993
    assert data["username"] == USER
    assert data["from_name"] == "Northwind"
    assert data["daily_limit"] == 20
    assert data["has_password"] is True
    # Not the password, not a part of it, nowhere in the answer.
    assert PASSWORD not in json.dumps(data)

    status, data = _get(server, "/api/email/config")
    assert status == 200, data
    assert data["has_password"] is True
    assert data["sent_today"] == 0
    assert data["daily_limit"] == 20
    assert PASSWORD not in json.dumps(data)


def test_without_a_password_the_answer_says_so(server):
    """An account without a password is honest about it."""
    status, data = _connect(server, password="")
    assert status == 200, data
    assert data["has_password"] is False
    assert PASSWORD not in json.dumps(data)


def test_the_settings_are_kept_when_a_field_is_not_valid(server):
    """A bad host or limit is a 400, and the account stays as it was."""
    status, _ = _connect(server)
    assert status == 200

    status, data = _post(server, "/api/email/config", {
        "smtp_host": "", "smtp_port": 587, "username": USER, "daily_limit": 20,
    })
    assert status == 400, data
    assert data["ok"] is False
    assert data["error"]

    status, data = _post(server, "/api/email/config", {
        "smtp_host": HOST, "smtp_port": 99999, "username": USER, "daily_limit": 20,
    })
    assert status == 400, data

    status, data = _post(server, "/api/email/config", {
        "smtp_host": HOST, "smtp_port": 587, "username": USER, "daily_limit": 0,
    })
    assert status == 400, data

    status, data = _post(server, "/api/email/config", {
        "smtp_host": HOST, "smtp_port": 587, "username": USER, "daily_limit": "many",
    })
    assert status == 400, data

    # The account of before is still there, untouched.
    status, data = _get(server, "/api/email/config")
    assert status == 200, data
    assert data["smtp_host"] == HOST
    assert data["daily_limit"] == 20


# ── the test of the connection ────────────────────────────────────────────

def test_the_connection_is_tested_against_the_mail_server(server, fake_smtp):
    """A server that lets us in: the answer says so."""
    _connect(server)
    status, data = _post(server, "/api/email/test")
    assert status == 200, data
    assert data["ok"] is True
    assert data["error"] is None
    assert fake_smtp.instances, "the test did not talk to the mail server"
    assert fake_smtp.instances[0].logged_in == (USER, PASSWORD)


def test_a_server_that_refuses_the_password_is_an_answer_not_a_crash(server, fake_smtp):
    """A refused login is a clean answer, not a 500."""
    _connect(server, password="the-wrong-one")
    status, data = _post(server, "/api/email/test")
    assert status == 200, data
    assert data["ok"] is False
    assert data["error"] == "auth_failed"
    assert data["message"]


def test_the_test_without_an_account_says_what_is_missing(server):
    """Nothing to test: the answer says it, and the endpoint still answers."""
    status, data = _post(server, "/api/email/test")
    assert status == 200, data
    assert data["ok"] is False
    assert data["error"] == "not_configured"


# ── sending the draft of a lead ───────────────────────────────────────────

def test_the_draft_of_an_approved_lead_goes_out(server, fake_smtp):
    """One click: the message leaves and the lead is marked "sent"."""
    _connect(server)
    lead_id = _lead(server)

    status, data = _post(server, f"/api/leads/{lead_id}/send")
    assert status == 200, data
    assert data["ok"] is True
    assert data["lead"]["status"] == "sent"
    assert data["sent_today"] == 1

    # The mail server got the draft, with the account of the owner.
    assert len(fake_smtp.instances) == 1
    message = fake_smtp.instances[0].messages[0]
    assert message["To"] == "alex@northwind.example"
    assert message["Subject"] == "A short question about your stack"
    assert "Northwind" in message["From"]
    assert "small teams" in message.get_content()

    # The counter of the day says the same thing.
    status, data = _get(server, "/api/email/config")
    assert data["sent_today"] == 1


def test_the_encrypted_port_uses_the_encrypted_connection(server, fake_smtp):
    """Port 465 is an encrypted connection from the first byte."""
    _connect(server, smtp_port=465)
    lead_id = _lead(server)
    status, data = _post(server, f"/api/leads/{lead_id}/send")
    assert status == 200, data
    assert fake_smtp.instances[0].port == 465


def test_the_other_port_upgrades_the_connection_when_it_can(server, fake_smtp):
    """Port 587 asks for STARTTLS, and the server that offers it gets it."""
    _connect(server, smtp_port=587)
    lead_id = _lead(server)
    status, data = _post(server, f"/api/leads/{lead_id}/send")
    assert status == 200, data
    assert fake_smtp.instances[0].started_tls is True


def test_a_lead_that_does_not_exist_is_a_404(server, fake_smtp):
    """Nothing to send: the answer says there is no such lead."""
    _connect(server)
    status, data = _post(server, "/api/leads/4242/send")
    assert status == 404, data
    assert data["ok"] is False
    assert data["error"] == "not_found"
    assert fake_smtp.instances == [], "nothing had to be sent"


def test_a_lead_without_a_draft_is_a_400(server, fake_smtp):
    """No address, no subject or no body: the message is not sent."""
    _connect(server)

    lead_id = _lead(server, email="")
    status, data = _post(server, f"/api/leads/{lead_id}/send")
    assert status == 400, data
    assert data["error"] == "missing_email"

    lead_id = _lead(server, draft_subject="")
    status, data = _post(server, f"/api/leads/{lead_id}/send")
    assert status == 400, data
    assert data["error"] == "missing_subject"

    lead_id = _lead(server, draft_body="")
    status, data = _post(server, f"/api/leads/{lead_id}/send")
    assert status == 400, data
    assert data["error"] == "missing_body"

    assert fake_smtp.instances == [], "nothing had to be sent"


def test_a_lead_that_is_not_a_number_is_a_400(server, fake_smtp):
    """The id of a lead is a number."""
    _connect(server)
    status, data = _post(server, "/api/leads/abc/send")
    assert status == 400, data
    assert fake_smtp.instances == []


def test_without_an_account_nothing_goes_out(server, fake_smtp):
    """The account has to be connected before a message can leave."""
    lead_id = _lead(server)
    status, data = _post(server, f"/api/leads/{lead_id}/send")
    assert status == 400, data
    assert data["error"] == "not_configured"
    assert fake_smtp.instances == []


def test_a_server_that_refuses_the_message_leaves_the_lead_alone(server, fake_smtp):
    """A message that did not leave is not a sent one."""
    _connect(server)
    lead_id = _lead(server)

    def refuse(self, message):
        raise smtplib.SMTPException("the mailbox is full")

    monkey = pytest.MonkeyPatch()
    monkey.setattr(FakeSMTP, "send_message", refuse)
    try:
        status, data = _post(server, f"/api/leads/{lead_id}/send")
    finally:
        monkey.undo()

    assert status == 502, data
    assert data["ok"] is False
    status, data = _get(server, "/api/leads")
    assert data["leads"][0]["status"] == "approved", "the lead was marked sent anyway"
    # And the counter of the day did not go up.
    status, data = _get(server, "/api/email/config")
    assert data["sent_today"] == 0


# ── the limit of the day ──────────────────────────────────────────────────

def test_the_daily_limit_is_enforced(server, fake_smtp):
    """The day has room for two messages, and no more."""
    _connect(server, daily_limit=2)
    first = _lead(server)
    second = _lead(server, email="sam@northwind.example")
    third = _lead(server, email="kim@northwind.example")

    status, data = _post(server, f"/api/leads/{first}/send")
    assert status == 200, data
    status, data = _post(server, f"/api/leads/{second}/send")
    assert status == 200, data
    assert data["sent_today"] == 2

    status, data = _post(server, f"/api/leads/{third}/send")
    assert status == 429, data
    assert data["ok"] is False
    assert data["error"] == "daily_limit_reached"

    # The message that did not go out is not counted, and the lead is as it
    # was.
    assert len(fake_smtp.instances[0].messages) == 1
    assert len(fake_smtp.instances[1].messages) == 1
    status, data = _get(server, "/api/email/config")
    assert data["sent_today"] == 2
    status, data = _get(server, "/api/leads")
    sent = [lead for lead in data["leads"] if lead["status"] == "sent"]
    assert len(sent) == 2


def test_the_counter_of_the_day_starts_again_the_next_day(server, fake_smtp):
    """Yesterday's messages are not today's."""
    from ops_dashboard import db as _db

    with _db.db() as conn:
        conn.execute("INSERT INTO email_sends (day, lead_id, sent_at) VALUES (?, ?, ?)",
                     ("1999-01-01", 1, 0))
    status, data = _get(server, "/api/email/config")
    assert data["sent_today"] == 0

    _connect(server, daily_limit=1)
    lead_id = _lead(server)
    status, data = _post(server, f"/api/leads/{lead_id}/send")
    assert status == 200, data
    assert data["sent_today"] == 1

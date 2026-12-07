"""The read-only IMAP inbox preview (task #85): the buckets and the guard.

Four things are checked here, and none of them touches the network:

* the classification: the same words always give the same bucket, and the
  buckets are the four of the triage (``urgent``, ``client``, ``invoice``
  and ``noise``);
* the headers: the words of RFC 2047 are decoded, so a subject with
  accents arrives as text and not as ``=?utf-8?B?...?=``;
* the reading: the mailbox is read through a fake ``imaplib`` (no socket
  is ever opened) and the messages come back with their snippet and their
  bucket;
* the answers: a 400 when the IMAP account is not connected, and a clean
  JSON — never a 500 — when the mail server refuses or does not answer.

    pytest tests/test_email_inbox.py -v
"""
from __future__ import annotations

import imaplib
import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from ops_dashboard import email_inbox

# The account of the test: nothing here is a real one.
IMAP_HOST = "imap.example.com"
SMTP_HOST = "smtp.example.com"
USER = "alex@northwind.example"
PASSWORD = "app-password"


# ── the mail server of the tests ──────────────────────────────────────────

def _raw(subject: str, sender: str, body: str,
         date: str = "Mon, 30 Nov 2026 09:15:00 +0000") -> bytes:
    """One message of the fake mailbox, as the bytes of a mail."""
    lines = [
        f"From: {sender}",
        "To: owner@northwind.example",
        f"Subject: {subject}",
        f"Date: {date}",
        "Message-ID: <message@northwind.example>",
        "MIME-Version: 1.0",
        "Content-Type: text/plain; charset=utf-8",
        "",
        body,
    ]
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


# The mailbox of the tests: four messages, one of every bucket. The second
# one carries a subject of RFC 2047, so the decoding is checked too.
MAILBOX: dict[bytes, bytes] = {
    b"1": _raw("URGENT: the server of the client is down", "ops@northwind.example",
               "The server of the client has been down since eight. Please answer today."),
    b"2": _raw("=?utf-8?Q?Factura_2026-014_Ca=C3=B1o?=", "billing@northwind.example",
               "Hello,\n\nthe invoice of the month is attached.\n\nNorthwind"),
    b"3": _raw("The proposal for the new catalog", "sam@client.example",
               "Hello,\n\nhere is the proposal we talked about.\n\nSam"),
    b"4": _raw("Our newsletter of December", "news@vendor.example",
               "Hello,\n\nthe news of the month, and a discount of 20% off.\n\nThe team"),
}


class FakeIMAP:
    """The mail server of the tests: it answers, and it records everything.

    Every command is recorded, so the test can say that the mailbox was
    only read: nothing was stored, nothing was deleted and nothing was
    expunged. ``IMAP4_SSL`` is replaced by this class, so no socket is
    ever opened.
    """

    instances: list = []
    connect_error: Exception | None = None
    login_error: Exception | None = None
    messages: dict[bytes, bytes] = MAILBOX

    def __init__(self, host, port, timeout=None):
        if FakeIMAP.connect_error is not None:
            raise FakeIMAP.connect_error
        self.host = host
        self.port = port
        self.timeout = timeout
        self.calls: list[tuple] = []
        self.logged_in: tuple | None = None
        self.readonly: bool | None = None
        FakeIMAP.instances.append(self)

    def login(self, username, password):
        self.calls.append(("login", username))
        if FakeIMAP.login_error is not None:
            raise FakeIMAP.login_error
        if password != PASSWORD:
            raise imaplib.IMAP4.error("AUTHENTICATIONFAILED")
        self.logged_in = (username, password)

    def select(self, mailbox="INBOX", readonly=False):
        self.calls.append(("select", mailbox, readonly))
        self.readonly = readonly
        return "OK", [b"4"]

    def search(self, charset, criteria):
        self.calls.append(("search", criteria))
        numbers = sorted(FakeIMAP.messages)
        return "OK", [" ".join(n.decode("ascii") for n in numbers).encode("ascii")]

    def fetch(self, number, parts):
        self.calls.append(("fetch", number, parts))
        raw = FakeIMAP.messages.get(number)
        if raw is None:
            return "NO", [None]
        return "OK", [(b"1 (BODY[] {10}", raw), b")"]

    def logout(self):
        self.calls.append(("logout",))


@pytest.fixture()
def fake_imap(monkeypatch):
    """The mail server of the tests: no socket is ever opened."""
    FakeIMAP.instances = []
    FakeIMAP.connect_error = None
    FakeIMAP.login_error = None
    FakeIMAP.messages = MAILBOX
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeIMAP)
    return FakeIMAP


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
    data_dir = tmp_path_factory.mktemp("email-inbox")
    db_path = data_dir / "inbox.db"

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
    """Every test starts with no account, no password and no counter."""
    from ops_dashboard import db as _db
    from ops_dashboard import email_connector

    with _db.db() as conn:
        conn.execute("DELETE FROM email_sends")
        conn.execute("DELETE FROM email_settings")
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
        "smtp_host": SMTP_HOST,
        "smtp_port": 587,
        "imap_host": IMAP_HOST,
        "imap_port": 993,
        "username": USER,
        "from_name": "Northwind",
        "daily_limit": 20,
        "password": PASSWORD,
    }
    payload.update(overrides)
    return _post(base, "/api/email/config", payload)


# ── the classification ───────────────────────────────────────────────────

def test_the_four_buckets_are_the_ones_of_the_triage():
    """Every message lands in one of the four buckets, and only in one."""
    cases = [
        # (subject, sender, snippet, bucket)
        ("URGENT: the server is down", "ops@northwind.example", "It is down.", "urgent"),
        ("Action required: the contract", "sam@client.example", "Please read it.", "urgent"),
        ("Invoice 2026-014", "billing@northwind.example", "The invoice is attached.", "invoice"),
        ("Factura 2026-014", "facturacion@northwind.example", "Adjunto la factura.", "invoice"),
        ("The proposal for the catalog", "sam@client.example", "Here it is.", "client"),
        ("Contract renewal for 2027", "sam@client.example", "Let us talk.", "client"),
        ("Our newsletter of December", "news@vendor.example", "The news of the month.", "noise"),
        ("Your order has shipped", "orders@vendor.example", "Tracking number 441.", "noise"),
        ("Quick question", "sam@gmail.com", "Can we talk on Friday?", "noise"),
    ]
    for subject, sender, snippet, expected in cases:
        assert email_inbox.classify_email(subject, sender, snippet) == expected, \
            f"{subject!r} was not {expected}"
        assert email_inbox.classify_email(subject, sender, snippet) in email_inbox.CATEGORIES


def test_the_same_message_is_always_in_the_same_bucket():
    """The classification is deterministic: no model, no randomness."""
    subject, sender, snippet = "Invoice 2026-014", "billing@northwind.example", "Attached."
    first = email_inbox.classify_email(subject, sender, snippet)
    for _ in range(5):
        assert email_inbox.classify_email(subject, sender, snippet) == first
    assert first == "invoice"


def test_an_urgent_message_wins_over_the_invoice_words():
    """A message that waits for an answer today is urgent, whatever it is about."""
    assert email_inbox.classify_email(
        "URGENT: the invoice is overdue", "billing@northwind.example", "Overdue.") == "urgent"


def test_the_words_of_the_subject_are_read_before_the_body():
    """A marketing mail that ends with "unsubscribe" is still about the invoice."""
    assert email_inbox.classify_email(
        "Invoice 2026-014", "billing@northwind.example",
        "The invoice is attached. To unsubscribe click here.") == "invoice"


def test_a_message_of_a_personal_mailbox_with_no_words_is_noise():
    """Nothing to do with the business: noise."""
    assert email_inbox.classify_email("Hi", "sam@gmail.com", "How are you?") == "noise"


def test_a_message_of_a_company_with_no_words_is_a_client():
    """A counterpart of the business is a client, even without the words."""
    assert email_inbox.classify_email("Hello", "sam@client.example", "How are you?") == "client"


def test_a_message_without_words_is_noise():
    """Nothing to read: the message goes to the last bucket."""
    assert email_inbox.classify_email("", "", "") == "noise"


def test_the_words_are_read_with_and_without_accents():
    """The same word with and without its accent is the same word."""
    assert email_inbox.classify_email(
        "Fecha limite para responder", "sam@client.example", "") == "urgent"
    assert email_inbox.classify_email(
        "Fecha límite para responder", "sam@client.example", "") == "urgent"


def test_nothing_raises_on_what_the_caller_says():
    """A field that is not a text is not a crash."""
    for value in (None, 42, {"a": 1}, ["b"]):
        assert email_inbox.classify_email(value, value, value) in email_inbox.CATEGORIES


# ── the headers ───────────────────────────────────────────────────────────

def test_the_words_of_rfc_2047_are_decoded():
    """A subject that arrives encoded arrives as the words it carries."""
    assert email_inbox.decode_header_value(
        "=?utf-8?Q?Factura_2026-014_Ca=C3=B1o?=") == "Factura 2026-014 Caño"
    assert email_inbox.decode_header_value(
        "=?utf-8?B?UmFtw7NuIENhw7Fv?=") == "Ramón Caño"
    assert email_inbox.decode_header_value(
        "=?iso-8859-1?Q?Caf=E9?=") == "Café"
    # A subject that is not encoded is left as it is.
    assert email_inbox.decode_header_value("The proposal for the catalog") == \
        "The proposal for the catalog"
    # An empty header is an empty string, and nothing raises.
    assert email_inbox.decode_header_value(None) == ""
    assert email_inbox.decode_header_value("") == ""
    assert email_inbox.decode_header_value("=?unknown-charset?B?SGVsbG8=?=") == "Hello"


# ── the reading of the mailbox ────────────────────────────────────────────

def test_the_inbox_is_read_through_the_fake_server(server, fake_imap):
    """The newest messages come back with their snippet and their bucket."""
    _connect(server)
    status, data = _get(server, "/api/email/inbox")
    assert status == 200, data
    assert data["ok"] is True
    assert len(data["messages"]) == 4
    assert data["counts"] == {"urgent": 1, "client": 1, "invoice": 1, "noise": 1}


def test_the_newest_message_comes_first(server, fake_imap):
    """The newest message is the first of the list."""
    _connect(server)
    status, data = _get(server, "/api/email/inbox")
    assert status == 200, data
    subjects = [message["subject"] for message in data["messages"]]
    assert subjects[0] == "Our newsletter of December"
    assert subjects[-1] == "URGENT: the server of the client is down"


def test_the_subject_of_the_answer_is_decoded(server, fake_imap):
    """The subject of a message arrives as words, not as an encoded word."""
    _connect(server)
    status, data = _get(server, "/api/email/inbox")
    assert status == 200, data
    by_id = {message["id"]: message for message in data["messages"]}
    assert by_id["2"]["subject"] == "Factura 2026-014 Caño"
    assert by_id["2"]["category"] == "invoice"
    assert by_id["2"]["sender"] == "billing@northwind.example"
    assert by_id["2"]["from"] == "billing@northwind.example"
    assert by_id["2"]["date"].startswith("2026-11-30")


def test_the_snippet_is_short(server, fake_imap):
    """A snippet is a few lines: never the whole body."""
    _connect(server)
    status, data = _get(server, "/api/email/inbox")
    assert status == 200, data
    for message in data["messages"]:
        assert len(message["snippet"]) <= email_inbox.SNIPPET_MAX
        assert "\n" not in message["snippet"]
    by_id = {message["id"]: message for message in data["messages"]}
    assert by_id["2"]["snippet"] == "Hello, the invoice of the month is attached. Northwind"


def test_a_message_of_html_has_a_readable_snippet(server, fake_imap):
    """The words of an HTML body are the snippet, without the tags."""
    body = (
        "<html><head><style>p { color: red; }</style></head>"
        "<body><p>Hello,</p><p>the invoice of the month is attached.</p></body></html>"
    )
    FakeIMAP.messages = {
        b"1": (
            "From: billing@northwind.example\r\n"
            "Subject: Invoice 2026-014\r\n"
            "Content-Type: text/html; charset=utf-8\r\n"
            "\r\n" + body + "\r\n"
        ).encode("utf-8"),
    }
    _connect(server)
    status, data = _get(server, "/api/email/inbox")
    assert status == 200, data
    snippet = data["messages"][0]["snippet"]
    assert "<p>" not in snippet
    assert "color: red" not in snippet
    assert "the invoice of the month is attached." in snippet


def test_a_message_with_parts_keeps_the_plain_one(server, fake_imap):
    """A message with parts shows the plain text, not the HTML."""
    raw = (
        "From: sam@client.example\r\n"
        "Subject: The proposal\r\n"
        "MIME-Version: 1.0\r\n"
        'Content-Type: multipart/alternative; boundary="sep"\r\n'
        "\r\n"
        "--sep\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        "\r\n"
        "Hello, here is the proposal we talked about.\r\n"
        "--sep\r\n"
        "Content-Type: text/html; charset=utf-8\r\n"
        "\r\n"
        "<p>Hello, here is the proposal we talked about.</p>\r\n"
        "--sep--\r\n"
    )
    FakeIMAP.messages = {b"1": raw.encode("utf-8")}
    _connect(server)
    status, data = _get(server, "/api/email/inbox")
    assert status == 200, data
    assert data["messages"][0]["snippet"] == "Hello, here is the proposal we talked about."


def test_a_message_that_is_not_text_has_no_words(server, fake_imap):
    """A document sent alone has no words: its snippet is empty.

    The bytes of a PDF are not words: reading them as text would put
    binary rubbish in the preview of the inbox.
    """
    FakeIMAP.messages = {
        b"1": (
            b"From: billing@northwind.example\r\n"
            b"Subject: Invoice 2026-014\r\n"
            b"MIME-Version: 1.0\r\n"
            b'Content-Type: application/pdf; name="invoice.pdf"\r\n'
            b"\r\n"
        ) + b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\nbinary rubbish\n",
    }
    _connect(server)
    status, data = _get(server, "/api/email/inbox")
    assert status == 200, data
    message = data["messages"][0]
    assert message["snippet"] == ""
    assert "%PDF" not in message["snippet"]
    assert "�" not in message["snippet"]
    # The words of the subject are still read: the bucket is the same.
    assert message["category"] == "invoice"


def test_a_message_with_only_a_document_has_no_words(server, fake_imap):
    """A message whose only part is a document has no words either."""
    raw = (
        "From: billing@northwind.example\r\n"
        "Subject: Invoice 2026-014\r\n"
        "MIME-Version: 1.0\r\n"
        'Content-Type: multipart/mixed; boundary="sep"\r\n'
        "\r\n"
        "--sep\r\n"
        'Content-Type: application/pdf; name="invoice.pdf"\r\n'
        "Content-Transfer-Encoding: base64\r\n"
        "\r\n"
        "JVBERi0xLjQK\r\n"
        "--sep--\r\n"
    )
    FakeIMAP.messages = {b"1": raw.encode("utf-8")}
    _connect(server)
    status, data = _get(server, "/api/email/inbox")
    assert status == 200, data
    assert data["messages"][0]["snippet"] == ""


def test_a_long_body_is_cut(server, fake_imap):
    """A snippet is at most 240 characters, whatever the body says."""
    FakeIMAP.messages = {b"1": _raw("A long message", "sam@client.example", "word " * 400)}
    _connect(server)
    status, data = _get(server, "/api/email/inbox")
    assert status == 200, data
    snippet = data["messages"][0]["snippet"]
    assert len(snippet) == email_inbox.SNIPPET_MAX
    assert snippet.endswith("…")


def test_an_empty_inbox_is_an_empty_answer(server, fake_imap):
    """An inbox without messages is an answer with zeros, not an error."""
    FakeIMAP.messages = {}
    _connect(server)
    status, data = _get(server, "/api/email/inbox")
    assert status == 200, data
    assert data["ok"] is True
    assert data["messages"] == []
    assert data["counts"] == {"urgent": 0, "client": 0, "invoice": 0, "noise": 0}


def test_the_mailbox_is_only_read(server, fake_imap):
    """Nothing is ever changed in the mailbox of the owner."""
    _connect(server)
    status, _data = _get(server, "/api/email/inbox")
    assert status == 200
    assert fake_imap.instances, "the test did not talk to the mail server"
    client = fake_imap.instances[0]
    assert client.host == IMAP_HOST
    assert client.port == 993
    assert client.timeout == email_inbox.TIMEOUT
    assert client.logged_in == (USER, PASSWORD)
    # The inbox was opened read only, and the bodies were peeked at.
    assert client.readonly is True
    fetches = [call for call in client.calls if call[0] == "fetch"]
    assert fetches, "no message was read"
    for call in fetches:
        assert "BODY.PEEK" in call[2]
    # And nothing that changes a mailbox was ever said to the server.
    said = [call[0] for call in client.calls]
    for command in ("store", "delete", "expunge", "copy", "append", "close"):
        assert command not in said, f"the mailbox was told to {command}"


def test_the_limit_is_clamped(server, fake_imap):
    """The preview reads what it is asked for, and never more than 25."""
    _connect(server)
    status, data = _get(server, "/api/email/inbox?limit=1")
    assert status == 200, data
    assert len(data["messages"]) == 1
    assert data["counts"]["noise"] == 1

    status, data = _get(server, "/api/email/inbox?limit=2")
    assert status == 200, data
    assert len(data["messages"]) == 2

    # A limit that is not a number is the default, and the biggest one is
    # the cap: the preview never reads more than 25 messages.
    assert email_inbox.clamp_limit("many") == email_inbox.DEFAULT_LIMIT
    assert email_inbox.clamp_limit(None) == email_inbox.DEFAULT_LIMIT
    assert email_inbox.clamp_limit(0) == email_inbox.MIN_LIMIT
    assert email_inbox.clamp_limit(-3) == email_inbox.MIN_LIMIT
    assert email_inbox.clamp_limit(1000) == email_inbox.MAX_LIMIT
    assert email_inbox.clamp_limit(25) == email_inbox.MAX_LIMIT


def test_the_password_never_comes_back(server, fake_imap):
    """The answer of the inbox never carries the password of the account."""
    _connect(server)
    status, data = _get(server, "/api/email/inbox")
    assert status == 200, data
    assert PASSWORD not in json.dumps(data)


# ── the answers ───────────────────────────────────────────────────────────

def test_without_an_imap_account_the_answer_is_a_400(server, fake_imap):
    """Nothing to read: the answer says so, and it is a clean 400."""
    status, data = _get(server, "/api/email/inbox")
    assert status == 400, data
    assert data["ok"] is False
    assert data["error"] == "not_configured"
    assert fake_imap.instances == [], "the mail server was asked for nothing"


def test_the_account_is_ready_when_the_settings_are_there(server):
    """``is_configured`` says whether the inbox can be read at all."""
    assert email_inbox.is_configured() is False
    _connect(server)
    assert email_inbox.is_configured() is True


def test_without_a_password_the_answer_is_a_400(server, fake_imap):
    """An account without a password cannot be read."""
    _connect(server, password="")
    status, data = _get(server, "/api/email/inbox")
    assert status == 400, data
    assert data["ok"] is False
    assert data["error"] == "no_password"
    assert fake_imap.instances == []


def test_a_server_that_refuses_the_password_is_a_clean_answer(server, fake_imap):
    """A refused login is a clean answer, not a 500."""
    _connect(server)
    FakeIMAP.login_error = imaplib.IMAP4.error("AUTHENTICATIONFAILED")
    status, data = _get(server, "/api/email/inbox")
    assert status != 500, data
    assert status == 200, data
    assert data["ok"] is False
    assert data["error"] == "auth_failed"


def test_a_server_that_is_not_there_is_a_clean_answer(server, fake_imap):
    """A server that cannot be reached is a clean answer, not a 500."""
    _connect(server)
    FakeIMAP.connect_error = OSError("the name does not resolve")
    status, data = _get(server, "/api/email/inbox")
    assert status != 500, data
    assert status == 200, data
    assert data["ok"] is False
    assert data["error"] == "connection_failed"


def test_a_server_that_does_not_answer_in_time_is_a_clean_answer(server, fake_imap):
    """A server that does not answer in ten seconds is a clean answer."""
    _connect(server)
    FakeIMAP.connect_error = TimeoutError("the server did not answer")
    status, data = _get(server, "/api/email/inbox")
    assert status != 500, data
    assert status == 200, data
    assert data["ok"] is False
    assert data["error"] == "timeout"


def test_a_certificate_that_is_wrong_is_a_clean_answer(server, fake_imap):
    """A connection that cannot be encrypted is a clean answer."""
    import ssl

    _connect(server)
    FakeIMAP.connect_error = ssl.SSLError("the certificate is not valid")
    status, data = _get(server, "/api/email/inbox")
    assert status != 500, data
    assert status == 200, data
    assert data["ok"] is False
    assert data["error"] == "ssl_error"


def test_the_reading_never_raises(server, fake_imap):
    """The module answers, it does not raise: whatever the server says."""
    _connect(server)
    result = email_inbox.fetch_inbox(5)
    assert result["ok"] is True
    assert set(result["counts"]) == {"urgent", "client", "invoice", "noise"}


def test_the_shortcut_of_the_connector_reaches_the_preview():
    """``email_connector`` carries the helpers of the preview, resolved lazily.

    The shortcut is resolved the first time somebody asks for it, so the
    two modules do not import each other in a circle.
    """
    from ops_dashboard import email_connector

    assert email_connector.classify_email(
        "Invoice 2026-014", "billing@northwind.example", "") == "invoice"
    assert email_connector.decode_header_value("=?utf-8?Q?Factura?=") == "Factura"
    assert callable(email_connector.fetch_inbox)
    # A name that is not one of them is still a name that is not there.
    with pytest.raises(AttributeError):
        _missing = email_connector.a_name_that_is_not_there

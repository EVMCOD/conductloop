"""The read-only IMAP inbox preview: the newest messages, sorted into buckets.

Two workflows of the catalog need something the prompt cannot have: the
real messages of the owner. *Inbox Triage & Reply Drafts* has to sort the
messages that arrived, and *Invoice Extractor for Accounting* has to read
the invoices that arrive by mail. This module is that answer: it reads the
newest messages of the inbox and says, of every one of them, what it is.

Three rules are the whole point of the module:

* **It only reads.** The connection is opened with ``IMAP4_SSL`` and the
  inbox is opened with ``readonly=True`` — an ``EXAMINE``, not a
  ``SELECT`` — and the bodies are fetched with ``BODY.PEEK``: the
  ``\\Seen`` flag of a message is never set, nothing is ever marked as
  deleted and nothing is ever expunged. The mailbox of the owner comes
  out of here exactly as it went in. Only ``LOGIN``, ``EXAMINE``,
  ``SEARCH``, ``FETCH`` and ``LOGOUT`` are ever said to the server.
* **The classification is deterministic.** ``classify_email(subject,
  sender, snippet)`` reads the words of a message and the address of the
  sender and answers one of four things: ``urgent``, ``client``,
  ``invoice`` or ``noise``. The same words always give the same bucket:
  there is no model, no guess and no randomness in it, and the same
  message is in the same bucket tomorrow.
* **It never crashes.** A server that does not answer, a certificate that
  is wrong, a password that was refused, a timeout: all of them come back
  as ``{"ok": false, "error": ...}``, never as an exception. A mailbox
  that cannot be read is an answer, not a bug of the app.

The password of the account is read from the secrets store (the keychain
of the machine) through the helpers of ``email_connector`` and it never
leaves this module: it is not in the answer of the API, not in a log and
not in an error message.
"""
from __future__ import annotations

import email
import email.header
import email.utils
import imaplib
import logging
import ssl
import unicodedata
from email.message import Message
from html.parser import HTMLParser

from . import email_connector

log = logging.getLogger("conductloop.email")

# How many messages the preview shows by default, and the most it ever
# shows: a preview of the inbox, not a copy of it.
DEFAULT_LIMIT = 10
MAX_LIMIT = 25
MIN_LIMIT = 1

# How long the app waits for the mail server. A short one: the page is
# waiting, and a server that does not answer in ten seconds is not going to.
TIMEOUT = 10.0

# The most of a message that is kept: a few lines, enough to tell what the
# message is about and nothing more.
SNIPPET_MAX = 240

# The four buckets of the triage.
URGENT = "urgent"
CLIENT = "client"
INVOICE = "invoice"
NOISE = "noise"
CATEGORIES: tuple[str, ...] = (URGENT, CLIENT, INVOICE, NOISE)

# The codes of the answers that say the account is not ready to be read:
# the route turns them into a 400, because the owner has to fix them.
CONFIG_CODES: tuple[str, ...] = ("not_configured", "no_password")

# The words that say a message waits for an answer today. They are read in
# the subject first and in the body after it.
URGENT_MARKERS: tuple[str, ...] = (
    "urgent", "asap", "immediately", "action required", "response required",
    "reply required", "reply needed", "needs your reply", "overdue",
    "past due", "deadline", "expires today", "final notice", "last chance",
    "escalation", "escalated", "critical", "please respond", "act now",
    "time sensitive", "urgente", "requiere respuesta", "respuesta urgente",
    "fecha limite", "plazo", "vencimiento", "cobranza", "prioridad",
)

# The words that say the message is about money: an invoice, a receipt, a
# payment that is due.
INVOICE_MARKERS: tuple[str, ...] = (
    "invoice", "factura", "facture", "receipt", "recibo", "billing", "bill",
    "amount due", "payment due", "due date", "statement of account",
    "purchase order", "proforma", "credit note", "remittance", "facturacion",
)

# The words that say the message is about the work: a proposal, a contract,
# a renewal, a meeting.
CLIENT_MARKERS: tuple[str, ...] = (
    "proposal", "quote", "contract", "renewal", "renew", "onboarding",
    "kick-off", "kickoff", "demo", "meeting", "schedule", "availability",
    "feedback", "milestone", "deliverable", "statement of work", "estimate",
    "budget", "scope", "client", "customer", "propuesta", "contrato",
    "renovacion", "reunion", "cita", "presupuesto",
)

# The words that say the message is not business: the newsletters, the
# notifications and the promotions.
NOISE_MARKERS: tuple[str, ...] = (
    "newsletter", "unsubscribe", "no-reply", "noreply", "do-not-reply",
    "do not reply", "mailer-daemon", "postmaster", "automated message",
    "webinar", "black friday", "cyber monday", "% off", "discount code",
    "promo code", "limited time offer", "giveaway", "survey", "digest",
    "job alert", "recruiter", "your application", "order confirmation",
    "tracking number", "password reset", "two-factor", "2fa",
    "security alert", "marketing", "coupon", "sale ends",
)

# The mailboxes of a billing department: the address says what the message
# is about, even when the subject says nothing.
SENDER_INVOICE_MARKERS: tuple[str, ...] = (
    "invoice", "factura", "billing", "facturacion", "accounting",
)

# The personal mailboxes: a message from one of them is not a message of a
# company, so it is not a client either.
FREE_MAIL_DOMAINS: frozenset[str] = frozenset({
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.uk", "hotmail.com",
    "hotmail.co.uk", "outlook.com", "live.com", "msn.com", "icloud.com",
    "me.com", "mac.com", "aol.com", "proton.me", "protonmail.com",
    "mail.com", "gmx.com", "gmx.de", "mail.ru", "yandex.ru", "yandex.com",
    "zoho.com", "fastmail.com", "hey.com", "web.de", "t-online.de",
})


# ── the small helpers ─────────────────────────────────────────────────────

def _text(value: object) -> str:
    """A field as text: never None, never a dict."""
    if value is None:
        return ""
    if isinstance(value, (str, int, float)):
        return str(value)
    return ""


def _as_int(value: object) -> int | None:
    """A field as a number, or None when it is not one."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _fold(value: object) -> str:
    """The text of a field, in lowercase and without the accents.

    The words of the markers are written without accents, so "fecha limite"
    finds "fecha límite" too.
    """
    decomposed = unicodedata.normalize("NFKD", _text(value).lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _has(text: str, markers: tuple[str, ...]) -> bool:
    """Does the text say one of the words?"""
    return any(marker in text for marker in markers)


def _sender_parts(sender: object) -> tuple[str, str]:
    """The address of the sender: the name before the ``@`` and the domain.

    ``email.utils.parseaddr`` is what knows the shapes of an address:
    ``Name <name@example.com>``, ``"Name" <name@example.com>`` and
    ``name@example.com`` all end up with the same two pieces.
    """
    text = _text(sender)
    if not text:
        return "", ""
    try:
        _name, address = email.utils.parseaddr(text)
    except Exception:
        address = text.strip()
    address = address.strip()
    if "@" not in address:
        return "", ""
    local, _at, domain = address.rpartition("@")
    return local.strip().lower(), domain.strip().lower().rstrip(".")


# ── the headers ───────────────────────────────────────────────────────────

def decode_header_value(raw: object) -> str:
    """A header as plain text: the words of RFC 2047 are decoded.

    A subject that arrives as ``=?utf-8?B?...?=`` arrives here as the
    words it carries. A charset that is unknown, or bytes that are not
    valid in the charset they claim, are replaced instead of raising: a
    header that cannot be read is still a header.
    """
    if raw is None:
        return ""
    if isinstance(raw, (bytes, bytearray)):
        text = bytes(raw).decode("utf-8", "replace")
    else:
        text = str(raw)
    if not text.strip():
        return ""
    try:
        parts = email.header.decode_header(text)
    except Exception:
        return " ".join(text.split())
    chunks: list[str] = []
    for value, charset in parts:
        if isinstance(value, (bytes, bytearray)):
            try:
                chunks.append(bytes(value).decode(charset or "utf-8", "replace"))
            except (LookupError, UnicodeDecodeError):
                chunks.append(bytes(value).decode("utf-8", "replace"))
        else:
            chunks.append(str(value))
    return "".join(chunks).strip()


def _date_text(raw: object) -> str:
    """The date of a message, as it can be read (ISO), or an empty string."""
    text = _text(raw).strip()
    if not text:
        return ""
    try:
        moment = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return ""
    if moment is None:
        return ""
    try:
        return moment.isoformat()
    except Exception:
        return ""


# ── the body of a message ─────────────────────────────────────────────────

class _TextOnly(HTMLParser):
    """The words of an HTML body: the tags are dropped, the text is kept."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._hidden = 0

    def handle_starttag(self, tag, attrs) -> None:
        if str(tag).lower() in ("script", "style"):
            self._hidden += 1

    def handle_endtag(self, tag) -> None:
        if str(tag).lower() in ("script", "style") and self._hidden:
            self._hidden -= 1

    def handle_data(self, data) -> None:
        if not self._hidden:
            self.parts.append(data)

    def text(self) -> str:
        """Everything the parser read, as one line."""
        return " ".join(self.parts)


def _strip_html(text: str) -> str:
    """The words of an HTML body, without the tags."""
    parser = _TextOnly()
    try:
        parser.feed(text)
        parser.close()
    except Exception:
        return " ".join(str(text or "").split())
    return parser.text()


def _part_text(part: Message) -> str:
    """The text of one part of a message, decoded."""
    payload = part.get_payload(decode=True)
    if not isinstance(payload, (bytes, bytearray)):
        raw = part.get_payload()
        return raw if isinstance(raw, str) else ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return bytes(payload).decode(charset, "replace")
    except (LookupError, UnicodeDecodeError):
        return bytes(payload).decode("utf-8", "replace")


def _message_text(message: Message) -> str:
    """The readable text of a message.

    The first plain part of a message that has parts, the body when it is
    a plain one, the words of the HTML when there is nothing else. A
    message that is neither (an attachment, an invitation) has no text:
    an empty snippet, never an error.
    """
    if not message.is_multipart():
        kind = message.get_content_type()
        if kind == "text/html":
            return _strip_html(_part_text(message))
        if not kind.startswith("text/"):
            # A message that is not text (a PDF sent alone, an image) has
            # no words to show: its bytes are not words, and reading them
            # as text would put binary rubbish in the snippet of the
            # triage.
            return ""
        return _part_text(message)
    plain = ""
    html = ""
    for part in message.walk():
        kind = part.get_content_type()
        if kind == "text/plain" and not plain:
            plain = _part_text(part)
        elif kind == "text/html" and not html:
            html = _part_text(part)
        if plain:
            break
    if plain:
        return plain
    if html:
        return _strip_html(html)
    return ""


def _snippet(text: str) -> str:
    """The text of a message in one line, and at most ``SNIPPET_MAX`` characters."""
    collapsed = " ".join(str(text or "").split())
    if len(collapsed) <= SNIPPET_MAX:
        return collapsed
    return collapsed[: SNIPPET_MAX - 1].rstrip() + "…"


# ── the classification ────────────────────────────────────────────────────

def classify_email(subject: object, sender: object, snippet: object) -> str:
    """What a message is: ``urgent``, ``client``, ``invoice`` or ``noise``.

    The words are read in a fixed order, so the same message is always in
    the same bucket:

    1. **urgent** — the subject or the body says the message waits for an
       answer today (a deadline, a refusal, a reminder);
    2. **invoice** — the message talks about an invoice, a receipt or a
       payment, or it comes from the mailbox of a billing department;
    3. **client** — the message talks about the work (a proposal, a
       contract, a renewal, a meeting), or it comes from the address of a
       company rather than of a personal mailbox;
    4. **noise** — everything else: the newsletters, the notifications,
       the promotions and the messages of a friend.

    The subject is read before the body: a marketing mail that ends with
    "unsubscribe" is still a mail of a company, and the words of its
    subject are the ones that count.
    """
    subject_text = _fold(subject)
    body_text = _fold(snippet)
    local_part, domain = _sender_parts(sender)

    if _has(subject_text, URGENT_MARKERS) or _has(body_text, URGENT_MARKERS):
        return URGENT
    if (_has(subject_text, INVOICE_MARKERS) or _has(body_text, INVOICE_MARKERS)
            or _has(local_part, SENDER_INVOICE_MARKERS)):
        return INVOICE
    if _has(subject_text, CLIENT_MARKERS):
        return CLIENT
    if _has(body_text, CLIENT_MARKERS) and not _has(subject_text, NOISE_MARKERS):
        return CLIENT
    if (_has(subject_text, NOISE_MARKERS) or _has(body_text, NOISE_MARKERS)
            or _has(local_part, NOISE_MARKERS)):
        return NOISE
    if domain and "." in domain and domain not in FREE_MAIL_DOMAINS:
        return CLIENT
    return NOISE


def count_by_category(messages: list[dict]) -> dict:
    """How many messages there are in every bucket."""
    counts = {category: 0 for category in CATEGORIES}
    for message in messages:
        category = str(message.get("category") or "")
        if category in counts:
            counts[category] += 1
    return counts


# ── the settings of the account ───────────────────────────────────────────

def imap_settings() -> dict:
    """The IMAP settings of the account: host, port, user and password.

    The password comes from the secrets store and never leaves this
    function: it is not in the answer of the API and not in a log.
    """
    config = email_connector.get_config()
    return {
        "host": str(config.get("imap_host") or ""),
        "port": int(config.get("imap_port") or email_connector.DEFAULT_IMAP_PORT),
        "username": str(config.get("username") or ""),
        "password": email_connector.get_password() or "",
    }


def is_configured() -> bool:
    """Is the IMAP account ready to be read?"""
    settings = imap_settings()
    return bool(settings["host"] and settings["username"] and settings["password"])


def clamp_limit(value: object) -> int:
    """The number of messages to read: between 1 and 25.

    A number that is not one is the default; a number that is too big or
    too small is brought back into the range. The preview never reads more
    than 25 messages, whatever the caller asks for.
    """
    number = _as_int(value)
    if number is None:
        return DEFAULT_LIMIT
    return max(MIN_LIMIT, min(MAX_LIMIT, number))


# ── the reading of the mailbox ────────────────────────────────────────────

def _logout(client) -> None:
    """Close the connection, whatever happened.

    Only a logout: the inbox was opened read only and nothing in it was
    ever changed, so there is nothing to close but the connection.
    """
    if client is None:
        return
    try:
        client.logout()
    except Exception:
        try:
            client.shutdown()
        except Exception:
            pass


def _read_message(client, number: bytes) -> dict | None:
    """One message of the inbox: the headers and a snippet of the body.

    The body is fetched with ``BODY.PEEK``: the message is read without
    the ``\\Seen`` flag being set on it, so the mailbox of the owner is
    exactly as it was before the preview.
    """
    status, payload = client.fetch(number, "(BODY.PEEK[])")
    if status != "OK" or not payload:
        return None
    raw = b""
    for part in payload:
        if isinstance(part, tuple) and len(part) > 1 and isinstance(part[1], (bytes, bytearray)):
            raw = bytes(part[1])
            break
    if not raw:
        return None
    try:
        message = email.message_from_bytes(raw)
    except Exception:
        return None
    subject = decode_header_value(message.get("Subject"))
    sender = decode_header_value(message.get("From"))
    snippet = _snippet(_message_text(message))
    return {
        "id": number.decode("ascii", "replace") if isinstance(number, (bytes, bytearray)) else str(number),
        "subject": subject,
        "from": sender,
        "sender": email.utils.parseaddr(sender)[1],
        "date": _date_text(message.get("Date")),
        "snippet": snippet,
        "category": classify_email(subject, sender, snippet),
    }


def _fail(code: str, message: str) -> dict:
    """The answer of a mailbox that could not be read.

    The reason goes to the log of the app as well: the person who reads
    the log sees why the preview was empty. The password of the account is
    never in it.
    """
    log.warning("the inbox could not be read: %s (%s)", message, code)
    return {"ok": False, "error": code, "message": message}


def _read_inbox(client, settings: dict, count: int) -> dict:
    """The newest messages of the inbox, with the connection already open."""
    try:
        client.login(settings["username"], settings["password"])
    except imaplib.IMAP4.error as exc:
        text = str(exc).upper()
        if "AUTHENTICATIONFAILED" in text or "LOGIN" in text:
            return _fail("auth_failed", "the server refused the user name or the password")
        return _fail("imap_error", f"the server refused the login: {exc}")
    except TimeoutError:
        return _fail("timeout", "the mail server did not answer in time")
    except OSError as exc:
        return _fail("connection_failed", f"the mail server could not be reached: {exc}")
    try:
        # EXAMINE, not SELECT: the inbox is opened read only, so nothing in
        # it can be changed, not even the flag of a message that was read.
        status, _data = client.select("INBOX", readonly=True)
        if status != "OK":
            return _fail("imap_error", "the inbox could not be opened")
        status, data = client.search(None, "ALL")
        if status != "OK":
            return _fail("imap_error", "the inbox could not be searched")
        numbers = data[0].split() if data and data[0] else []
        messages: list[dict] = []
        for number in reversed(numbers[-count:]):
            message = _read_message(client, number)
            if message:
                messages.append(message)
    except imaplib.IMAP4.error as exc:
        return _fail("imap_error", f"the mail server refused: {exc}")
    except TimeoutError:
        return _fail("timeout", "the mail server did not answer in time")
    except OSError as exc:
        return _fail("connection_failed", f"the mail server could not be reached: {exc}")
    return {"ok": True, "messages": messages, "counts": count_by_category(messages)}


def fetch_inbox(limit: object = DEFAULT_LIMIT) -> dict:
    """The newest messages of the inbox, read only.

    The answer is ``{"ok": True, "messages": [...], "counts": {...}}`` when
    the mailbox was read, and ``{"ok": False, "error": ..., "message": ...}``
    when it was not. It never raises: a mailbox that cannot be read is an
    answer, not a crash.
    """
    settings = imap_settings()
    if not settings["host"]:
        return _fail("not_configured", "there is no IMAP host saved yet")
    if not settings["username"]:
        return _fail("not_configured", "there is no user name saved yet")
    if not settings["password"]:
        return _fail("no_password", "there is no password saved for the email account")
    count = clamp_limit(limit)
    try:
        client = imaplib.IMAP4_SSL(settings["host"], settings["port"], timeout=TIMEOUT)
    except TimeoutError:
        return _fail("timeout", "the mail server did not answer in time")
    except ssl.SSLError:
        return _fail("ssl_error", "the encrypted connection to the mail server failed")
    except imaplib.IMAP4.error as exc:
        return _fail("imap_error", f"the mail server refused the connection: {exc}")
    except OSError as exc:
        return _fail("connection_failed", f"the mail server could not be reached: {exc}")
    try:
        return _read_inbox(client, settings, count)
    finally:
        _logout(client)

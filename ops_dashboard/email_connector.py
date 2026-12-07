"""The email connector: the account of the owner and the sending of the drafts.

The app can send an email from this machine. The owner connects their own
account (SMTP to send, IMAP to read), tests the connection from the page, and
sends the draft of a lead that was approved — one click, from /leads.

Three rules, and they are the whole point of the module:

* **The password never comes back.** It is written to the secrets store (the
  OS keychain, or a 0600 file where there is no keychain) and the answers of
  the API only say ``has_password: true``. Not the password, not a part of
  it, not in a GET and not in an error message.
* **Nothing goes out without a draft.** A lead is sent only when it has an
  address, a subject and a body: the three things a message needs. A lead
  that was captured but never written is refused, not sent empty.
* **The day has a limit.** The owner says how many messages may go out in a
  day (20 by default). What was sent today is counted in the database, and
  the day after, the counter starts again at zero.

Everything else is local: the settings live in the local database, the
password in the local secrets store, and the only thing that leaves the
machine is the message the owner asked for.
"""
from __future__ import annotations

import logging
import smtplib
import sqlite3
import threading
import time
from email.message import EmailMessage
from email.utils import formataddr

from . import secrets_store

log = logging.getLogger("conductloop.email")

# The default of the daily limit: a small number, on purpose. The owner
# raises it when they need to, and it is the owner's own number.
DEFAULT_DAILY_LIMIT = 20
# The biggest daily limit the app accepts: a day of a thousand messages is a
# mailing list, and this is a prospect list.
MAX_DAILY_LIMIT = 500
DEFAULT_SMTP_PORT = 587
DEFAULT_IMAP_PORT = 993
# The port that means "the connection is already encrypted" (SMTPS).
SSL_PORT = 465
# How long the app waits for the mail server. A short one: the page is
# waiting, and a server that does not answer in ten seconds is not going to.
TIMEOUT = 10.0
# The name of the secret in the secrets store. The value is the password
# (an app password, usually); the name says nothing about it.
SECRET_NAME = "email-smtp-password"

# One message at a time: the daily limit is checked and the message is sent
# under the same lock, so two clicks at the same time cannot both slip past
# the limit.
_send_lock = threading.Lock()


def __getattr__(name: str):
    """The preview of the inbox is a module of its own; these are its helpers.

    ``email_inbox`` reads the settings of this module, so the shortcut
    cannot be a plain import at the top: that would be a circle. It is
    resolved the first time somebody asks for it.
    """
    if name in ("classify_email", "decode_header_value", "fetch_inbox"):
        from . import email_inbox

        return getattr(email_inbox, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class EmailError(RuntimeError):
    """A problem with the account, the message or the daily limit.

    ``code`` is what the API answers (``missing_email``, ``daily_limit_reached``
    …), ``message`` is what the person reads, and ``status`` is the HTTP
    status of the answer (400 for what the owner must fix, 404 for a lead
    that is not there, 429 for the limit, 502 for a server that refused).
    """

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


# ── the settings in the database ──────────────────────────────────────────

def _conn():
    """The connection context manager of ``db.py``.

    Imported lazily, on purpose: ``db.py`` re-exports the helpers of the
    other db modules, so a module-level import here would be circular.
    """
    from ops_dashboard import db as _dbmod

    return _dbmod.db()


def _text(value: object) -> str:
    """A field of the request as text: never None, never a dict."""
    if value is None:
        return ""
    if isinstance(value, (str, int, float)):
        return str(value)
    return ""


def _as_int(value: object) -> int | None:
    """A field of the request as a number, or None when it is not one.

    A bool is not a number here (``True`` is not a limit of one message),
    and a string that is not a number is not one either.
    """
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


def _safe_int(value: object, default: int) -> int:
    """A field of the request as a number, or the default when it is not one."""
    number = _as_int(value)
    return default if number is None else number


def get_config() -> dict:
    """The settings of the account, with the defaults of an empty account.

    Never carries the password: that lives in the secrets store and only
    this module reads it.
    """
    with _conn() as conn:
        try:
            row = conn.execute("SELECT * FROM email_settings WHERE id = 1").fetchone()
        except Exception:
            row = None
    data = dict(row) if row else {}
    return {
        "smtp_host": str(data.get("smtp_host") or ""),
        "smtp_port": _safe_int(data.get("smtp_port"), DEFAULT_SMTP_PORT),
        "imap_host": str(data.get("imap_host") or ""),
        "imap_port": _safe_int(data.get("imap_port"), DEFAULT_IMAP_PORT),
        "username": str(data.get("username") or ""),
        "from_name": str(data.get("from_name") or ""),
        "daily_limit": _safe_int(data.get("daily_limit"), DEFAULT_DAILY_LIMIT),
    }


def save_config(values: dict) -> dict:
    """Save the settings of the account and return them.

    Every field is checked before anything is written: a bad host or a limit
    that is not a number is refused with an ``EmailError`` (a 400), and the
    settings that were there stay as they were.
    """
    smtp_host = _host(_text(values.get("smtp_host")), "smtp_host")
    smtp_port = _port(values.get("smtp_port", DEFAULT_SMTP_PORT), "smtp_port")
    imap_host = _host(_text(values.get("imap_host")), "imap_host", required=False)
    imap_port = _port(values.get("imap_port", DEFAULT_IMAP_PORT), "imap_port")
    username = _username(_text(values.get("username")))
    from_name = _one_line(_text(values.get("from_name")))[:120]
    daily_limit = _limit(values.get("daily_limit", DEFAULT_DAILY_LIMIT))

    with _conn() as conn:
        try:
            conn.execute(
                "INSERT OR REPLACE INTO email_settings "
                "(id, smtp_host, smtp_port, imap_host, imap_port, username, from_name, "
                "daily_limit, updated_at) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)",
                (smtp_host, smtp_port, imap_host, imap_port, username, from_name,
                 daily_limit, int(time.time())),
            )
        except sqlite3.Error as e:
            raise EmailError("could_not_save",
                             f"the settings could not be saved: {e}", 500) from None
    return get_config()


# ── the checks of the fields ──────────────────────────────────────────────

def _one_line(value: str) -> str:
    """A field without the line breaks: a header is one line, always."""
    return value.replace("\r", " ").replace("\n", " ").strip()


def _host(value: str, field: str, *, required: bool = True) -> str:
    """A host name, or the error that says it is not one."""
    host = _one_line(value)
    if not host:
        if required:
            raise EmailError(f"{field}_required", f"the {field} is required")
        return ""
    if any(ch.isspace() for ch in host) or any(ch in host for ch in "/@?#"):
        raise EmailError(f"bad_{field}", f"the {field} is not a host name")
    return host


def _port(value: object, field: str) -> int:
    """A port number, or the error that says it is not one."""
    port = _as_int(value)
    if port is None:
        raise EmailError(f"bad_{field}", f"the {field} must be a number")
    if port < 1 or port > 65535:
        raise EmailError(f"bad_{field}", f"the {field} must be between 1 and 65535")
    return port


def _username(value: str) -> str:
    """The user of the account: an address, without spaces."""
    user = _one_line(value)
    if not user:
        raise EmailError("username_required", "the user name is required")
    if any(ch.isspace() for ch in user):
        raise EmailError("bad_username", "the user name cannot have spaces")
    return user


def _limit(value: object) -> int:
    """The daily limit: a number of messages, between 1 and the maximum."""
    limit = _as_int(value)
    if limit is None:
        raise EmailError("bad_daily_limit", "the daily limit must be a number")
    if limit < 1 or limit > MAX_DAILY_LIMIT:
        raise EmailError("bad_daily_limit",
                         f"the daily limit must be between 1 and {MAX_DAILY_LIMIT}")
    return limit


# ── the password (the secrets store) ──────────────────────────────────────

def set_password(password: str) -> None:
    """Save the password of the account in the secrets store.

    The value never goes into the database and never comes back: the page
    only learns whether there is one.
    """
    value = password or ""
    if not value:
        delete_password()
        return
    secrets_store.set_secret(SECRET_NAME, value)


def get_password() -> str | None:
    """The password of the account, or None when there is none."""
    try:
        return secrets_store.get_secret(SECRET_NAME)
    except Exception:
        return None


def has_password() -> bool:
    """Is there a password saved? (The answer never carries the password.)"""
    return bool(get_password())


def delete_password() -> None:
    """Take the password out of the secrets store."""
    try:
        secrets_store.delete_secret(SECRET_NAME)
    except Exception:
        pass


# ── the count of the day ──────────────────────────────────────────────────

def _today() -> str:
    """The day of the machine, as the counter keeps it (``YYYY-MM-DD``)."""
    return time.strftime("%Y-%m-%d", time.localtime())


def sent_today() -> int:
    """How many messages went out today."""
    with _conn() as conn:
        try:
            row = conn.execute("SELECT COUNT(*) AS c FROM email_sends WHERE day = ?",
                               (_today(),)).fetchone()
        except Exception:
            row = None
    return int(row["c"]) if row else 0


def record_send(lead_id: int) -> None:
    """Note that a message went out today."""
    with _conn() as conn:
        conn.execute("INSERT INTO email_sends (day, lead_id, sent_at) VALUES (?, ?, ?)",
                     (_today(), int(lead_id), int(time.time())))


def remaining_today() -> int:
    """How many messages may still go out today."""
    config = get_config()
    return max(0, int(config["daily_limit"]) - sent_today())


# ── the connection to the mail server ─────────────────────────────────────

def _uses_ssl(port: int) -> bool:
    """Is the port the one of an encrypted connection from the start?"""
    return int(port) == SSL_PORT


def _connect(host: str, port: int, *, timeout: float = TIMEOUT):
    """Open the connection to the mail server.

    Port 465 is an encrypted connection from the first byte (``SMTP_SSL``).
    Any other port is a plain connection that is upgraded with STARTTLS when
    the server offers it — which is what a server that does not offer it (a
    relay inside the house) needs. The upgrade is best effort on purpose:
    a server that refuses it is still a server, and the login below says
    what is wrong when it is not.
    """
    if _uses_ssl(port):
        return smtplib.SMTP_SSL(host, int(port), timeout=timeout)
    client = smtplib.SMTP(host, int(port), timeout=timeout)
    try:
        client.ehlo()
        if client.has_extn("starttls"):
            client.starttls()
            client.ehlo()
    except Exception as e:  # a server that does not speak EHLO is still a server
        log.debug("the mail server did not take the encryption: %s", type(e).__name__)
    return client


def _close(client) -> None:
    """Close the connection, whatever happened."""
    if client is None:
        return
    try:
        client.quit()
    except Exception:
        try:
            client.close()
        except Exception:
            pass


def _login(client, username: str, password: str) -> None:
    """Log in, and say what the server refused."""
    try:
        client.login(username, password)
    except smtplib.SMTPAuthenticationError:
        raise EmailError("auth_failed",
                         "the server refused the user name or the password", 502) from None
    except smtplib.SMTPException as e:
        raise EmailError("smtp_error", f"the server refused the connection: {e}", 502) from None


def test_connection() -> dict:
    """Try to log in to the mail server.

    Answers ``ok: True, error: None`` and a message when the server let us
    in, and ``ok: False`` with the code of the problem and a message when it
    did not. The message is what the person reads; the code is what a
    program reads.
    """
    config = get_config()
    if not config["smtp_host"]:
        return {"ok": False, "error": "not_configured",
                "message": "there is no SMTP host saved yet"}
    if not config["username"]:
        return {"ok": False, "error": "not_configured",
                "message": "there is no user name saved yet"}
    password = get_password()
    if not password:
        return {"ok": False, "error": "no_password",
                "message": "there is no password saved yet"}
    client = None
    try:
        client = _connect(config["smtp_host"], config["smtp_port"])
        _login(client, config["username"], password)
        return {"ok": True, "error": None,
                "message": f"the connection to {config['smtp_host']} works"}
    except EmailError as e:
        return {"ok": False, "error": e.code, "message": e.message}
    except TimeoutError:
        return {"ok": False, "error": "timeout",
                "message": "the mail server did not answer in time"}
    except OSError as e:
        return {"ok": False, "error": "connection_failed",
                "message": f"the mail server could not be reached: {e}"}
    except Exception:
        return {"ok": False, "error": "connection_failed",
                "message": "the mail server could not be reached"}
    finally:
        _close(client)


# ── sending the draft of a lead ───────────────────────────────────────────

def _build_message(config: dict, lead: dict) -> EmailMessage:
    """The message of a lead: the draft, with the account of the owner."""
    message = EmailMessage()
    sender = config["username"]
    name = _one_line(str(config.get("from_name") or ""))
    message["From"] = formataddr((name, sender)) if name else sender
    message["To"] = _one_line(str(lead.get("email") or ""))
    message["Subject"] = _one_line(str(lead.get("draft_subject") or ""))
    message.set_content(str(lead.get("draft_body") or ""))
    return message


def send_lead(lead_id: int) -> dict:
    """Send the draft of a lead and move it to "sent".

    The lead has to exist and to have an address, a subject and a body; the
    day has to have room left; and the message has to go out before the lead
    is marked. Anything that goes wrong raises an ``EmailError``, and the
    lead stays as it was: a message that did not leave is not a sent one.
    """
    from . import db_leads

    lid = int(lead_id)
    lead = db_leads.get_lead(lid)
    if not lead:
        raise EmailError("not_found", "no such lead", 404)
    if not _one_line(str(lead.get("email") or "")):
        raise EmailError("missing_email", "the lead has no email address", 400)
    if not _one_line(str(lead.get("draft_subject") or "")):
        raise EmailError("missing_subject", "the lead has no draft subject", 400)
    if not str(lead.get("draft_body") or "").strip():
        raise EmailError("missing_body", "the lead has no draft body", 400)

    config = get_config()
    if not config["smtp_host"] or not config["username"]:
        raise EmailError("not_configured", "the email account is not connected yet", 400)
    password = get_password()
    if not password:
        raise EmailError("no_password", "there is no password saved for the email account", 400)

    with _send_lock:
        limit = int(config["daily_limit"])
        if sent_today() >= limit:
            raise EmailError("daily_limit_reached",
                             f"the daily limit of {limit} messages was reached today", 429)
        message = _build_message(config, lead)
        client = None
        try:
            client = _connect(config["smtp_host"], config["smtp_port"])
            _login(client, config["username"], password)
            client.send_message(message)
        except EmailError:
            raise
        except smtplib.SMTPException as e:
            raise EmailError("smtp_error", f"the server refused the message: {e}", 502) from None
        except TimeoutError:
            raise EmailError("timeout", "the mail server did not answer in time", 502) from None
        except OSError as e:
            raise EmailError("connection_failed",
                             f"the mail server could not be reached: {e}", 502) from None
        finally:
            _close(client)
        # The message is out: count it and move the lead along.
        record_send(lid)
        db_leads.update_lead(lid, status="sent")

    return {
        "ok": True,
        "lead": db_leads.get_lead(lid),
        "sent_today": sent_today(),
        "daily_limit": int(config["daily_limit"]),
    }

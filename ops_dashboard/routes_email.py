"""The email connector: the account of the owner and the sending of the drafts.

The API:

* ``GET  /api/email/config``    — the settings (never the password), the
  count of what was sent today and the daily limit;
* ``POST /api/email/config``    — save the settings (and the password, when
  the form carries one);
* ``POST /api/email/test``      — try to log in to the mail server;
* ``GET  /api/email/inbox``     — the newest messages of the inbox, read
  only, sorted into the buckets of the triage;
* ``POST /api/leads/<id>/send`` — send the draft of a lead.

Local only, like the rest of the local data: the account of the owner and
the messages of the pipeline are nobody else's business. A remote request
gets 403 ``{"ok": false, "error": "local_only"}``.

The password never travels: it goes to the secrets store (the OS keychain)
and the answers only say whether there is one.
"""
from __future__ import annotations

import functools
from collections.abc import Callable

from . import email_connector, email_inbox
from .email_connector import EmailError
from .routes_leads import _lead_id
from .routes_learning import _answer_every_method, _body, _err, _int_arg, _qs, _send_json
from .routing import router


def _local_only(fn: Callable) -> Callable:
    """The gate of the local pages: only this machine sends the mail."""

    @functools.wraps(fn)
    def wrapper(handler, **kwargs) -> None:
        if not handler._is_local():
            _err(handler, 403, "local_only", "the email account is only available on this Mac")
            return
        fn(handler, **kwargs)

    return wrapper


def _text(value: object) -> str:
    """A field of the request as text: never None, never a dict."""
    if value is None:
        return ""
    if isinstance(value, (str, int, float)):
        return str(value)
    return ""


class _BadSetting(ValueError):
    """A field of the settings that is not what it has to be.

    ``code`` is what the API answers (``bad_smtp_port``, ``bad_password``…)
    and ``message`` is what the person reads. The value the client sent is
    never in the message: a secret does not travel in an error.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _check_settings(data: dict) -> None:
    """The fields of the settings, checked before anything is written.

    Every field of the body is checked against what it is:

    * a host, a user name and a name are text — a number, a boolean or an
      object is refused (``bad_smtp_host``, ``bad_imap_host``,
      ``bad_username``, ``bad_from_name``): ``true`` is not a mail server;
    * a port and the daily limit are numbers — and numbers, not texts: a
      port of ``"587"`` is not the port 587, and a port of 587.5 is not a
      port at all (``bad_smtp_port``, ``bad_imap_port``,
      ``bad_daily_limit``);
    * the password is text (``bad_password``): it goes to the secrets store
      as it is, or it is not a password at all.

    A field that is not there is left to the defaults of the connector. The
    refusal is a 400 of the route, with its code — never a 500 of the
    server, and never a setting that is quietly changed.
    """
    for name in ("smtp_host", "imap_host", "username", "from_name"):
        value = data.get(name)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, str):
            raise _BadSetting(f"bad_{name}", f"the {name} must be text")
    for name in ("smtp_port", "imap_port"):
        value = data.get(name)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int):
            raise _BadSetting(f"bad_{name}", f"the {name} must be a number")
    limit = data.get("daily_limit")
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int)):
        raise _BadSetting("bad_daily_limit", "the daily limit must be a number")
    password = data.get("password")
    if password is not None and not isinstance(password, str):
        raise _BadSetting("bad_password", "the password must be text")


def _config_answer(config: dict) -> dict:
    """The answer of the settings: the settings, the count and the limit.

    The password is not in it, and never will be: the page only learns
    whether one is saved. The settings are there twice on purpose — flat for
    the page, grouped for anything that reads the answer as a whole.
    """
    return {
        **config,
        "config": config,
        "has_password": email_connector.has_password(),
        "sent_today": email_connector.sent_today(),
        "daily_limit": int(config.get("daily_limit") or email_connector.DEFAULT_DAILY_LIMIT),
    }


# ── the settings of the account ───────────────────────────────────────────

@router.get("/api/email/config")
@_local_only
def email_config(handler) -> None:
    """GET /api/email/config — the settings of the account, and the count.

    The password is never in the answer: only ``has_password`` says whether
    one is saved.
    """
    _send_json(handler, 200, {"ok": True, **_config_answer(email_connector.get_config())})


@router.post("/api/email/config")
@_local_only
def email_config_save(handler) -> None:
    """POST /api/email/config — save the settings of the account.

    The host, the port, the user and the daily limit are checked before
    anything is written: a field that is not valid is a 400 and the
    settings that were there stay as they were. The password, when the form
    carries one, goes to the secrets store and is not kept in the database.

    The shape of every field is checked here too (see
    :func:`_check_settings`): a port that is a text, a host that is a
    boolean, a password that is an object are 400s with their code, not
    settings that are quietly changed into something else.

    The password never comes back, not even in the answer of a refusal:
    the messages of the errors name the field and never its value.
    """
    data = _body(handler)
    if data is None:
        return
    try:
        _check_settings(data)
    except _BadSetting as e:
        _err(handler, 400, e.code, e.message)
        return
    try:
        config = email_connector.save_config(data)
    except EmailError as e:
        _err(handler, e.status, e.code, e.message)
        return
    password = _text(data.get("password"))
    if password.strip():
        try:
            email_connector.set_password(password)
        except Exception:
            # The settings are saved; the password is not. Say which one it
            # was, so the person does not think it is all there.
            _err(handler, 500, "could_not_store", "the password could not be saved")
            return
    _send_json(handler, 200, {"ok": True, **_config_answer(config)})


@router.post("/api/email/test")
@_local_only
def email_test(handler) -> None:
    """POST /api/email/test — try to log in to the mail server.

    Answers 200 either way: ``ok`` says whether the server let us in and
    ``error``/``message`` say why not. A mail server that refuses is not a
    broken endpoint, it is an answer.
    """
    _send_json(handler, 200, email_connector.test_connection())


# ── the preview of the inbox ──────────────────────────────────────────────

@router.get("/api/email/inbox")
@_local_only
def email_inbox_preview(handler) -> None:
    """GET /api/email/inbox — the newest messages of the inbox, read only.

    ``?limit=`` says how many messages to read (10 by default, 25 at
    most). The answer is the list of the messages — the subject, the
    sender, the date, a snippet of the body and the bucket of the triage
    — and the count of every bucket: ``urgent``, ``client``, ``invoice``
    and ``noise``.

    * 400 when the IMAP account is not connected yet (no host, no user or
      no password): the owner has to fix that first;
    * 200 with the messages when the mailbox was read;
    * 200 with ``ok: false`` and the reason when the mail server did not
      answer at all: a server that is down is an answer, not a broken
      endpoint.

    The mailbox is only read: it is opened with ``readonly=True`` and the
    bodies are fetched with ``BODY.PEEK``, so not even the flag of a
    message that was seen is changed.
    """
    limit = email_inbox.clamp_limit(
        _int_arg(_qs(handler), "limit", email_inbox.DEFAULT_LIMIT))
    result = email_inbox.fetch_inbox(limit)
    error = str(result.get("error") or "")
    if not result.get("ok") and error in email_inbox.CONFIG_CODES:
        _err(handler, 400, error,
             str(result.get("message") or "the IMAP account is not connected yet"))
        return
    _send_json(handler, 200, result)


# ── sending the draft of a lead ───────────────────────────────────────────

@router.post("/api/leads/<lead_id>/send")
@_local_only
def lead_send(handler, lead_id: str) -> None:
    """POST /api/leads/<id>/send — send the draft of a lead.

    * 404 when there is no such lead;
    * 400 when the lead has no address, no subject or no body, or when the
      account is not connected yet;
    * 429 when the daily limit of the day was reached;
    * 502 when the mail server refused the message.

    The lead is marked "sent" only when the message really went out.

    The id of the lead is checked before anything else (see
    ``routes_leads._lead_id``): a name where a number belongs is a 400
    (``bad_id``) and an id the database cannot hold is a 404 (``not_found``)
    — never a query that overflows into a 500 of the server.
    """
    lid = _lead_id(handler, lead_id)
    if lid is None:
        return
    try:
        result = email_connector.send_lead(lid)
    except EmailError as e:
        _err(handler, e.status, e.code, e.message)
        return
    _send_json(handler, 200, result)


# The paths of the group answer JSON on every method (see
# ``_answer_every_method``): the method a path does not have is a 404 of
# the route, not the plain text of the legacy chain.
for _path in (
    "/api/email/config",
    "/api/email/test",
    "/api/email/inbox",
    "/api/leads/<lead_id>/send",
):
    _answer_every_method(_path, _local_only)

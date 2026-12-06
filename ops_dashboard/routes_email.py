"""The email connector: the account of the owner and the sending of the drafts.

The API:

* ``GET  /api/email/config``    — the settings (never the password), the
  count of what was sent today and the daily limit;
* ``POST /api/email/config``    — save the settings (and the password, when
  the form carries one);
* ``POST /api/email/test``      — try to log in to the mail server;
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

from . import email_connector
from .email_connector import EmailError
from .routes_leads import _lead_id
from .routes_learning import _body, _err, _send_json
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
    """
    data = _body(handler)
    if data is None:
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

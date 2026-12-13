"""Typeform (personal access token) — read-only: the forms of the account
and their recent responses land in the vault as clean, searchable documents.

The credential is a **Typeform personal access token**: a token that belongs
to one person and to the scopes that person granted. It lives only in the OS
keychain (``connector_tokens``): it is never written to the database, never
logged, never put in a URL and never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 most recently updated forms of the account (title, id, when it
was created and updated, its fields and its public link) and the 10 most
recent responses of the three most recent forms (the answers, one line per
question).
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.typeform.com"
FORMS_LIMIT = 25               # how many recent forms are read
RESPONSES_LIMIT = 10           # how many recent responses are read per form
TOP_FORMS_LIMIT = 3             # how many forms the recent responses are read of
MAX_FIELDS = 10                # how many fields of a form are listed
MAX_ANSWERS = 30               # how many answers of a response are listed

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("typeform: the personal access token was rejected (401). Paste a "
          "valid Typeform personal access token (Typeform → Account → "
          "Personal access tokens) and make sure it is not revoked."),
    403: ("typeform: the token was accepted but may not read this (403). "
          "Check that the token has the read scopes and that it has not been "
          "revoked."),
}

# A form id is used in the path of the responses. Only the shape Typeform
# gives it is accepted: nothing else goes into a URL.
FORM_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Typeform resource and map its failures to the kit's errors.

    Typeform answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "typeform: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"typeform: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"typeform: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "typeform: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Typeform sends ISO timestamps (``2024-05-02T09:00:00Z``)."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value).strip()
    if not s:
        return 0
    try:
        return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def _moment(value: Any) -> str:
    """A timestamp, as a readable moment in UTC."""
    ts = _ts(value)
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")


def _url(value: Any) -> str:
    """Only an https URL is kept; anything else is dropped."""
    url = _text(value)
    return url if url.startswith("https://") else ""


def _me(c: base.TokenClient) -> dict:
    """The account the token belongs to."""
    answer = _get(c, "/me")
    if not isinstance(answer, dict):
        raise base.TokenError("bad_response", "typeform: the answer has no account", 502)
    return answer


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the account answers."""
    me = _me(c)
    name = _text(me.get("name"))
    email = _text(me.get("email"))
    if name and email:
        return f"{name} ({email})"
    return name or email or _text(me.get("alias")) or "Typeform"


def _forms(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The forms of the account, and whether there were more than we read."""
    answer = _get(c, "/forms", {"page_size": str(FORMS_LIMIT)})
    items = answer.get("items") if isinstance(answer, dict) else None
    if not isinstance(items, list):
        raise base.TokenError("bad_response", "typeform: the answer has no forms", 502)
    forms = [f for f in items if isinstance(f, dict)]
    # A full page means there may be more behind it: say so, so nothing is
    # pruned as if the set were complete.
    return forms[:FORMS_LIMIT], len(forms) >= FORMS_LIMIT


def _responses(c: base.TokenClient, form_id: str) -> tuple[list[dict], bool]:
    """The recent responses of a form, and whether there were more than we
    read."""
    answer = _get(c, f"/forms/{form_id}/responses", {"page_size": str(RESPONSES_LIMIT)})
    items = answer.get("items") if isinstance(answer, dict) else None
    if not isinstance(items, list):
        raise base.TokenError("bad_response", "typeform: the answer has no responses", 502)
    responses = [r for r in items if isinstance(r, dict)]
    return responses[:RESPONSES_LIMIT], len(responses) >= RESPONSES_LIMIT


def _form_id(form: dict) -> str:
    """The id of a form: only the shape Typeform gives it is accepted."""
    form_id = _text(form.get("id"))
    return form_id if FORM_ID_RE.fullmatch(form_id) else ""


def _form_url(form: dict) -> str:
    """The public link of the form, when Typeform sends one."""
    links = form.get("_links")
    links = links if isinstance(links, dict) else {}
    return _url(links.get("display"))


def _form_item(form: dict) -> base.Item:
    """One form, as a vault document."""
    form_id = _form_id(form)
    title = _text(form.get("title")) or "Untitled form"
    created = _text(form.get("created_at"))
    updated = _text(form.get("last_updated_at"))

    lines = [f"Typeform form: {title}", f"form id: {form_id}"]
    if created:
        lines.append(f"created: {_moment(created)}")
    if updated:
        lines.append(f"last updated: {_moment(updated)}")
    fields = form.get("fields")
    if isinstance(fields, list):
        lines.append(f"fields: {len(fields)}")
        for field in fields[:MAX_FIELDS]:
            if not isinstance(field, dict):
                continue
            name = _text(field.get("title")) or _text(field.get("ref"))
            kind = _text(field.get("type"))
            if name:
                lines.append(f"field: {name}" + (f" ({kind})" if kind else ""))

    return base.Item(kind="form", key=form_id, title=title,
                     content="\n".join(lines),
                     url=_form_url(form), updated=_ts(updated),
                     tags=("typeform", "form"))


# The answer types Typeform sends, and the key of the value of each one.
_ANSWER_KEYS = ("text", "email", "number", "boolean", "date", "url",
                "phone_number", "file_url", "legal", "rating", "choice",
                "choices", "contact_info", "payment", "matrix")


def _answer_text(value: Any) -> str:
    """The value of an answer, as text.

    Typeform wraps some of them (``choice``, ``choices``, ``contact_info``,
    ``payment``); the wrapper is opened here and only here.
    """
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, dict):
        labels = value.get("labels")
        if isinstance(labels, list):
            return ", ".join(_answer_text(v) for v in labels)
        if value.get("label") is not None:
            return _text(value.get("label"))
        if "amount" in value:
            return f"{_text(value.get('amount'))} {_text(value.get('currency'))}".strip()
        if value.get("email"):
            return _text(value.get("email"))
        name = " ".join(x for x in (_text(value.get("first_name")),
                                   _text(value.get("last_name"))) if x)
        if name:
            return name
        return " ".join(_text(v) for v in value.values() if not isinstance(v, (dict, list)))
    if isinstance(value, list):
        return ", ".join(_answer_text(v) for v in value)
    return _text(value)


def _answer_value(answer: dict) -> str:
    """The value of one answer, whatever type it has."""
    for key in _ANSWER_KEYS:
        if key in answer and answer[key] is not None:
            return _answer_text(answer[key])
    return ""


def _answers(response: dict) -> list[tuple[str, str]]:
    """The answers of a response: the question and what was answered."""
    answers = response.get("answers")
    if not isinstance(answers, list):
        return []
    out: list[tuple[str, str]] = []
    for answer in answers[:MAX_ANSWERS]:
        if not isinstance(answer, dict):
            continue
        field = answer.get("field")
        field = field if isinstance(field, dict) else {}
        question = _text(field.get("title")) or _text(field.get("ref")) or "answer"
        value = _answer_value(answer)
        if value:
            out.append((question, value))
    return out


def _response_id(response: dict) -> str:
    """The id of a response: the newest field Typeform sends, and the older
    ones as a fallback."""
    for key in ("response_id", "token", "landing_id"):
        value = _text(response.get(key))
        if value:
            return value
    return ""


def _response_item(form: dict, response: dict) -> base.Item:
    """One response, as a vault document."""
    form_id = _form_id(form)
    form_title = _text(form.get("title")) or "Untitled form"
    response_id = _response_id(response)
    submitted = _text(response.get("submitted_at"))

    lines = [f"Typeform response: {form_title}",
             f"form: {form_title} ({form_id})",
             f"response id: {response_id}"]
    if submitted:
        lines.append(f"submitted: {_moment(submitted)}")
    for question, value in _answers(response):
        lines.append(f"{question}: {value}")

    title = f"{form_title} ({_moment(submitted)})" if submitted else form_title
    return base.Item(kind="response", key=f"{form_id}:{response_id}", title=title,
                     content="\n".join(lines),
                     url=_form_url(form), updated=_ts(submitted),
                     tags=("typeform", "response", _slug(form_title)))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the forms and their recent responses, as vault documents."""
    forms, more_forms = _forms(c)
    forms = forms[:FORMS_LIMIT]
    for form in forms:
        if not _form_id(form):
            continue
        yield _form_item(form)

    partial = more_forms
    for form in forms[:TOP_FORMS_LIMIT]:
        form_id = _form_id(form)
        if not form_id:
            continue
        responses, more = _responses(c, form_id)
        responses = responses[:RESPONSES_LIMIT]
        for response in responses:
            yield _response_item(form, response)
        if more:
            partial = True
    if len(forms) > TOP_FORMS_LIMIT:
        # There are more forms than the responses we read: say so, so nothing
        # is pruned as if the set were complete.
        partial = True
    if partial:
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="typeform", name="Typeform", auth="token", allowed_hosts=("api.typeform.com",),
        description="Surveys: your forms and the answers people gave",
        description_es="Encuestas: tus formularios y las respuestas que han dado",
        category="work", brand="#262627",
        docs_url="https://www.typeform.com/developers/",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import forms and responses into the vault",
                                        base.sync_action("typeform"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        },
    ),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de acceso personal de Typeform (Typeform → Cuenta → Tokens de acceso personal). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Typeform.",
    token_help_en="Paste your Typeform personal access token (Typeform → Account → Personal access tokens). It is stored only in the system keychain. Read-only: nothing is ever written to Typeform.",
))

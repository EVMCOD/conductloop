"""Pipedrive (personal API token) — read-only: the open deals of the CRM and
the recent persons land in the vault as clean, searchable documents.

The credential is a **Pipedrive API token**: a token that belongs to one
person and to the scopes that person granted (reading the deals and the
persons is enough). It lives only in the OS keychain (``connector_tokens``):
it is never written to the database, never logged, never put in a URL and
never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string (``api_token=...`` would end up in
every log line of every proxy), not in a path, not in a body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 open deals and the 25 most recent persons.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.pipedrive.com/v1"
LIMIT = 25                       # how many open deals / recent persons are read

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("pipedrive: the API token was rejected (401). Paste a valid "
          "Pipedrive API token (Pipedrive → Settings → API tokens) and "
          "make sure it is not revoked."),
    403: ("pipedrive: the token was accepted but may not read this (403). "
          "Give the token permission to read the deals and the persons, "
          "and check that it has not expired."),
}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Pipedrive resource and map its failures to the kit's errors.

    Pipedrive answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", f"{API}{path}", params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "pipedrive: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"pipedrive: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"pipedrive: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "pipedrive: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Pipedrive sends ISO timestamps (``2024-01-15T10:30:00Z``)."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    try:
        return int(datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def _day(value: Any) -> str:
    """A plain date (``2024-03-01``) is kept as it is."""
    s = _text(value)
    if not s:
        return ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    ts = _ts(s)
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d") if ts else ""


def _first(value: Any) -> str:
    """Pipedrive sends the contact details as a list of tagged values: each
    one carries the text, a ``primary`` flag and a ``type``. The primary one
    wins, otherwise the first."""
    if isinstance(value, str):
        return value.strip()
    if not isinstance(value, list):
        return ""
    tagged = [v for v in value if isinstance(v, dict) and _text(v.get("value"))]
    if not tagged:
        return ""
    for v in tagged:
        if v.get("primary"):
            return _text(v.get("value"))
    return _text(tagged[0].get("value"))


def _name_of(obj: Any) -> str:
    """The name of a linked record (an object with an id and a name)."""
    if isinstance(obj, dict):
        return _text(obj.get("name"))
    return ""


def _data(answer: Any, what: str) -> list[dict]:
    """The records of an answer, whatever shape it comes in.

    Pipedrive wraps the collection in a ``data`` key; a plain list is read
    too, so a change of shape upstream does not break the sync.
    """
    if isinstance(answer, dict):
        if answer.get("success") is False:
            raise base.TokenError("bad_response", f"pipedrive: the {what} answer failed", 502)
        answer = answer.get("data")
    if not isinstance(answer, list):
        raise base.TokenError("bad_response", f"pipedrive: the {what} answer is not a list", 502)
    return [x for x in answer if isinstance(x, dict)]


def _me(answer: Any) -> dict:
    """The user of a single-object answer."""
    if isinstance(answer, dict):
        answer = answer.get("data")
    if not isinstance(answer, dict):
        raise base.TokenError("bad_response", "pipedrive: the answer is not an object", 502)
    return answer


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the account answers."""
    me = _me(_get(c, "/users/me"))
    name = _text(me.get("name"))
    email = _text(me.get("email"))
    if name and email:
        return f"{name} ({email})"
    return name or email or "Pipedrive"


def _deal_item(deal: dict) -> base.Item:
    """One open deal, as a vault document."""
    did = _text(deal.get("id"))
    name = _text(deal.get("name")) or f"Deal {did}"
    value = _text(deal.get("value"))
    currency = _text(deal.get("currency"))
    status = _text(deal.get("status"))
    org = _name_of(deal.get("org_id"))
    owner = _name_of(deal.get("owner_id"))
    close = _day(deal.get("expected_close_date"))
    amount = " ".join(p for p in (value, currency) if p)
    lines = [f"Pipedrive deal {did}"]
    for label, text in (
        ("name", name),
        ("value", amount),
        ("status", status),
        ("expected close date", close),
        ("organization", org),
        ("owner", owner),
        ("notes", _text(deal.get("notes"))[:500]),
    ):
        if text:
            lines.append(f"{label}: {text}")
    title = " · ".join(p for p in (name, amount, status) if p)
    tags = ["pipedrive", "deal"] + ([_slug(status)] if status else []) + ([_slug(org)] if org else [])
    return base.Item(kind="deal", key=did, title=title,
                     content="\n".join(lines),
                     url=f"https://app.pipedrive.com/deal/{did}",
                     updated=_ts(deal.get("last_update")),
                     tags=tuple(t for t in tags if t))


def _person_item(person: dict) -> base.Item:
    """One person, as a vault document."""
    pid = _text(person.get("id"))
    name = _text(person.get("name"))
    email = _first(person.get("email"))
    phone = _first(person.get("phone"))
    org = _name_of(person.get("org_id"))
    lines = [f"Pipedrive person {pid}"]
    for label, text in (
        ("name", name),
        ("email", email),
        ("phone", phone),
        ("organization", org),
    ):
        if text:
            lines.append(f"{label}: {text}")
    title = " · ".join(p for p in (name, email) if p) or f"Person {pid}"
    tags = ["pipedrive", "person"] + ([_slug(org)] if org else [])
    return base.Item(kind="person", key=pid, title=title,
                     content="\n".join(lines),
                     url=f"https://app.pipedrive.com/person/{pid}",
                     updated=_ts(person.get("last_update")),
                     tags=tuple(t for t in tags if t))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the open deals and the recent persons, as vault documents."""
    deals = _get(c, "/deals", {"status": "open", "limit": LIMIT})
    for deal in _data(deals, "deals")[:LIMIT]:
        yield _deal_item(deal)
    persons = _get(c, "/persons", {"limit": LIMIT})
    for person in _data(persons, "persons")[:LIMIT]:
        yield _person_item(person)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="pipedrive", name="Pipedrive", auth="token", allowed_hosts=("api.pipedrive.com",),
        description="Open CRM deals and recent persons",
        description_es="Tratos abiertos y contactos recientes del CRM",
        category="work", brand="#017737",
        docs_url="https://developers.pipedrive.com/docs/api/v1/authentication",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import deals and persons into the vault",
                                        base.sync_action("pipedrive"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de API de Pipedrive (Pipedrive → Ajustes → Tokens de API) con permiso de lectura. Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Pipedrive.",
    token_help_en="Paste your Pipedrive API token (Pipedrive → Settings → API tokens) with read permission. It is stored only in the system keychain. Read-only: nothing is ever written to Pipedrive.",
))

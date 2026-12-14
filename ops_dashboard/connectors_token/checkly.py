"""Checkly (API token) - read-only: the synthetic checks and their recent
statuses land in the vault as clean, searchable documents.

The credential is a **Checkly API token** (Checkly -> Account settings ->
API tokens). It lives only in the OS keychain (``connector_tokens``): it is
never written to the database, never logged, never put in a URL and never
pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the checks (``GET /checks``) and their recent statuses
(``GET /check-statuses``).
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.checklyhq.com/v1"
CHECKS_LIMIT = 25               # how many checks are read
STATUSES_LIMIT = 25             # how many recent check statuses are read
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("checkly: the API token was rejected (401). Paste a valid Checkly "
            "API token (Checkly -> Account settings -> API tokens) and make "
            "sure it has not been revoked.")
AUTH_403 = ("checkly: the token was accepted but may not read this (403). "
            "Check that the token belongs to this account and that it has "
            "not been revoked.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Checkly resource and map its failures to the kit's errors.

    Checkly answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "checkly: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "checkly: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"checkly: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"checkly: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "checkly: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """Checkly sends ISO timestamps (``2024-02-05T09:00:00Z``)."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    s = _text(value)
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


def _rows(answer: Any, what: str) -> list[dict]:
    """The rows of a Checkly list, whatever shape the answer comes in.

    Checkly answers with a plain list; a dict with the rows under ``data`` is
    read too, so a change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get("data")
        if rows is None:
            rows = answer.get(what)
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"checkly: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _yes(value: Any) -> str:
    """A flag, as a word a document can be searched for."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    return _text(value)


def _status(value: Any) -> str:
    """The state of a check run, as a word."""
    return _text(value).lower().replace("_", " ")


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the checks answer."""
    checks = _rows(_get(c, "/checks"), "checks")
    if not checks:
        return "Checkly"
    return f"Checkly ({len(checks)} checks)"


def _check_item(row: dict) -> base.Item | None:
    """One check, as a vault document."""
    cid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not cid and not name:
        return None
    kind = _text(row.get("checkType"))
    lines = [f"Checkly check {name or cid}"]
    for label, value in (("id", cid),
                         ("name", name),
                         ("type", kind),
                         ("group", _text(row.get("group"))),
                         ("activated", _yes(row.get("activated"))),
                         ("created at", _moment(row.get("created_at"))),
                         ("updated at", _moment(row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="check", key=cid or name, title=name or f"Check {cid}",
                     content="\n".join(lines),
                     updated=_ts(row.get("updated_at")) or _ts(row.get("created_at")),
                     tags=tuple(t for t in ("checkly", "check", kind.lower()) if t)[:10])


def _status_item(row: dict, names: dict[str, str]) -> base.Item | None:
    """One recent status of a check, as a vault document."""
    sid = _text(row.get("id"))
    if not sid:
        return None
    check_id = _text(row.get("check_id"))
    check_name = names.get(check_id, "")
    state = _status(row.get("status"))
    lines = [f"Checkly check status {sid}"]
    for label, value in (("id", sid),
                         ("check id", check_id),
                         ("check", check_name),
                         ("status", state),
                         ("started at", _moment(row.get("started_at"))),
                         ("completed at", _moment(row.get("completed_at"))),
                         ("created at", _moment(row.get("created_at")))):
        if value:
            lines.append(f"{label}: {value}")
    title = f"{check_name or check_id} · {state}" if state else (check_name or f"Status {sid}")
    return base.Item(kind="status", key=sid, title=title,
                     content="\n".join(lines),
                     updated=_ts(row.get("completed_at")) or _ts(row.get("started_at"))
                     or _ts(row.get("created_at")),
                     tags=tuple(t for t in ("checkly", "status", state) if t)[:10])


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the checks and their recent statuses, as vault
    documents."""
    rows = _rows(_get(c, "/checks"), "checks")
    names: dict[str, str] = {}
    for row in rows[:CHECKS_LIMIT]:
        item = _check_item(row)
        if item is not None:
            yield item
        cid = _text(row.get("id"))
        if cid:
            names[cid] = _text(row.get("name")) or cid
    if len(rows) >= CHECKS_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    rows = _rows(_get(c, "/check-statuses"), "check statuses")
    for row in rows[:STATUSES_LIMIT]:
        item = _status_item(row, names)
        if item is not None:
            yield item
    if len(rows) >= STATUSES_LIMIT:
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the checks and their recent statuses into the vault",
                             base.sync_action("checkly"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="checkly", name="Checkly", auth="token", allowed_hosts=("api.checklyhq.com",),
        description="Your Checkly synthetic checks and their recent statuses",
        description_es="Tus comprobaciones sintéticas de Checkly y sus estados recientes",
        category="work", brand="#0B9C8A",
        docs_url="https://www.checklyhq.com/docs/api/",
        actions=ACTIONS),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de API de Checkly (Checkly -> Ajustes de la cuenta -> Tokens de API). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Checkly.",
    token_help_en="Paste your Checkly API token (Checkly -> Account settings -> API tokens). It is stored only in the system keychain. Read-only: nothing is ever written to Checkly.",
))

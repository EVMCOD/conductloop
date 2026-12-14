"""SendGrid (API key) - read-only: the global stats, the templates and the
sender identities of the account land in the vault as clean, searchable
documents.

The credential is a **SendGrid API key** (SendGrid -> Settings -> API
keys). It lives only in the OS keychain (``connector_tokens``): it is never
written to the database, never logged, never put in a URL and never pasted
into a document.

The key travels in one header, ``Authorization: Bearer <key>``, and nowhere
else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the global email stats of the account (what was delivered, opened,
clicked and bounced), the templates and the sender identities.
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.sendgrid.com/v3"
STATS_LIMIT = 25                  # how many days of stats are read
TEMPLATES_LIMIT = 25              # how many templates are read
SENDERS_LIMIT = 25                # how many sender identities are read

# The action takes no arguments.
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The numbers of a day, in the order they are read.
METRICS = ("delivered", "opens", "clicks", "bounces", "unsubscribes", "inbox_drops")

# The two failures a user can fix by themselves. The key is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("sendgrid: the API key was rejected (401). Paste a valid "
            "SendGrid API key (SendGrid -> Settings -> API keys) and make "
            "sure it has not been revoked.")
AUTH_403 = ("sendgrid: the key was accepted but may not read this (403). "
            "Check that the key belongs to this account, that it has not "
            "been revoked and that it has the read scopes.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a SendGrid resource and map its failures to the kit's errors.

    SendGrid answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "sendgrid: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "sendgrid: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"sendgrid: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"sendgrid: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "sendgrid: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """SendGrid sends ISO timestamps (``2024-01-05T09:00:00Z``)."""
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


def _result(answer: Any, what: str) -> list[dict]:
    """The rows of a SendGrid list, whatever shape the answer comes in.

    SendGrid answers with the rows under ``result`` and the count under
    ``_metadata``; a plain list is read too, so a change of shape upstream
    does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get("result")
        if rows is None:
            rows = answer.get(what)
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"sendgrid: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _has_more(answer: Any, limit: int) -> bool:
    """Whether there are more rows than the ones that were read.

    SendGrid answers with ``_metadata``: a ``next_offset`` means there is
    another page behind, so nothing is pruned as if the set were complete.
    """
    if isinstance(answer, dict):
        meta = answer.get("_metadata")
        if isinstance(meta, dict):
            offset = meta.get("next_offset")
            if isinstance(offset, int) and offset > 0:
                return True
            count = meta.get("count")
            if isinstance(count, int) and count > limit:
                return True
    return False


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the scopes answer."""
    answer = _get(c, "/scopes")
    scopes = answer if isinstance(answer, list) else []
    names = [_text(s) for s in scopes if _text(s)]
    if not names:
        return "SendGrid"
    if len(names) == 1:
        return f"SendGrid ({names[0]})"
    return f"SendGrid ({len(names)} scopes)"


def _metrics_of(entry: dict) -> dict:
    """The metrics of a day, wherever they are in the answer.

    SendGrid answers with the metrics under ``stats`` (one entry per type)
    or right in the day; both are read, so a change of shape upstream does
    not break the sync.
    """
    metrics = entry.get("metrics")
    if isinstance(metrics, dict):
        return metrics
    stats = entry.get("stats")
    if isinstance(stats, list):
        for one in stats:
            if isinstance(one, dict) and isinstance(one.get("metrics"), dict):
                return one["metrics"]
    return {}


def _stat_item(entry: dict) -> base.Item | None:
    """One day of stats, as a vault document."""
    day = _text(entry.get("date"))
    metrics = _metrics_of(entry)
    if not day and not metrics:
        return None
    title = f"SendGrid stats {day}" if day else "SendGrid stats"
    lines = [title]
    if day:
        lines.append(f"date: {day}")
    for name in METRICS:
        value = metrics.get(name)
        if value is None:
            continue
        number = value.get("count") if isinstance(value, dict) else value
        lines.append(f"{name.replace('_', ' ')}: {number}")
    return base.Item(kind="stat", key=day or "stats", title=title,
                     content="\n".join(lines),
                     updated=_ts(entry.get("date")))


def _template_item(row: dict) -> base.Item | None:
    """One template, as a vault document."""
    tid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not tid and not name:
        return None
    lines = [f"SendGrid template: {name or tid}"]
    for label, value in (("id", tid), ("name", name),
                         ("generation", _text(row.get("generation"))),
                         ("updated at", _moment(row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="template", key=tid or name, title=name or tid,
                     content="\n".join(lines),
                     updated=_ts(row.get("updated_at")),
                     tags=("sendgrid", "template"))


def _sender_item(row: dict) -> base.Item | None:
    """One sender identity, as a vault document."""
    sid = _text(row.get("id"))
    email = _text(row.get("from_email"))
    hostname = _text(row.get("hostname"))
    if not sid and not email:
        return None
    name = _text(row.get("from_name"))
    verified = row.get("verified")
    lines = [f"SendGrid sender: {name or email or sid}"]
    for label, value in (("id", sid), ("name", name), ("email", email),
                         ("hostname", hostname),
                         ("verified", "yes" if verified else "no" if verified is not None else ""),
                         ("default", "yes" if row.get("is_default") else "")):
        if value:
            lines.append(f"{label}: {value}")
    title = name or email or sid
    return base.Item(kind="sender", key=sid or email, title=title,
                     content="\n".join(lines),
                     tags=tuple(t for t in ("sendgrid", "sender",
                                            "verified" if verified else "unverified") if t)[:10])


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the stats, the templates and the sender identities."""
    stats = _get(c, "/stats")
    days = stats if isinstance(stats, list) else []
    for entry in days[:STATS_LIMIT]:
        if not isinstance(entry, dict):
            continue
        item = _stat_item(entry)
        if item is not None:
            yield item
    if len(days) >= STATS_LIMIT:
        # There may be more days than the ones read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    templates = _get(c, "/templates", dict(generations="limit", offset=0))
    rows = _result(templates, "templates")
    for row in rows[:TEMPLATES_LIMIT]:
        item = _template_item(row)
        if item is not None:
            yield item
    if _has_more(templates, TEMPLATES_LIMIT) or len(rows) >= TEMPLATES_LIMIT:
        yield base.PARTIAL

    senders = _get(c, "/sender_identities")
    rows = _result(senders, "senders")
    for row in rows[:SENDERS_LIMIT]:
        item = _sender_item(row)
        if item is not None:
            yield item
    if _has_more(senders, SENDERS_LIMIT) or len(rows) >= SENDERS_LIMIT:
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the stats, the templates and the sender identities into the vault",
                             base.sync_action("sendgrid"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="sendgrid", name="SendGrid", auth="token", allowed_hosts=("api.sendgrid.com",),
        description="Your SendGrid email stats, templates and senders",
        description_es="Tus estadísticas de correo, plantillas y remitentes de SendGrid",
        category="work", brand="#1A82E2",
        docs_url="https://www.sendgrid.com/docs/api-reference/",
        actions=ACTIONS),
    # The key travels in one header (``Authorization: Bearer <key>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu clave de API de SendGrid (SendGrid -> Ajustes -> Claves de API). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en SendGrid.",
    token_help_en="Paste your SendGrid API key (SendGrid -> Settings -> API keys). It is stored only in the system keychain. Read-only: nothing is ever written to SendGrid.",
))

"""Postmark (API token) - read-only: the servers, the delivery stats, the
recent bounces and the templates of the account land in the vault as clean,
searchable documents.

The credential is a **Postmark API token** (Postmark -> API Tokens). It
lives only in the OS keychain (``connector_tokens``): it is never written to
the database, never logged, never put in a URL and never pasted into a
document.

Postmark does not want the token in ``Authorization``: it wants it in its
own header, ``X-Postmark-Server-Token``. So the connector reads its own
credential, keeps the token in the parts of the credential and sends that
header itself. The kit puts nothing in a URL, and the token travels in
exactly one header.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the servers of the account, the delivery stats (what was sent, what
was delivered and what bounced), the most recent bounces and the templates.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.postmarkapp.com"
SERVERS_LIMIT = 25               # how many servers are read
BOUNCES_LIMIT = 25               # how many recent bounces are read
TEMPLATES_LIMIT = 25             # how many templates are read
DAYS_LIMIT = 25                  # how many days of stats are read

# The action takes no arguments.
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The shape of a Postmark API token: a string of letters and digits (and the
# few punctuation characters a token may carry). Only that shape is
# accepted, so a paste that is not a token is refused before anything is
# stored. The value itself is never echoed back.
TOKEN_RE = re.compile(r"^[A-Za-z0-9._~+/=-]{16,512}$")

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("postmark: the API token was rejected (401). Paste a valid "
            "Postmark API token (Postmark -> API Tokens) and make sure it "
            "is not revoked.")
AUTH_403 = ("postmark: the token was accepted but may not read this (403). "
            "Check that the token belongs to this account, that it has not "
            "been revoked and that it can read the servers.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}

# The totals of the delivery stats, in the order they are read.
TOTALS = (("sent", "TotalSent"), ("delivered", "TotalDelivered"),
          ("bounced", "TotalBounced"), ("spam complaints", "TotalSpamComplaints"),
          ("recipients", "TotalRecipients"),
          ("unique recipients", "TotalUniqueRecipients"))

# The numbers of a day of delivery stats, in the order they are read.
DAY_NUMBERS = (("sent", "Sent"), ("delivered", "Delivered"), ("bounced", "Bounced"),
               ("spam complaints", "SpamComplaints"), ("recipients", "Recipients"),
               ("unique recipients", "UniqueRecipients"))


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: the Postmark API token, and nothing else.

    What the kit gets is the token itself; the credential stays in the
    keychain and only the header travels. Nothing from the paste is echoed
    back - the message says what is wrong, never what was pasted.
    """
    token = (paste or "").strip()
    if not token:
        raise ValueError("postmark: paste your Postmark API token")
    if not TOKEN_RE.fullmatch(token):
        raise ValueError("postmark: that does not look like a Postmark API token")
    return dict(token=token)


def _headers(c: base.TokenClient) -> dict[str, str]:
    """The one header the token travels in.

    The token is read from the parts of the credential (the connector put it
    there), never from a URL and never from a second header.
    """
    token = str(c.parts.get("token") or "").strip()
    if not token:
        raise base.TokenError("not_connected", "postmark: the API token is missing", 409)
    headers = dict()
    headers["X-Postmark-Server-Token"] = token
    headers["Accept"] = "application/json"
    return headers


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Postmark resource and map its failures to the kit's errors.

    Postmark answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params, headers=_headers(c))
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "postmark: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "postmark: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"postmark: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"postmark: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "postmark: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Postmark sends ISO timestamps (``2024-02-05T09:00:00Z``)."""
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


def _yes(value: Any) -> str:
    """A flag, as a word a document can be searched for."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    return _text(value)


def _rows(answer: Any, what: str) -> list[dict]:
    """The rows of a Postmark list, whatever shape the answer comes in.

    Postmark answers with the rows under the name of the resource; a plain
    list is read too, so a change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get(what)
        if rows is None:
            rows = answer.get("data")
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"postmark: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _total(answer: Any) -> int:
    """The number of rows Postmark says there are in total."""
    if not isinstance(answer, dict):
        return 0
    for key in ("TotalCount", "total_count", "total"):
        value = answer.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return 0


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the servers answer."""
    servers = _rows(_get(c, "/servers"), "Servers")
    names = [_text(s.get("Name")) for s in servers]
    names = [n for n in names if n]
    if not names:
        return "Postmark"
    if len(names) == 1:
        return f"Postmark ({names[0]})"
    return f"Postmark ({len(names)} servers)"


def _server_item(row: dict) -> base.Item | None:
    """One server, as a vault document.

    The API key of the server is never read: it is a secret and the
    document does not need it.
    """
    sid = _text(row.get("ID")) or _text(row.get("Id"))
    name = _text(row.get("Name"))
    if not sid and not name:
        return None
    server_type = _text(row.get("ServerType"))
    lines = [f"Postmark server: {name or sid}"]
    for label, value in (("id", sid), ("name", name), ("type", server_type),
                         ("created at", _moment(row.get("CreatedAt"))),
                         ("track opens", _yes(row.get("TrackOpens"))),
                         ("track links", _text(row.get("TrackLinks")))):
        if value:
            lines.append(f"{label}: {value}")
    title = name or f"Server {sid}"
    return base.Item(kind="server", key=sid or _slug(name), title=title,
                     content="\n".join(lines),
                     updated=_ts(row.get("CreatedAt")),
                     tags=tuple(t for t in ("postmark", "server", server_type) if t)[:10])


def _totals_item(answer: Any) -> base.Item | None:
    """The totals of the delivery stats, as a vault document."""
    if not isinstance(answer, dict):
        return None
    lines = ["Postmark delivery stats"]
    for label, key in TOTALS:
        value = answer.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            lines.append(f"{label}: {value}")
    if len(lines) == 1:
        return None
    return base.Item(kind="delivery", key="totals", title="Postmark delivery stats",
                     content="\n".join(lines), tags=("postmark", "delivery"))


def _day_item(row: dict) -> base.Item | None:
    """One day of delivery stats, as a vault document."""
    day = _text(row.get("Date"))
    if not day:
        return None
    lines = [f"Postmark delivery {day}", f"date: {day}"]
    for label, key in DAY_NUMBERS:
        value = row.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            lines.append(f"{label}: {value}")
    return base.Item(kind="day", key=day, title=f"Postmark delivery {day}",
                     content="\n".join(lines), updated=_ts(row.get("Date")),
                     tags=("postmark", "delivery"))


def _bounce_item(row: dict) -> base.Item | None:
    """One bounce, as a vault document."""
    bid = _text(row.get("ID"))
    email = _text(row.get("Email"))
    kind = _text(row.get("Type"))
    if not bid and not email:
        return None
    lines = [f"Postmark bounce: {email or bid}"]
    for label, value in (("id", bid), ("email", email), ("name", _text(row.get("Name"))),
                         ("type", kind), ("tag", _text(row.get("Tag"))),
                         ("details", _text(row.get("Details"))),
                         ("message", _text(row.get("Message"))),
                         ("bounced at", _moment(row.get("BouncedAt"))),
                         ("active", _yes(row.get("Active")))):
        if value:
            lines.append(f"{label}: {value}")
    title = email or f"Bounce {bid}"
    if kind:
        title = f"{title} · {kind}"
    return base.Item(kind="bounce", key=bid or email, title=title.strip(" ·"),
                     content="\n".join(lines),
                     updated=_ts(row.get("BouncedAt")),
                     tags=tuple(t for t in ("postmark", "bounce", kind) if t)[:10])


def _template_item(row: dict) -> base.Item | None:
    """One template, as a vault document."""
    tid = _text(row.get("ID"))
    name = _text(row.get("Name"))
    if not tid and not name:
        return None
    lines = [f"Postmark template: {name or tid}"]
    for label, value in (("id", tid), ("name", name),
                         ("subject", _text(row.get("Subject"))),
                         ("description", _text(row.get("Description"))),
                         ("alias", _text(row.get("Alias"))),
                         ("created at", _moment(row.get("CreateAt"))),
                         ("updated at", _moment(row.get("LastEditAt")))):
        if value:
            lines.append(f"{label}: {value}")
    title = name or f"Template {tid}"
    subject = _text(row.get("Subject"))
    if subject:
        title = f"{title} · {subject}"
    return base.Item(kind="template", key=tid or _slug(name), title=title.strip(" ·"),
                     content="\n".join(lines),
                     updated=_ts(row.get("LastEditAt")) or _ts(row.get("CreateAt")),
                     tags=("postmark", "template"))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the servers, the delivery stats, the bounces and the
    templates, as vault documents."""
    servers = _get(c, "/servers")
    rows = _rows(servers, "Servers")
    for row in rows[:SERVERS_LIMIT]:
        item = _server_item(row)
        if item is not None:
            yield item
    if len(rows) >= SERVERS_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    stats = _get(c, "/delivery-stats")
    item = _totals_item(stats)
    if item is not None:
        yield item
    days = stats.get("Days") if isinstance(stats, dict) else None
    days = days if isinstance(days, list) else []
    for row in days[:DAYS_LIMIT]:
        if not isinstance(row, dict):
            continue
        item = _day_item(row)
        if item is not None:
            yield item
    if len(days) >= DAYS_LIMIT:
        yield base.PARTIAL

    bounces = _get(c, "/bounces", dict(count=BOUNCES_LIMIT, offset=0))
    rows = _rows(bounces, "Bounces")
    for row in rows[:BOUNCES_LIMIT]:
        item = _bounce_item(row)
        if item is not None:
            yield item
    if _total(bounces) > BOUNCES_LIMIT or len(rows) >= BOUNCES_LIMIT:
        yield base.PARTIAL

    templates = _get(c, "/templates")
    rows = _rows(templates, "Templates")
    for row in rows[:TEMPLATES_LIMIT]:
        item = _template_item(row)
        if item is not None:
            yield item
    if _total(templates) > TEMPLATES_LIMIT or len(rows) >= TEMPLATES_LIMIT:
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the servers, the delivery stats, the bounces and the templates into the vault",
                             base.sync_action("postmark"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="postmark", name="Postmark", auth="token", allowed_hosts=("api.postmarkapp.com",),
        description="Your Postmark servers, delivery stats, bounces and templates",
        description_es="Tus servidores, estadísticas de entrega, rebotes y plantillas de Postmark",
        category="work", brand="#1F9CE8",
        docs_url="https://postmarkapp.com/developer/api/overview.html",
        actions=ACTIONS),
    # The token travels in one header (``X-Postmark-Server-Token``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    # The connector reads its own credential and the kit sends no header of
    # its own.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu token de API de Postmark (Postmark -> API Tokens). Se guarda solo en el llavero del sistema y viaja solo en la cabecera X-Postmark-Server-Token. Solo lectura: nunca se escribe nada en Postmark.",
    token_help_en="Paste your Postmark API token (Postmark -> API Tokens). It is stored only in the system keychain and travels only in the X-Postmark-Server-Token header. Read-only: nothing is ever written to Postmark.",
))

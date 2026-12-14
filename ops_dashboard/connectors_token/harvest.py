"""Harvest - read-only: the recent invoices and time entries of the account
land in the vault as clean, searchable documents.

The credential is a **Harvest account id + personal access token**: two pieces
that belong to one person and to the read access that person granted. They
travel in a single paste - ``<account_id>:<access_token>`` - and the whole
thing lives only in the OS keychain (``connector_tokens``): it is never
written to the database, never logged, never put in a URL and never pasted
into a document.

Harvest wants the token in ``Authorization: Bearer <token>`` and the account
id in a header of its own, ``Harvest-Account-Id``. So the connector reads its
own credential, keeps the two parts in the parts of the credential and sends
those two headers itself. The kit puts nothing in a URL, and the secret
travels in exactly one header.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the recent invoices of the account (who they are for, what they are
worth, when they were issued and whether they are still open) and the recent
time entries (what was done, on what, for how long and whether it is
billable). Each one is a small thing: one document per invoice or per time
entry, with the numbers a person reads.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.harvestapp.com/v2"
PAGE_SIZE = 25                    # the page size asked for, in rows
LIMIT = 25                       # how many recent invoices/entries are read

# The action takes no arguments.
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The shape of a Harvest access token: a string of letters and digits. Only
# that shape is accepted, so a paste that is not a token is refused before
# anything is stored. The value itself is never echoed back.
TOKEN_RE = re.compile(r"^[A-Za-z0-9._~-]{8,256}$")

# The two failures a user can fix by themselves. The credential is never
# part of the message: a message can end up in a log, in the audit trail or
# on screen.
AUTH_HELP = {
    401: ("harvest: the credential was rejected (401). Paste a valid Harvest "
          "account id and personal access token (Harvest -> Settings -> "
          "Personal Access Tokens) as «account_id:access_token»."),
    403: ("harvest: the credential was accepted but may not read this (403). "
          "Check that the account id and the token belong to the same "
          "Harvest account, that the token has not been revoked and that it "
          "has read access to invoices and time entries."),
}


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: ``<account_id>:<access_token>``, and nothing else.

    What the kit gets is the two parts the Harvest headers are built from.
    The credential itself stays in the keychain; only the headers travel.
    Nothing from the paste is echoed back - the message says what is wrong,
    never what was pasted.
    """
    raw = (paste or "").strip()
    account_id, sep, access_token = raw.partition(":")
    account_id = account_id.strip()
    access_token = access_token.strip()
    if not sep or not account_id or not access_token or ":" in access_token:
        raise ValueError("harvest: the credential must be «account_id:access_token»")
    if not account_id.isdigit():
        raise ValueError("harvest: the account id is the number Harvest gave you")
    if not TOKEN_RE.fullmatch(access_token):
        raise ValueError("harvest: that does not look like a Harvest access token")
    return dict(account_id=account_id, access_token=access_token)


def _headers(c: base.TokenClient) -> dict[str, str]:
    """The two headers the credential travels in.

    The parts are read from the parts of the credential (the connector put
    them there), never from a URL and never from a third header.
    """
    account_id = str(c.parts.get("account_id") or "").strip()
    access_token = str(c.parts.get("access_token") or "").strip()
    if not account_id or not access_token:
        raise base.TokenError("not_connected", "harvest: the credential is missing", 409)
    headers = dict()
    headers["Authorization"] = "Bearer " + access_token
    headers["Harvest-Account-Id"] = account_id
    return headers


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Harvest resource and map its failures to the kit's errors.

    Harvest answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params, headers=_headers(c))
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "harvest: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"harvest: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"harvest: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "harvest: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Harvest sends ISO timestamps (``2024-05-02T09:00:00Z``)."""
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


def _day(value: Any) -> str:
    """A date, as a person reads it (``2024-05-02``)."""
    s = _text(value)
    if not s:
        return ""
    return s[:10]


def _amount(value: Any) -> str:
    """An amount of money, with two decimals (``1200.50``)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return ""
    return f"{float(value):.2f}"


def _hours(value: Any) -> str:
    """Hours, as a person reads them (``3.5``, ``2``)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return ""
    hours = float(value)
    return str(int(hours)) if hours.is_integer() else str(hours)


def _yes_no(value: Any) -> str:
    """A flag, said out loud."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    return ""


def whoami(c: base.TokenClient) -> str:
    """The connection test: the credential is accepted and the account answers."""
    me = _get(c, "/users/me")
    if not isinstance(me, dict):
        raise base.TokenError("bad_response", "harvest: the answer is not a user", 502)
    name = " ".join(p for p in (_text(me.get("first_name")), _text(me.get("last_name"))) if p)
    name = name or _text(me.get("email"))
    return f"Harvest ({name})" if name else "Harvest"


def _rows(answer: Any, key: str, what: str) -> tuple[list[dict], bool]:
    """The rows of a Harvest list, and whether there were more than we read.

    Harvest wraps its lists in an object (a key and the rows); both shapes
    are read, so a change upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get(key)
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"harvest: the answer is not a list of {what}", 502)
    out = [row for row in rows if isinstance(row, dict)]
    more = len(out) > LIMIT
    if isinstance(answer, dict):
        pages = answer.get("total_pages")
        if isinstance(pages, int) and pages > 1:
            more = True
    return out[:LIMIT], more


def _invoice_item(invoice: dict) -> base.Item | None:
    """One invoice, as a vault document."""
    iid = _text(invoice.get("id"))
    number = _text(invoice.get("invoice_number"))
    client = _text(invoice.get("client_name"))
    project = _text(invoice.get("project_name"))
    if not iid and not number:
        return None
    title = number or (f"{client} invoice" if client else f"Invoice {iid}")
    if number and client:
        title = f"{number} - {client}"
    if invoice.get("is_draft") is True:
        status = "draft"
    elif invoice.get("is_closed") is True:
        status = "closed"
    else:
        status = "open"
    lines = [f"Harvest invoice: {title}"]
    for label, value in (("id", iid),
                         ("invoice_number", number),
                         ("client", client),
                         ("project", project),
                         ("task", _text(invoice.get("task_name"))),
                         ("invoice_date", _day(invoice.get("invoice_date"))),
                         ("sent_date", _day(invoice.get("sent_date"))),
                         ("currency", _text(invoice.get("currency"))),
                         ("subtotal", _amount(invoice.get("subtotal_amount"))),
                         ("tax", _amount(invoice.get("tax_amount"))),
                         ("total", _amount(invoice.get("total_amount"))),
                         ("status", status),
                         ("notes", _text(invoice.get("notes"))),
                         ("updated", _moment(invoice.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    doc_tags = ["harvest", "invoice", status]
    if client:
        doc_tags.append(_slug(client))
    return base.Item(kind="invoice", key=iid or _slug(number), title=title,
                     content="\n".join(lines),
                     updated=_ts(invoice.get("updated_at")),
                     tags=tuple(t for t in doc_tags if t)[:10])


def _entry_item(entry: dict) -> base.Item | None:
    """One time entry, as a vault document."""
    eid = _text(entry.get("id"))
    notes = _text(entry.get("notes"))
    project = _text(entry.get("project_name"))
    task = _text(entry.get("task_name"))
    if not eid and not notes:
        return None
    title = notes or (f"{project} - {task}" if project and task else (project or f"Time entry {eid}"))
    lines = [f"Harvest time entry: {title}"]
    for label, value in (("id", eid),
                         ("notes", notes),
                         ("project", project),
                         ("task", task),
                         ("client", _text(entry.get("client_name"))),
                         ("date", _day(entry.get("spent_date"))),
                         ("hours", _hours(entry.get("hours"))),
                         ("billable", _yes_no(entry.get("is_billable"))),
                         ("running", _yes_no(entry.get("is_running"))),
                         ("invoice_id", _text(entry.get("invoice_id"))),
                         ("updated", _moment(entry.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    doc_tags = ["harvest", "time-entry"]
    if entry.get("is_billable") is True:
        doc_tags.append("billable")
    if project:
        doc_tags.append(_slug(project))
    return base.Item(kind="time-entry", key=eid or _slug(title), title=title,
                     content="\n".join(lines),
                     updated=_ts(entry.get("updated_at")),
                     tags=tuple(t for t in doc_tags if t)[:10])


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the recent invoices and time entries, as vault documents."""
    invoices, more_invoices = _rows(_get(c, "/invoices", {"per_page": PAGE_SIZE}),
                                    "invoices", "invoices")
    for invoice in invoices:
        item = _invoice_item(invoice)
        if item is not None:
            yield item
    if more_invoices:
        # There are more invoices than the ones read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    entries, more_entries = _rows(_get(c, "/time_entries", {"per_page": PAGE_SIZE}),
                                  "time_entries", "time entries")
    for entry in entries:
        item = _entry_item(entry)
        if item is not None:
            yield item
    if more_entries:
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import invoices and time entries into the vault",
                             base.sync_action("harvest"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="harvest", name="Harvest", auth="token",
        allowed_hosts=("api.harvestapp.com",),
        description="Your Harvest invoices and time entries",
        description_es="Tus facturas y entradas de tiempo de Harvest",
        category="work", brand="#F36C00",
        docs_url="https://developers.harvestapp.com/",
        actions=ACTIONS),
    # The token travels in the ``Authorization`` header Harvest asks for
    # (Bearer) and the account id in the ``Harvest-Account-Id`` header, and
    # nowhere else: not in a URL, not in a body, not in a document. The
    # connector reads its own credential and the kit sends only the headers
    # it derives.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu ID de cuenta y tu token de acceso personal de Harvest (Harvest -> Ajustes -> Tokens de acceso personal) como «account_id:access_token». Se guardan solo en el llavero del sistema y viajan solo en las cabeceras Authorization y Harvest-Account-Id. Solo lectura: nunca se escribe nada en Harvest.",
    token_help_en="Paste your Harvest account id and personal access token (Harvest -> Settings -> Personal Access Tokens) as «account_id:access_token». They are stored only in the system keychain and travel only in the Authorization and Harvest-Account-Id headers. Read-only: nothing is ever written to Harvest.",
))


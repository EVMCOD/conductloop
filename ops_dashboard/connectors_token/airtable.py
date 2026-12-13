"""Airtable (personal access token) — read-only: the bases you can reach and
the schema of their tables land in the vault as clean, searchable documents.

The credential is an **Airtable personal access token**: a token that belongs
to one person and to the scopes that person granted. It lives only in the OS
keychain (``connector_tokens``): it is never written to the database, never
logged, never put in a URL and never pasted into a document.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: up to 10 bases the token can reach and, for each of them, up to 25
tables with their fields (the schema, not the records).
"""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.airtable.com/v0"
MAX_BASES = 10                    # how many bases are read
MAX_TABLES = 25                   # how many tables per base are read
MAX_FIELDS = 30                   # how many fields per table are listed

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("airtable: the personal access token was rejected (401). Paste a "
          "valid Airtable token (Airtable → Account settings → Personal "
          "access tokens)."),
    403: ("airtable: the token may not read the schema (403). Give the token "
          "the schema.bases:read scope (and data.records:read for the "
          "records)."),
}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET an Airtable resource and map its failures to the kit's errors.

    Airtable answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", f"{API}{path}", params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "airtable: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"airtable: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"airtable: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "airtable: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _bases(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The bases the token can reach, and whether there were more than we read.

    Airtable pages the list with an ``offset``: the walk stops as soon as the
    cap is reached and says so, so nothing is silently dropped.
    """
    out: list[dict] = []
    offset = ""
    truncated = False
    while True:
        answer = _get(c, "/meta/bases", dict(offset=offset) if offset else None)
        if not isinstance(answer, dict) or not isinstance(answer.get("bases"), list):
            raise base.TokenError("bad_response", "airtable: the bases answer is not a list", 502)
        for b in answer["bases"]:
            if isinstance(b, dict) and b.get("id"):
                out.append(b)
        offset = _text(answer.get("offset"))
        if not offset:
            break
        if len(out) >= MAX_BASES:
            truncated = True
            break
    return out[:MAX_BASES], truncated


def _tables(c: base.TokenClient, base_id: str) -> list[dict]:
    """The tables of one base (the schema endpoint; no records are read)."""
    answer = _get(c, f"/meta/bases/{base_id}/tables")
    if not isinstance(answer, dict) or not isinstance(answer.get("tables"), list):
        raise base.TokenError("bad_response", "airtable: the tables answer is not a list", 502)
    return [t for t in answer["tables"] if isinstance(t, dict) and t.get("id")]


def _base_item(b: dict, tables: int) -> base.Item:
    """One base, as a vault document."""
    bid = _text(b.get("id"))
    name = _text(b.get("name")) or bid
    permission = _text(b.get("permissionLevel"))
    lines = [f"Airtable base {name} ({bid})"]
    for label, value in (("permission", permission), ("tables", str(tables) if tables else "")):
        if value:
            lines.append(f"{label}: {value}")
    tags = ("airtable", permission.lower()) if permission else ("airtable",)
    return base.Item(kind="base", key=bid, title=name,
                     content="\n".join(lines),
                     url=f"{API}/meta/bases/{bid}",
                     tags=tags)


def _table_item(b: dict, t: dict) -> base.Item:
    """One table with its fields, as a vault document."""
    bid = _text(b.get("id"))
    bname = _text(b.get("name"))
    tid = _text(t.get("id"))
    tname = _text(t.get("name")) or tid
    lines = [f"Airtable table {tname} ({tid}) in base {bname} ({bid})"]
    primary = _text(t.get("primaryFieldId"))
    if primary:
        lines.append(f"primary field: {primary}")
    fields = [f for f in (t.get("fields") or []) if isinstance(f, dict)]
    if fields:
        lines.append("fields:")
        for f in fields[:MAX_FIELDS]:
            label = " · ".join(x for x in (_text(f.get("name")), _text(f.get("type"))) if x)
            if label:
                lines.append(f"  - {label}")
        if len(fields) > MAX_FIELDS:
            lines.append(f"  - … and {len(fields) - MAX_FIELDS} more fields")
    views = [_text(v.get("name")) for v in (t.get("views") or []) if isinstance(v, dict)]
    views = [v for v in views if v]
    if views:
        names = ", ".join(views[:MAX_FIELDS])
        lines.append(f"views: {names}")
    return base.Item(kind="table", key=f"{bid}/{tid}", title=f"{bname} · {tname}",
                     content="\n".join(lines),
                     url=f"{API}/meta/bases/{bid}/tables/{tid}",
                     tags=("airtable", bname.lower(), tname.lower()))


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the account is readable."""
    answer = _get(c, "/meta/whoami")
    if not isinstance(answer, dict):
        raise base.TokenError("bad_response", "airtable: the answer is not JSON", 502)
    return _text(answer.get("email")) or _text(answer.get("id")) or "Airtable"


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the bases and the schema of their tables, as vault documents."""
    bases, truncated = _bases(c)
    total = 0
    for b in bases:
        if total >= base.MAX_ITEMS:
            truncated = True
            break
        tables = _tables(c, _text(b.get("id")))
        total_tables = len(tables)
        if total_tables > MAX_TABLES:
            tables = tables[:MAX_TABLES]
            truncated = True
        yield _base_item(b, total_tables)
        total += 1
        for t in tables:
            if total >= base.MAX_ITEMS:
                truncated = True
                break
            yield _table_item(b, t)
            total += 1
        if truncated:
            break
    if truncated:
        # More was there than we read: say so, so nothing is pruned as if the
        # set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="airtable", name="Airtable", auth="token", allowed_hosts=("api.airtable.com",),
        description="Bases and table schemas",
        description_es="Bases y esquemas de tablas",
        category="work", brand="#FCB400",
        docs_url="https://airtable.com/create/tokens",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import bases and table schemas into the vault",
                                        base.sync_action("airtable"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de acceso personal de Airtable (Airtable → Configuración de la cuenta → Tokens de acceso personal) con los permisos de lectura de esquema y de datos. Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Airtable.",
    token_help_en="Paste your Airtable personal access token (Airtable → Account settings → Personal access tokens) with the schema and data read scopes. It is stored only in the system keychain. Read-only: nothing is ever written to Airtable.",
))

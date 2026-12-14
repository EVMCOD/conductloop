"""Turso (API token) - read-only: the organizations of the account, their
groups and their databases land in the vault as clean, searchable documents.

The credential is a **Turso API token** (Turso -> Settings -> API Tokens). It
lives only in the OS keychain (``connector_tokens``): it is never written to
the database, never logged, never put in a URL and never pasted into a
document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the organizations of the account (``GET /organizations``), the groups
of each one (``GET /organizations/<org>/groups``) and the databases of each
one (``GET /organizations/<org>/databases``). Turso asks for the groups and
the databases of an organization by its name, so the organizations are read
first: they say which groups and databases belong to whom.
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from .. import connector_registry as registry
from . import base

API = "https://api.turso.tech/v1"
ORGANIZATIONS_PATH = "/organizations"
ORGANIZATIONS_LIMIT = 10          # how many organizations are read
GROUPS_LIMIT = 25                 # how many groups are read per organization
DATABASES_LIMIT = 25              # how many databases are read per organization
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("turso: the API token was rejected (401). Paste a valid Turso API "
            "token (Turso -> Settings -> API Tokens) and make sure it has not "
            "been revoked.")
AUTH_403 = ("turso: the token was accepted but may not read this (403). Make "
            "sure the token belongs to an organization that can read these "
            "resources and that it has not expired.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Turso resource and map its failures to the kit's errors.

    Turso answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "turso: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "turso: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"turso: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"turso: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "turso: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """Turso sends ISO timestamps (``2024-01-20T10:00:00Z``)."""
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
    """The rows of a Turso list, whatever shape the answer comes in.

    Turso answers with a plain list; a list wrapped in an object is read
    too, so a change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        for key in ("data", what, "organizations", "groups", "databases"):
            inner = answer.get(key)
            if isinstance(inner, list):
                rows = inner
                break
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"turso: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _org_ref(row: dict) -> str:
    """How an organization is named in the URL of its groups and databases.

    Turso asks for them by the name of the organization (its slug); the id
    is the fallback when the organization has no slug.
    """
    return _text(row.get("slug")) or _text(row.get("name")) or _text(row.get("id"))


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the organizations
    answer."""
    rows = _rows(_get(c, ORGANIZATIONS_PATH), "organizations")
    for row in rows:
        name = _text(row.get("name")) or _text(row.get("slug"))
        if name:
            return f"Turso ({name})"
    return "Turso"


def _organization_item(row: dict) -> base.Item | None:
    """One organization, as a vault document."""
    oid = _text(row.get("id"))
    name = _text(row.get("name"))
    slug = _text(row.get("slug"))
    if not oid and not name:
        return None
    lines = [f"Turso organization {name or slug or oid}"]
    for label, value in (("id", oid),
                         ("name", name),
                         ("slug", slug),
                         ("created at", _moment(row.get("created_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="organization", key=oid or slug or name,
                     title=name or slug or f"Organization {oid}",
                     content="\n".join(lines),
                     updated=_ts(row.get("created_at")),
                     tags=("turso", "organization"))


def _group_item(row: dict, org: str) -> base.Item | None:
    """One group, as a vault document."""
    gid = _text(row.get("id"))
    name = _text(row.get("name"))
    slug = _text(row.get("slug"))
    if not gid and not name:
        return None
    lines = [f"Turso group {name or slug or gid}"]
    for label, value in (("id", gid),
                         ("name", name),
                         ("slug", slug),
                         ("organization", org),
                         ("database", _text(row.get("database"))),
                         ("created at", _moment(row.get("created_at"))),
                         ("updated at", _moment(row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="group", key=gid or slug or name,
                     title=name or slug or f"Group {gid}",
                     content="\n".join(lines),
                     updated=_ts(row.get("updated_at")) or _ts(row.get("created_at")),
                     tags=("turso", "group"))


def _database_item(row: dict, org: str) -> base.Item | None:
    """One database, as a vault document."""
    did = _text(row.get("id"))
    name = _text(row.get("name"))
    slug = _text(row.get("slug"))
    if not did and not name:
        return None
    lines = [f"Turso database {name or slug or did}"]
    for label, value in (("id", did),
                         ("name", name),
                         ("slug", slug),
                         ("organization", org),
                         ("group", _text(row.get("group"))),
                         ("type", _text(row.get("type"))),
                         ("location", _text(row.get("location"))),
                         ("version", _text(row.get("version"))),
                         ("created at", _moment(row.get("created_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="database", key=did or slug or name,
                     title=name or slug or f"Database {did}",
                     content="\n".join(lines),
                     updated=_ts(row.get("created_at")),
                     tags=("turso", "database"))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the organizations, their groups and their databases, as
    vault documents."""
    organizations = _rows(_get(c, ORGANIZATIONS_PATH), "organizations")
    capped = len(organizations) > ORGANIZATIONS_LIMIT
    for organization in organizations[:ORGANIZATIONS_LIMIT]:
        item = _organization_item(organization)
        if item is not None:
            yield item
        ref = _org_ref(organization)
        if not ref:
            continue
        quoted = quote(ref, safe="")

        groups = _rows(_get(c, f"/organizations/{quoted}/groups"), "groups")
        for group in groups[:GROUPS_LIMIT]:
            item = _group_item(group, ref)
            if item is not None:
                yield item
        if len(groups) > GROUPS_LIMIT:
            capped = True

        databases = _rows(_get(c, f"/organizations/{quoted}/databases"), "databases")
        for database in databases[:DATABASES_LIMIT]:
            item = _database_item(database, ref)
            if item is not None:
                yield item
        if len(databases) > DATABASES_LIMIT:
            capped = True
    if capped:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the organizations, groups and databases into the vault",
                             base.sync_action("turso"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="turso", name="Turso", auth="token",
        allowed_hosts=("api.turso.tech",),
        description="Your Turso organizations, groups and edge databases",
        description_es="Tus organizaciones, grupos y bases de datos edge de Turso",
        category="work", brand="#E8E8E8",
        docs_url="https://docs.turso.tech/api-reference/introduction",
        actions=ACTIONS),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de API de Turso (Turso -> Ajustes -> Tokens de API). Se guarda solo en el llavero del sistema y viaja solo en la cabecera Authorization: Bearer. Solo lectura: nunca se escribe nada en Turso.",
    token_help_en="Paste your Turso API token (Turso -> Settings -> API Tokens). It is stored only in the system keychain and travels only in the Authorization: Bearer header. Read-only: nothing is ever written to Turso.",
))

"""Supabase (Management API personal access token) — read-only: the projects
of the account land in the vault as clean, searchable documents.

The credential is a **Supabase Management API personal access token**: a
token that belongs to one account and to the scopes that account granted.
It lives only in the OS keychain (``connector_tokens``): it is never written
to the database, never logged, never put in a URL and never pasted into a
document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 first projects of the account (id, name, organization, region,
status, database host and version, creation date).
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.supabase.com/v1"
LIMIT = 25                       # how many projects are read

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("supabase: the personal access token was rejected (401). Paste a "
          "valid Supabase Management API token (Supabase → Organization "
          "Settings → Personal Access Tokens) and make sure it is not "
          "revoked."),
    403: ("supabase: the token was accepted but may not read this (403). Give "
          "the token the permission to read the projects it must read, and "
          "make sure it has not expired."),
}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Supabase resource and map its failures to the kit's errors.

    Supabase answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "supabase: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"supabase: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"supabase: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "supabase: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Supabase sends ISO timestamps (``2024-01-15T12:00:00.000Z``)."""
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
    ts = _ts(value)
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")


def _projects(answer: Any) -> list[dict]:
    """The projects of an answer, whatever shape it comes in.

    Supabase answers with a plain list; an object that holds the list under
    a key is read too, so a change of shape upstream does not break the
    sync.
    """
    if isinstance(answer, dict):
        answer = answer.get("projects")
    if not isinstance(answer, list):
        raise base.TokenError("bad_response", "supabase: the projects answer is not a list", 502)
    return [p for p in answer if isinstance(p, dict)]


def _projects_page(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The projects of the account, and whether there were more than we
    read."""
    projects = _all_projects(c)
    return projects[:LIMIT], len(projects) > LIMIT


def _all_projects(c: base.TokenClient) -> list[dict]:
    """Every project the account can read."""
    return _projects(_get(c, "/projects"))


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and Supabase answers."""
    projects = _all_projects(c)
    if projects:
        return f"Supabase ({len(projects)} project{'s' if len(projects) != 1 else ''})"
    return "Supabase (no projects)"


def _project_item(project: dict) -> base.Item:
    """One project, as a vault document."""
    pid = _text(project.get("id"))
    name = _text(project.get("name"))
    organization = _text(project.get("organization_id"))
    region = _text(project.get("region"))
    status = _text(project.get("status"))
    database = project.get("database")
    database = database if isinstance(database, dict) else {}
    host = _text(database.get("host"))
    version = _text(database.get("version"))
    created = _ts(project.get("created_at"))
    lines = [f"Supabase project {pid}"]
    for label, value in (("project id", pid), ("name", name),
                         ("organization", organization), ("region", region),
                         ("status", status), ("database host", host),
                         ("database version", version),
                         ("created", _moment(project.get("created_at")))):
        if value:
            lines.append(f"{label}: {value}")
    tags = ["supabase", "project"]
    for extra in (status, region, organization):
        if extra:
            tags.append(_slug(extra))
    return base.Item(kind="project", key=pid, title=name or f"Project {pid}",
                     content="\n".join(lines),
                     updated=created,
                     tags=tuple(t for t in tags if t))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the projects of the account, as vault documents."""
    projects, more = _projects_page(c)
    for project in projects[:LIMIT]:
        if _text(project.get("id")):
            yield _project_item(project)
    if more:
        # More was there than we read: say so, so nothing is pruned as if the
        # set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="supabase", name="Supabase", auth="token", allowed_hosts=("api.supabase.com",),
        description="Projects of your Supabase organization",
        description_es="Proyectos de tu organización de Supabase",
        category="work", brand="#3ECF8E",
        docs_url="https://supabase.com/docs/guides/platform/access-control",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import projects into the vault",
                                        base.sync_action("supabase"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de acceso personal de la Management API de Supabase (Supabase → Ajustes de la organización → Tokens de acceso personal). El token viaja solo en la cabecera Authorization: Bearer y se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Supabase.",
    token_help_en="Paste your Supabase Management API personal access token (Supabase → Organization Settings → Personal Access Tokens). The token travels only in the Authorization: Bearer header and is stored only in the system keychain. Read-only: nothing is ever written to Supabase.",
))

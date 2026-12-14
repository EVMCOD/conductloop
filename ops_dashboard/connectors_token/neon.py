"""Neon (API token) - read-only: the projects of the account and the branches
of every project land in the vault as clean, searchable documents.

The credential is a **Neon API key** (Neon -> Console -> Account Settings ->
API keys). It lives only in the OS keychain (``connector_tokens``): it is
never written to the database, never logged, never put in a URL and never
pasted into a document.

The key travels in one header, ``Authorization: Bearer <key>``, and nowhere
else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the projects of the account (``GET /projects``) and the branches of
each one (``GET /projects/<id>/branches``). Neon asks for the branches of a
project by its id, so the projects are read first: they say which branches
belong to whom.
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from .. import connector_registry as registry
from . import base

API = "https://console.neon.tech/api/v2"
PROJECTS_PATH = "/projects"
PROJECTS_LIMIT = 25               # how many projects are read
BRANCHES_LIMIT = 15               # how many branches are read per project
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The key is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("neon: the API key was rejected (401). Paste a valid Neon API key "
            "(Neon -> Console -> Account Settings -> API keys) and make sure it "
            "has not been revoked.")
AUTH_403 = ("neon: the key was accepted but may not read this (403). Make "
            "sure the key belongs to an account that can read these projects "
            "and that it has not expired.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Neon resource and map its failures to the kit's errors.

    Neon answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "neon: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "neon: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"neon: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"neon: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "neon: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """Neon sends ISO timestamps (``2024-01-20T10:00:00Z``)."""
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


def _flag(value: Any) -> bool:
    """A boolean flag, whatever shape it comes in.

    Neon answers with a real boolean; a string is read too, so a change of
    shape upstream does not turn an active branch into an inactive one.
    """
    if isinstance(value, bool):
        return value
    return _text(value).lower() == "true"


def _rows(answer: Any, what: str) -> list[dict]:
    """The rows of a Neon list, whatever shape the answer comes in.

    Neon answers with a plain list; a list wrapped in an object is read
    too, so a change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        for key in ("data", what, "projects", "branches"):
            inner = answer.get(key)
            if isinstance(inner, list):
                rows = inner
                break
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"neon: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the projects answer."""
    projects = _rows(_get(c, PROJECTS_PATH), "projects")
    if projects:
        return f"Neon ({len(projects)} project{'s' if len(projects) != 1 else ''})"
    return "Neon (no projects)"


def _project_item(row: dict) -> base.Item | None:
    """One project, as a vault document."""
    pid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not pid and not name:
        return None
    region = _text(row.get("region_id")) or _text(row.get("region"))
    lines = [f"Neon project {name or pid}"]
    for label, value in (("id", pid),
                         ("name", name),
                         ("plan", _text(row.get("plan"))),
                         ("region", region),
                         ("postgres version", _text(row.get("pg_version") or row.get("postgres_version"))),
                         ("created at", _moment(row.get("created_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="project", key=pid or name,
                     title=name or f"Project {pid}",
                     content="\n".join(lines),
                     updated=_ts(row.get("created_at")),
                     tags=("neon", "project"))


def _branch_item(row: dict, project: str) -> base.Item | None:
    """One branch, as a vault document."""
    bid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not bid and not name:
        return None
    lines = [f"Neon branch {name or bid}"]
    for label, value in (("id", bid),
                         ("name", name),
                         ("project", project),
                         ("state", _text(row.get("current_state"))),
                         ("active", "yes" if _flag(row.get("active")) else "no"),
                         ("default branch", "yes" if _flag(row.get("default_branch")) else "no"),
                         ("created at", _moment(row.get("created_at") or row.get("init_at"))),
                         ("last active at", _moment(row.get("last_active_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="branch", key=bid or name,
                     title=name or f"Branch {bid}",
                     content="\n".join(lines),
                     updated=_ts(row.get("last_active_at")) or _ts(row.get("created_at")),
                     tags=("neon", "branch"))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the projects of the account and their branches, as vault
    documents."""
    projects = _rows(_get(c, PROJECTS_PATH), "projects")
    capped = len(projects) > PROJECTS_LIMIT
    for project in projects[:PROJECTS_LIMIT]:
        item = _project_item(project)
        if item is not None:
            yield item
        pid = _text(project.get("id"))
        if not pid:
            continue
        quoted = quote(pid, safe="")
        branches = _rows(_get(c, f"/projects/{quoted}/branches"), "branches")
        for branch in branches[:BRANCHES_LIMIT]:
            item = _branch_item(branch, pid)
            if item is not None:
                yield item
        if len(branches) > BRANCHES_LIMIT:
            capped = True
    if capped:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the projects and their branches into the vault",
                             base.sync_action("neon"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="neon", name="Neon", auth="token",
        allowed_hosts=("console.neon.tech",),
        description="Your Neon projects and the branches of every project",
        description_es="Tus proyectos de Neon y las ramas de cada proyecto",
        category="work", brand="#00E599",
        docs_url="https://neon.com/docs/api/overview",
        actions=ACTIONS),
    # The key travels in one header (``Authorization: Bearer <key>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu clave de API de Neon (Neon -> Consola -> Ajustes de la cuenta -> Claves de API). Se guarda solo en el llavero del sistema y viaja solo en la cabecera Authorization: Bearer. Solo lectura: nunca se escribe nada en Neon.",
    token_help_en="Paste your Neon API key (Neon -> Console -> Account Settings -> API keys). It is stored only in the system keychain and travels only in the Authorization: Bearer header. Read-only: nothing is ever written to Neon.",
))

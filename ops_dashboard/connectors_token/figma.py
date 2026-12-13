"""Figma (Personal Access Token) — read-only: the projects of a team and the
files inside them land in the vault as clean, searchable documents.

The credential is a **Figma Personal Access Token**: a token that belongs to
one account and lasts until the user revokes it. It lives only in the OS
keychain (``connector_tokens``): it is never written to the database, never
logged, never put in a URL and never pasted into a document.

Figma does not want the token in ``Authorization``: it wants it in its own
header, ``X-Figma-Token``. So the connector reads its own credential, keeps
the token in the parts of the credential and sends that header itself. The kit
puts nothing in a URL, and the token travels in exactly one header.

What is synced is a scope, and the scope is the user's choice:

* ``team_id`` — the team whose projects are read
  (``GET /v1/teams/{team_id}/projects``), and inside every project its files
  (``GET /v1/projects/{project_id}/files``).
* ``file_keys`` — a handful of files read one by one
  (``GET /v1/files/{key}/meta``), for the work that lives outside a project.

Both are optional and both are capped, so one sync never walks a whole
account. With neither of them set there is nothing to read and the sync says
so instead of importing nothing quietly.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 first projects of the team, the 25 first files of each of them,
and the 50 files the user named.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from .. import connector_registry as registry
from . import base

API = "https://api.figma.com"
LIMIT = 25                       # how many projects are read
FILES_LIMIT = 25                 # how many files of each project are read
KEYS_LIMIT = 50                  # how many named files are read

# A Figma personal access token: «figd_» and a long random tail. The paste is
# checked here so a wrong paste is refused before anything is stored; the
# value itself is never echoed back in an error.
TOKEN_RE = re.compile(r"^figd_[A-Za-z0-9]{10,}$")

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("figma: the personal access token was rejected (401). Paste a valid "
          "token (Figma → Settings → Security → Personal access tokens) and "
          "make sure it is not revoked."),
    403: ("figma: the token was accepted but may not read this (403). Give "
          "the token the read scopes (file_content:read, file_metadata:read) "
          "and make sure your account has access to the team or the file."),
}
NOT_FOUND = ("figma: not found (404). Check the team id, the project and the "
             "file keys.")


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: the personal access token, and nothing else.

    What the kit gets is the token the connector puts in Figma's own header;
    the credential itself stays in the keychain.
    """
    token = (paste or "").strip()
    if not TOKEN_RE.fullmatch(token):
        raise ValueError("figma: the credential must be a Figma Personal Access "
                         "Token (it starts with «figd_»)")
    return dict(token=token, hosts=())


def _headers(c: base.TokenClient) -> dict[str, str]:
    """The one header the token travels in.

    The token is read from the parts of the credential (the connector put it
    there), never from a URL and never from a second header.
    """
    token = str(c.parts.get("token") or "").strip()
    if not token:
        raise base.TokenError("not_connected", "figma: the token is missing", 409)
    headers = {"Accept": "application/json"}
    headers["X-Figma-Token"] = token
    return headers


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Figma resource and map its failures to the kit's errors.

    Figma answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params, headers=_headers(c))
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", NOT_FOUND, 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "figma: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"figma: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"figma: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "figma: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Figma sends ISO timestamps (``2024-05-01T10:00:00Z``)."""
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


def _day(value: Any) -> str:
    ts = _ts(value)
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d") if ts else ""


def _records(answer: Any, key: str, what: str) -> list[dict]:
    """The records of an answer, whatever shape it comes in.

    Figma answers with a plain list; a wrapped list is read too, so a change
    of shape upstream does not break the sync.
    """
    if isinstance(answer, dict):
        if answer.get("status") not in (None, 200):
            raise base.TokenError("bad_response", f"figma: the {what} answer failed", 502)
        answer = answer.get(key)
    if not isinstance(answer, list):
        raise base.TokenError("bad_response", f"figma: the {what} answer is not a list", 502)
    return [x for x in answer if isinstance(x, dict)]


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and Figma answers."""
    me = _get(c, "/v1/me")
    if not isinstance(me, dict):
        raise base.TokenError("bad_response", "figma: the answer is not a user", 502)
    handle = _text(me.get("handle"))
    email = _text(me.get("email"))
    if handle and email:
        return f"{handle} ({email})"
    return handle or email or "Figma"


def _project_item(project: dict, team_id: str, n_files: int) -> base.Item:
    """One project, as a vault document."""
    pid = _text(project.get("id"))
    name = _text(project.get("name"))
    lines = [f"Figma project {pid}"]
    for label, value in (("name", name), ("team", team_id), ("files", str(n_files) if n_files else "")):
        if value:
            lines.append(f"{label}: {value}")
    title = name or f"Project {pid}"
    return base.Item(kind="project", key=pid, title=title,
                     content="\n".join(lines),
                     url=f"https://www.figma.com/team/{quote(team_id)}/project/{quote(pid)}",
                     tags=("figma", "project"))


def _file_item(file: dict, project_name: str, key: str = "") -> base.Item:
    """One file, as a vault document."""
    fkey = _text(file.get("key")) or key
    name = _text(file.get("name"))
    version = _text(file.get("version"))
    role = _text(file.get("role"))
    updated = _ts(file.get("last_modified") or file.get("lastModified"))
    lines = [f"Figma file {fkey}"]
    for label, value in (("name", name), ("project", project_name), ("version", version),
                         ("role", role), ("updated", _day(updated))):
        if value:
            lines.append(f"{label}: {value}")
    title = " · ".join(p for p in (name, project_name) if p) or f"File {fkey}"
    tags = (["figma", "file"] + ([_slug(project_name)] if project_name else [])
            + ([_slug(role)] if role else []))
    return base.Item(kind="file", key=fkey, title=title,
                     content="\n".join(lines),
                     url=f"https://www.figma.com/file/{quote(fkey)}",
                     updated=updated,
                     tags=tuple(t for t in tags if t))


def _team_projects(c: base.TokenClient, team_id: str) -> list[dict]:
    """The projects of a team, capped."""
    answer = _get(c, f"/v1/teams/{quote(team_id)}/projects")
    return _records(answer, "projects", "projects")[:LIMIT]


def _project_files(c: base.TokenClient, project_id: str, limit: int) -> list[dict]:
    """The files of a project, capped."""
    answer = _get(c, f"/v1/projects/{quote(project_id)}/files")
    return _records(answer, "files", "files")[:limit]


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the projects of the team and their files, as vault documents."""
    team_id = _text(config.get("team_id"))
    keys = [k for k in (_text(x) for x in (config.get("file_keys") or [])) if k]
    if not team_id and not keys:
        raise base.TokenError("bad_config",
                              "figma: set a team id or some file keys to sync", 400)
    seen: set[str] = set()
    if team_id:
        projects = _team_projects(c, team_id)
        # base.ingest stops at MAX_ITEMS: share the budget out so every
        # project gets its files, not only the first ones.
        per_project = max(1, min(FILES_LIMIT, base.MAX_ITEMS // max(1, len(projects))))
        for project in projects:
            pid = _text(project.get("id"))
            name = _text(project.get("name"))
            try:
                files = _project_files(c, pid, per_project)
            except base.TokenError as e:
                if e.code == "unauthorized":
                    raise
                # This project cannot be read (it is not yours, or it is
                # private): the other ones still can.
                continue
            yield _project_item(project, team_id, len(files))
            for f in files:
                item = _file_item(f, name)
                if item.key in seen:
                    continue
                seen.add(item.key)
                yield item
    for key in keys[:KEYS_LIMIT]:
        if key in seen:
            continue
        meta = _get(c, f"/v1/files/{quote(key)}/meta")
        meta = meta if isinstance(meta, dict) else {}
        seen.add(key)
        yield _file_item(meta, "", key=key)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="figma", name="Figma", auth="token", allowed_hosts=("api.figma.com",),
        description="Projects and design files of your Figma team",
        description_es="Proyectos y archivos de diseño de tu equipo de Figma",
        category="work", brand="#F24E1E",
        docs_url="https://www.figma.com/developers/api",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import projects and files into the vault",
                                        base.sync_action("figma"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The token travels in one header (``X-Figma-Token``) and nowhere else:
    # never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    config_fields=(
        base.ConfigField("team_id", "text", "ID del equipo (opcional)",
                         "Team ID (optional)", pattern=r"\d{1,20}"),
        base.ConfigField("file_keys", "list", "Claves de archivo (una por línea; opcional)",
                         "File keys (one per line; optional)",
                         pattern=r"[A-Za-z0-9]{10,64}", max_items=KEYS_LIMIT),
    ),
    token_help_es="Pega tu token personal de Figma (Figma → Ajustes → Seguridad → Tokens de acceso personal). El token viaja solo en la cabecera X-Figma-Token y se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Figma.",
    token_help_en="Paste your Figma personal access token (Figma → Settings → Security → Personal access tokens). The token travels only in the X-Figma-Token header and is stored only in the system keychain. Read-only: nothing is ever written to Figma.",
))

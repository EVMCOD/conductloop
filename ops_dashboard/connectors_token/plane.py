"""Plane (API key) - read-only: the profile of the account and the projects
of its workspaces land in the vault as clean, searchable documents.

The credential is a **Plane API key** (Plane -> Settings -> API keys). It
lives only in the OS keychain (``connector_tokens``): it is never written to
the database, never logged, never put in a URL and never pasted into a
document.

Plane does not want the key in an ``Authorization`` header: it wants a header
of its own, ``X-API-Key``. So the connector reads its own credential and
sends that header itself: the key travels in one header and nowhere else -
not in the query string, not in a path, not in a body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the profile (``GET /users/me/``), the workspaces of the account
(``GET /workspaces/``) and the projects of every one of them
(``GET /workspaces/<slug>/projects/``). Plane asks for the projects of a
workspace by its slug, so the workspaces are read first: they say which
projects belong to whom.
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from .. import connector_registry as registry
from . import base

API = "https://api.plane.so/api/v1"
KEY_HEADER = "X-API-Key"          # the header Plane wants the key in
ME_PATH = "/users/me/"
WORKSPACES_PATH = "/workspaces/"
WORKSPACES_LIMIT = 3              # how many workspaces are read
PROJECTS_LIMIT = 25               # how many projects are read per workspace
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The key is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("plane: the API key was rejected (401). Paste a valid Plane API "
            "key (Plane -> Settings -> API keys) and make sure it has not "
            "been revoked.")
AUTH_403 = ("plane: the key was accepted but may not read this (403). Check "
            "that the key belongs to this workspace and that it has not been "
            "revoked.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: the Plane API key, and nothing else.

    What the kit gets is the key the ``X-API-Key`` header is built from. The
    credential itself stays in the keychain; only the header travels. Nothing
    from the paste is echoed back - the message says what is wrong, never
    what was pasted.
    """
    raw = (paste or "").strip()
    if not raw:
        raise ValueError("plane: paste the Plane API key")
    if any(ch.isspace() for ch in raw):
        raise ValueError("plane: paste the Plane API key without spaces")
    if len(raw) > 512:
        raise ValueError("plane: the Plane API key is too long")
    return dict(api_key=raw)


def _headers(c: base.TokenClient) -> dict[str, str]:
    """The headers the key travels in.

    The key is read from the parts of the credential (the connector put it
    there), never from a URL and never from a second header.
    """
    key = str(c.parts.get("api_key") or "").strip()
    if not key:
        raise base.TokenError("not_connected", "plane: the API key is missing", 409)
    headers = dict()
    headers[KEY_HEADER] = key
    headers["Accept"] = "application/json"
    return headers


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Plane resource and map its failures to the kit's errors.

    Plane answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params, headers=_headers(c))
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "plane: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "plane: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"plane: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"plane: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "plane: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _label(value: Any) -> str:
    """A name, whatever shape the provider sends it in.

    Some fields arrive as a plain string and some as an object with a
    ``name``; both have to read as a name in a document.
    """
    if isinstance(value, dict):
        for key in ("name", "display_name", "title", "id"):
            inner = _text(value.get(key))
            if inner:
                return inner
        return ""
    return _text(value)


def _ts(value: Any) -> int:
    """Plane sends ISO timestamps (``2024-01-20T10:00:00Z``)."""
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
    """The rows of a Plane list, whatever shape the answer comes in.

    Plane answers with the rows under ``results`` (its paginated envelope) or
    under ``data``; a plain list is read too, so a change of shape upstream
    does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        for key in ("results", "data", what):
            inner = answer.get(key)
            if isinstance(inner, list):
                rows = inner
                break
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"plane: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _one(answer: Any) -> dict:
    """The row of a one-item answer (the profile), whatever shape it has."""
    if isinstance(answer, dict):
        for key in ("results", "data"):
            inner = answer.get(key)
            if isinstance(inner, list):
                for row in inner:
                    if isinstance(row, dict):
                        return row
                return {}
            if isinstance(inner, dict):
                return inner
        return answer
    return {}


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the profile answers."""
    user = _one(_get(c, ME_PATH))
    name = _text(user.get("display_name"))
    if not name:
        name = " ".join(x for x in (_text(user.get("first_name")), _text(user.get("last_name"))) if x)
    return f"Plane ({name})" if name else "Plane"


def _user_item(answer: Any) -> base.Item | None:
    """The profile, as a vault document."""
    user = _one(answer)
    uid = _text(user.get("id"))
    name = _text(user.get("display_name"))
    if not name:
        name = " ".join(x for x in (_text(user.get("first_name")), _text(user.get("last_name"))) if x)
    email = _text(user.get("email"))
    if not uid and not name:
        return None
    lines = [f"Plane user {name or uid}"]
    for label, value in (("id", uid),
                         ("name", name),
                         ("email", email),
                         ("created at", _moment(user.get("created_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="user", key=uid or name, title=name or f"User {uid}",
                     content="\n".join(lines),
                     updated=_ts(user.get("created_at")),
                     tags=("plane", "user"))


def _project_item(row: dict) -> base.Item | None:
    """One project, as a vault document."""
    pid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not pid and not name:
        return None
    workspace = _label(row.get("workspace_detail") or row.get("workspace"))
    lines = [f"Plane project {name or pid}"]
    for label, value in (("id", pid),
                         ("name", name),
                         ("description", _text(row.get("description"))),
                         ("state", _text(row.get("state"))),
                         ("workspace", workspace),
                         ("lead", _label(row.get("lead_detail") or row.get("lead"))),
                         ("created at", _moment(row.get("created_at"))),
                         ("updated at", _moment(row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="project", key=pid or name, title=name or f"Project {pid}",
                     content="\n".join(lines),
                     updated=_ts(row.get("updated_at")) or _ts(row.get("created_at")),
                     tags=("plane", "project"))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the profile, the workspaces and their projects, as vault
    documents."""
    answer = _get(c, ME_PATH)
    item = _user_item(answer)
    if item is not None:
        yield item

    workspaces = _rows(_get(c, WORKSPACES_PATH), "workspaces")
    capped = False
    for workspace in workspaces[:WORKSPACES_LIMIT]:
        slug = _text(workspace.get("slug"))
        if not slug:
            continue
        rows = _rows(_get(c, f"/workspaces/{quote(slug, safe='')}/projects/"), "projects")
        for row in rows[:PROJECTS_LIMIT]:
            item = _project_item(row)
            if item is not None:
                yield item
        if len(rows) >= PROJECTS_LIMIT:
            capped = True
    if len(workspaces) > WORKSPACES_LIMIT or capped:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the profile and the projects into the vault",
                             base.sync_action("plane"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="plane", name="Plane", auth="token",
        allowed_hosts=("api.plane.so",),
        description="Your Plane profile and the projects of your workspaces",
        description_es="Tu perfil de Plane y los proyectos de tus espacios de trabajo",
        category="work", brand="#3F76FF",
        docs_url="https://developers.plane.so/api-reference/introduction",
        actions=ACTIONS),
    # The key travels in Plane's own header (``X-API-Key``), not in
    # ``Authorization``: the connector reads its own credential and the kit
    # sends no header of its own, so the secret is in one place and in no URL.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu clave de API de Plane (Plane -> Ajustes -> Claves de API). Se guarda solo en el llavero del sistema y viaja solo en la cabecera X-API-Key. Solo lectura: nunca se escribe nada en Plane.",
    token_help_en="Paste your Plane API key (Plane -> Settings -> API keys). It is stored only in the system keychain and travels only in the X-API-Key header. Read-only: nothing is ever written to Plane.",
))

"""LaunchDarkly (personal access token) - read-only: the projects of your
workspace and their feature flags land in the vault as clean, searchable
documents.

The credential is a **LaunchDarkly personal access token** (LaunchDarkly ->
Account settings -> Personal access tokens). It lives only in the OS
keychain (``connector_tokens``): it is never written to the database, never
logged, never put in a URL and never pasted into a document.

LaunchDarkly does not want the token in ``Authorization: Bearer``: it wants
the token alone in ``Authorization``. So the connector keeps the token in the
parts of the credential and sends that header itself. The kit puts nothing
in a URL, and the token travels in exactly one header.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the projects (``GET /api/v2/projects``) and the feature flags of each
of them (``GET /api/v2/flags/{project_key}``).
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from .. import connector_registry as registry
from . import base

API = "https://app.launchdarkly.com/api/v2"
PROJECTS_LIMIT = 25             # how many projects are read
FLAGS_LIMIT = 25                # how many flags of a project are read
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("launchdarkly: the personal access token was rejected (401). "
            "Paste a valid LaunchDarkly token (LaunchDarkly -> Account "
            "settings -> Personal access tokens) and make sure it has not "
            "been revoked.")
AUTH_403 = ("launchdarkly: the token was accepted but may not read this "
            "(403). Check that the token belongs to this environment and "
            "that it can read the projects.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: the personal access token, and nothing else.

    What the kit gets is the token the connector puts in LaunchDarkly's own
    header; the credential itself stays in the keychain.
    """
    token = (paste or "").strip()
    if not token:
        raise ValueError("launchdarkly: the credential must be a personal "
                         "access token")
    return dict(token=token, hosts=())


def _headers(c: base.TokenClient) -> dict[str, str]:
    """The one header the token travels in.

    The token is read from the parts of the credential (the connector put it
    there), never from a URL and never from a second header.
    """
    token = str(c.parts.get("token") or "").strip()
    if not token:
        raise base.TokenError("not_connected", "launchdarkly: the token is missing", 409)
    headers = {"Accept": "application/json"}
    headers["Authorization"] = token
    return headers


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a LaunchDarkly resource and map its failures to the kit's errors.

    LaunchDarkly answers with a JSON body and a status code; the kit speaks
    in error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params, headers=_headers(c))
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "launchdarkly: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "launchdarkly: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"launchdarkly: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"launchdarkly: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "launchdarkly: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """LaunchDarkly sends milliseconds since the epoch."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value / 1000)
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


def _items(answer: Any, what: str) -> list[dict]:
    """The items of a LaunchDarkly answer, whatever shape it comes in.

    LaunchDarkly answers with the rows under ``items``; a plain list is read
    too, so a change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get("items")
        if rows is None:
            rows = answer.get(what)
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"launchdarkly: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the projects answer."""
    projects = _items(_get(c, "/projects"), "projects")
    if not projects:
        return "LaunchDarkly"
    return f"LaunchDarkly ({len(projects)} projects)"


def _project_item(row: dict) -> base.Item | None:
    """One project, as a vault document."""
    key = _text(row.get("key"))
    name = _text(row.get("name"))
    if not key and not name:
        return None
    lines = [f"LaunchDarkly project {key or name}"]
    for label, value in (("key", key),
                         ("name", name),
                         ("description", _text(row.get("description"))),
                         ("created at", _moment(row.get("createdAt")))):
        if value:
            lines.append(f"{label}: {value}")
    title = name or f"Project {key}"
    return base.Item(kind="project", key=key or name, title=title,
                     content="\n".join(lines),
                     url=f"https://app.launchdarkly.com/projects/{quote(key)}" if key else "",
                     updated=_ts(row.get("createdAt")),
                     tags=tuple(t for t in ("launchdarkly", "project") if t)[:10])


def _flag_item(row: dict, project_key: str) -> base.Item | None:
    """One feature flag, as a vault document."""
    key = _text(row.get("key"))
    name = _text(row.get("name"))
    if not key and not name:
        return None
    tags = row.get("tags")
    tags = [_text(t) for t in tags] if isinstance(tags, list) else []
    kind = _text(row.get("kind"))
    lines = [f"LaunchDarkly flag {key or name}"]
    for label, value in (("key", key),
                         ("name", name),
                         ("project", project_key),
                         ("kind", kind),
                         ("description", _text(row.get("description"))),
                         ("tags", ", ".join(t for t in tags if t)),
                         ("archived", _yes(row.get("archived"))),
                         ("created at", _moment(row.get("creationDate"))),
                         ("last modified at", _moment(row.get("lastModifiedDate")))):
        if value:
            lines.append(f"{label}: {value}")
    title = name or f"Flag {key}"
    return base.Item(kind="flag", key=f"{project_key}/{key}" if key else name, title=title,
                     content="\n".join(lines),
                     url=(f"https://app.launchdarkly.com/projects/{quote(project_key)}/flags/{quote(key)}"
                          if project_key and key else ""),
                     updated=_ts(row.get("lastModifiedDate")) or _ts(row.get("creationDate")),
                     tags=tuple(t for t in ("launchdarkly", "flag", kind.lower()) if t)[:10])


def _yes(value: Any) -> str:
    """A flag, as a word a document can be searched for."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    return _text(value)


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the projects and their feature flags, as vault
    documents."""
    answer = _get(c, "/projects")
    rows = _items(answer, "projects")
    for row in rows[:PROJECTS_LIMIT]:
        item = _project_item(row)
        if item is not None:
            yield item
    if len(rows) >= PROJECTS_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL
    for row in rows[:PROJECTS_LIMIT]:
        project_key = _text(row.get("key"))
        if not project_key:
            continue
        flags = _get(c, f"/flags/{quote(project_key)}")
        flag_rows = _items(flags, "flags")
        for flag in flag_rows[:FLAGS_LIMIT]:
            item = _flag_item(flag, project_key)
            if item is not None:
                yield item
        if len(flag_rows) >= FLAGS_LIMIT:
            yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the projects and their feature flags into the vault",
                             base.sync_action("launchdarkly"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="launchdarkly", name="LaunchDarkly", auth="token",
        allowed_hosts=("app.launchdarkly.com",),
        description="Your LaunchDarkly projects and their feature flags",
        description_es="Tus proyectos de LaunchDarkly y sus feature flags",
        category="work", brand="#3D3D3D",
        docs_url="https://launchdarkly.com/docs/home/api/api-v2",
        actions=ACTIONS),
    # The token travels in one header (``Authorization: <token>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync,
    credential=credential,
    token_help_es="Pega tu token personal de LaunchDarkly (LaunchDarkly -> Ajustes de la cuenta -> Tokens de acceso personal). El token viaja solo en la cabecera Authorization y se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en LaunchDarkly.",
    token_help_en="Paste your LaunchDarkly personal access token (LaunchDarkly -> Account settings -> Personal access tokens). The token travels only in the Authorization header and is stored only in the system keychain. Read-only: nothing is ever written to LaunchDarkly.",
))

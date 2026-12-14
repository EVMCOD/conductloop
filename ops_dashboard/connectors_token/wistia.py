"""Wistia (API token) - read-only: the account, its projects and its videos
land in the vault as clean, searchable documents.

The credential is a **Wistia API token** (Wistia -> Account settings -> API
tokens). It lives only in the OS keychain (``connector_tokens``): it is never
written to the database, never logged, never put in a URL and never pasted
into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the account (``GET /account.json``), the projects
(``GET /projects.json``) and the medias (``GET /medias.json``).
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.wistia.com/v1"
ACCOUNT_PATH = "/account.json"
PROJECTS_LIMIT = 25              # how many projects are read
MEDIAS_LIMIT = 25                # how many medias are read
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("wistia: the API token was rejected (401). Paste a valid Wistia "
            "API token (Wistia -> Account settings -> API tokens) and make "
            "sure it has not been revoked.")
AUTH_403 = ("wistia: the token was accepted but may not read this (403). "
            "Check that the token belongs to this account and that it has "
            "not been revoked.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Wistia resource and map its failures to the kit's errors.

    Wistia answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "wistia: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "wistia: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"wistia: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"wistia: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "wistia: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """Wistia sends ISO timestamps (``2024-01-20T10:00:00Z``) or seconds."""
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
    """The rows of a Wistia list, whatever shape the answer comes in.

    Wistia answers with an object whose rows sit under the name of the
    resource (``projects``, ``medias``); a plain list is read too, so a
    change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get(what)
        if rows is None:
            rows = answer.get("data")
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"wistia: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _account(answer: Any) -> dict:
    """The account, whether Wistia nests it or not."""
    if isinstance(answer, dict):
        inner = answer.get("account")
        if isinstance(inner, dict):
            return inner
        return answer
    return {}


def _duration(value: Any) -> str:
    """A length in seconds, as minutes and seconds."""
    if value is None or isinstance(value, bool):
        return ""
    try:
        seconds = int(float(value))
    except (TypeError, ValueError):
        return ""
    if seconds <= 0:
        return ""
    return f"{seconds // 60}:{seconds % 60:02d}"


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the account answers."""
    account = _account(_get(c, ACCOUNT_PATH))
    name = _text(account.get("name"))
    return f"Wistia ({name})" if name else "Wistia"


def _account_item(account: dict) -> base.Item | None:
    """The account, as a vault document."""
    aid = _text(account.get("id")) or _text(account.get("account_id"))
    name = _text(account.get("name"))
    if not aid and not name:
        return None
    lines = [f"Wistia account {name or aid}"]
    for label, value in (("id", aid),
                         ("name", name),
                         ("plan", _text(account.get("plan"))),
                         ("created at", _moment(account.get("created")
                                                or account.get("created_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="account", key=aid or name, title=name or f"Account {aid}",
                     content="\n".join(lines),
                     updated=_ts(account.get("created") or account.get("created_at")),
                     tags=("wistia", "account"))


def _project_item(row: dict) -> base.Item | None:
    """One project, as a vault document."""
    pid = _text(row.get("id")) or _text(row.get("hash"))
    name = _text(row.get("name"))
    if not pid and not name:
        return None
    videos = row.get("num_videos")
    if videos is None:
        videos = row.get("videos_count")
    lines = [f"Wistia project {name or pid}"]
    for label, value in (("id", pid),
                         ("name", name),
                         ("description", _text(row.get("description"))),
                         ("videos", _text(videos)),
                         ("created at", _moment(row.get("created")
                                                or row.get("created_at"))),
                         ("updated at", _moment(row.get("updated")
                                                or row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="project", key=pid or name, title=name or f"Project {pid}",
                     content="\n".join(lines),
                     updated=_ts(row.get("updated") or row.get("updated_at"))
                     or _ts(row.get("created") or row.get("created_at")),
                     tags=("wistia", "project"))


def _media_item(row: dict, projects: dict[str, str]) -> base.Item | None:
    """One media (a video), as a vault document."""
    mid = _text(row.get("id")) or _text(row.get("media_id"))
    title = _text(row.get("title")) or _text(row.get("name"))
    if not mid and not title:
        return None
    project_id = _text(row.get("project_id"))
    lines = [f"Wistia media {title or mid}"]
    for label, value in (("id", mid),
                         ("title", title),
                         ("project", projects.get(project_id, "") or project_id),
                         ("duration", _duration(row.get("duration"))),
                         ("created at", _moment(row.get("created_at")
                                                or row.get("created"))),
                         ("updated at", _moment(row.get("updated_at")
                                                or row.get("updated")))):
        if value:
            lines.append(f"{label}: {value}")
    url = _text(row.get("url") or row.get("embed_url"))
    return base.Item(kind="media", key=mid or title, title=title or f"Media {mid}",
                     content="\n".join(lines),
                     url=url if url.startswith("https://") else "",
                     updated=_ts(row.get("updated_at") or row.get("updated"))
                     or _ts(row.get("created_at") or row.get("created")),
                     tags=("wistia", "media", "video"))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the account, its projects and its medias, as vault
    documents."""
    account = _account(_get(c, ACCOUNT_PATH))
    item = _account_item(account)
    if item is not None:
        yield item

    rows = _rows(_get(c, "/projects.json"), "projects")
    projects: dict[str, str] = {}
    for row in rows[:PROJECTS_LIMIT]:
        item = _project_item(row)
        if item is not None:
            yield item
        pid = _text(row.get("id")) or _text(row.get("hash"))
        if pid:
            projects[pid] = _text(row.get("name")) or pid
    if len(rows) >= PROJECTS_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    rows = _rows(_get(c, "/medias.json"), "medias")
    for row in rows[:MEDIAS_LIMIT]:
        item = _media_item(row, projects)
        if item is not None:
            yield item
    if len(rows) >= MEDIAS_LIMIT:
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the account, its projects and its videos into the vault",
                             base.sync_action("wistia"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="wistia", name="Wistia", auth="token", allowed_hosts=("api.wistia.com",),
        description="Your Wistia account, its video projects and the videos in them",
        description_es="Tu cuenta de Wistia, sus proyectos de vídeo y los vídeos que contienen",
        category="work", brand="#4A90D9",
        docs_url="https://developers.wistia.com/docs/data-api",
        actions=ACTIONS),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de API de Wistia (Wistia -> Ajustes de la cuenta -> Tokens de API). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Wistia.",
    token_help_en="Paste your Wistia API token (Wistia -> Account settings -> API tokens). It is stored only in the system keychain. Read-only: nothing is ever written to Wistia.",
))

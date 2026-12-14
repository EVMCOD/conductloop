"""Vimeo (personal access token) - read-only: your account, your recent
videos and your folders land in the vault as clean, searchable documents.

The credential is a **Vimeo personal access token** (Vimeo -> Settings ->
Authentication -> Personal access tokens). It lives only in the OS keychain
(``connector_tokens``): it is never written to the database, never logged,
never put in a URL and never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the account (``GET /me``), the recent videos
(``GET /users/{id}/videos``), the folders (``GET /users/{id}/folders``) and
the projects (``GET /users/{id}/projects``).
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from .. import connector_registry as registry
from . import base

API = "https://api.vimeo.com"
VIDEOS_LIMIT = 25               # how many videos are read
FOLDERS_LIMIT = 25              # how many folders are read
PROJECTS_LIMIT = 25             # how many projects are read
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("vimeo: the personal access token was rejected (401). Paste a "
            "valid Vimeo token (Vimeo -> Settings -> Authentication -> "
            "Personal access tokens) and make sure it has not been revoked.")
AUTH_403 = ("vimeo: the token was accepted but may not read this (403). "
            "Check that the token has the read scopes it needs and that it "
            "belongs to this account.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _answer(r: Any) -> Any:
    """The JSON of a Vimeo answer, with its failures mapped to the kit's
    errors.

    Vimeo answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "vimeo: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "vimeo: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"vimeo: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"vimeo: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "vimeo: the answer is not JSON", 502) from None


def _get(c: base.TokenClient, path: str, params: dict | None = None,
         allow_forbidden: bool = False) -> Any:
    """GET a Vimeo resource and read the answer.

    ``allow_forbidden`` is for the resources a token may legitimately not
    see (the projects of an account that belongs to no team): there the
    answer is no rows, not a broken connection.
    """
    r = c.request("GET", API + path, params=params)
    if allow_forbidden and r.status_code == 403:
        return []
    return _answer(r)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """Vimeo sends ISO timestamps (``2024-02-05T09:00:00+00:00``)."""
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


def _duration(value: Any) -> str:
    """A length in seconds, as minutes and seconds."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return _text(value)
    total = int(value)
    hours, rest = divmod(total, 3600)
    minutes, seconds = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {seconds:02d}s"
    return f"{minutes}:{seconds:02d}"


def _rows(answer: Any, what: str) -> list[dict]:
    """The rows of a Vimeo list, whatever shape the answer comes in.

    Vimeo answers with the rows under ``data``; a plain list is read too, so
    a change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get("data")
        if rows is None:
            rows = answer.get(what)
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"vimeo: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _more_pages(answer: Any) -> bool:
    """Whether there are more rows than the page that was read.

    Vimeo answers with the next page under ``paging``: a next page means
    there is more behind, so nothing is pruned as if the set were complete.
    """
    if not isinstance(answer, dict):
        return False
    paging = answer.get("paging")
    return bool(isinstance(paging, dict) and paging.get("next"))


def _id(uri: Any) -> str:
    """The id of a Vimeo resource, out of its uri.

    Vimeo answers with a uri like ``/videos/987654321``; the last piece of
    it is the id, and the id is what names the document in the vault.
    """
    s = _text(uri)
    if not s:
        return ""
    return s.rstrip("/").rsplit("/", 1)[-1]


def _user_id(me: dict) -> str:
    """The id of the account, out of its uri or its link."""
    uri = _text(me.get("uri"))
    if uri:
        return uri.rstrip("/").rsplit("/", 1)[-1]
    link = _text(me.get("link"))
    if link:
        return link.rstrip("/").rsplit("/", 1)[-1]
    return ""


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the account answers."""
    me = _get(c, "/me")
    if not isinstance(me, dict):
        raise base.TokenError("bad_response", "vimeo: the answer is not an account", 502)
    name = _text(me.get("name"))
    return f"Vimeo ({name})" if name else "Vimeo"


def _video_item(row: dict) -> base.Item | None:
    """One video, as a vault document."""
    uri = _text(row.get("uri"))
    vid = _id(uri)
    name = _text(row.get("name"))
    if not uri and not name:
        return None
    stats = row.get("stats")
    stats = stats if isinstance(stats, dict) else {}
    privacy = row.get("privacy")
    privacy = privacy if isinstance(privacy, dict) else {}
    link = _text(row.get("link"))
    lines = [f"Vimeo video {vid or name}"]
    for label, value in (("name", name),
                         ("length", _duration(row.get("duration"))),
                         ("plays", _text(stats.get("plays"))),
                         ("likes", _text(stats.get("likes"))),
                         ("downloads", _text(stats.get("downloads"))),
                         ("visibility", _text(privacy.get("view"))),
                         ("created at", _moment(row.get("created_time"))),
                         ("link", link)):
        if value:
            lines.append(f"{label}: {value}")
    title = name or f"Video {vid}"
    return base.Item(kind="video", key=vid or name, title=title,
                     content="\n".join(lines),
                     url=link if link.startswith("https://") else "",
                     updated=_ts(row.get("created_time")),
                     tags=tuple(t for t in ("vimeo", "video") if t)[:10])


def _folder_item(row: dict) -> base.Item | None:
    """One folder, as a vault document."""
    uri = _text(row.get("uri"))
    fid = _id(uri)
    name = _text(row.get("name"))
    if not uri and not name:
        return None
    privacy = row.get("privacy")
    privacy = privacy if isinstance(privacy, dict) else {}
    lines = [f"Vimeo folder {fid or name}"]
    for label, value in (("name", name),
                         ("visibility", _text(privacy.get("view"))),
                         ("created at", _moment(row.get("created_time")))):
        if value:
            lines.append(f"{label}: {value}")
    title = name or f"Folder {fid}"
    return base.Item(kind="folder", key=fid or name, title=title,
                     content="\n".join(lines),
                     updated=_ts(row.get("created_time")),
                     tags=tuple(t for t in ("vimeo", "folder") if t)[:10])


def _project_item(row: dict) -> base.Item | None:
    """One project, as a vault document."""
    uri = _text(row.get("uri"))
    pid = _id(uri)
    name = _text(row.get("name"))
    if not uri and not name:
        return None
    lines = [f"Vimeo project {pid or name}"]
    for label, value in (("name", name),
                         ("created at", _moment(row.get("created_time")))):
        if value:
            lines.append(f"{label}: {value}")
    title = name or f"Project {pid}"
    return base.Item(kind="project", key=pid or name, title=title,
                     content="\n".join(lines),
                     updated=_ts(row.get("created_time")),
                     tags=tuple(t for t in ("vimeo", "project") if t)[:10])


def _projects(c: base.TokenClient, user_id: str) -> list[dict]:
    """The projects of the account, or none when they cannot be seen.

    Vimeo only shows the projects of an account that belongs to a team; a
    personal token gets 403 there. That is not a broken token: the videos
    and the folders are still worth reading.
    """
    return _rows(_get(c, f"/users/{quote(user_id)}/projects", allow_forbidden=True), "projects")


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the account, the recent videos, the folders and the
    projects, as vault documents."""
    me = _get(c, "/me")
    me = me if isinstance(me, dict) else {}
    user_id = _user_id(me)
    if not user_id:
        raise base.TokenError("bad_response", "vimeo: the account has no id", 502)

    answer = _get(c, f"/users/{quote(user_id)}/videos")
    rows = _rows(answer, "videos")
    for row in rows[:VIDEOS_LIMIT]:
        item = _video_item(row)
        if item is not None:
            yield item
    if _more_pages(answer) or len(rows) >= VIDEOS_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    answer = _get(c, f"/users/{quote(user_id)}/folders")
    rows = _rows(answer, "folders")
    for row in rows[:FOLDERS_LIMIT]:
        item = _folder_item(row)
        if item is not None:
            yield item
    if _more_pages(answer) or len(rows) >= FOLDERS_LIMIT:
        yield base.PARTIAL

    rows = _projects(c, user_id)
    for row in rows[:PROJECTS_LIMIT]:
        item = _project_item(row)
        if item is not None:
            yield item
    if len(rows) >= PROJECTS_LIMIT:
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import your videos, folders and projects into the vault",
                             base.sync_action("vimeo"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="vimeo", name="Vimeo", auth="token", allowed_hosts=("api.vimeo.com",),
        description="Your Vimeo account, recent videos, folders and projects",
        description_es="Tu cuenta de Vimeo, los vídeos recientes, las carpetas y los proyectos",
        category="work", brand="#1AB7EA",
        docs_url="https://developer.vimeo.com/api",
        actions=ACTIONS),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token personal de Vimeo (Vimeo -> Ajustes -> Autenticación -> Tokens de acceso personal). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Vimeo.",
    token_help_en="Paste your Vimeo personal access token (Vimeo -> Settings -> Authentication -> Personal access tokens). It is stored only in the system keychain. Read-only: nothing is ever written to Vimeo.",
))

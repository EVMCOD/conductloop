"""Dropbox (access token) — read-only: the files and folders the account can
reach land in the vault as clean, searchable documents.

The credential is a **Dropbox access token**: a token that belongs to one
account and to the scopes that account granted. It lives only in the OS
keychain (``connector_tokens``): it is never written to the database, never
logged, never put in a URL and never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``. Dropbox speaks in POST even for a read (``files/list_folder``
is a read that arrives as a POST), so every request this file sends is a
read: the fixtures say so and no request of this connector writes upstream.

Sync: the files and folders Dropbox lists for the account (name, path, kind,
size and when the server last modified them), as clean documents.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.dropboxapi.com"
FILES_LIMIT = 25                 # how many entries are read

# The read: the root of the account, not recursive, and at most this many
# entries. Dropbox answers with a cursor when there is more behind.
LIST_FOLDER_BODY = {"path": "", "recursive": False, "limit": FILES_LIMIT}

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("dropbox: the access token was rejected (401). Paste a valid "
          "Dropbox access token (Dropbox → Settings → Apps → Access tokens) "
          "and make sure it is not revoked or expired."),
    403: ("dropbox: the token was accepted but may not read this (403). "
          "Give the token the permission to read the files it must read, and "
          "make sure it has not expired."),
}


def _post(c: base.TokenClient, path: str, body: Any = None) -> Any:
    """POST a Dropbox call and map its failures to the kit's errors.

    Dropbox is an RPC API: every call is a POST, the arguments travel in a
    JSON body and an endpoint without arguments wants the body ``null``.
    Dropbox answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    payload = b"null" if body is None else json.dumps(body).encode("utf-8")
    r = c.request("POST", API + path, content=payload,
                  headers={"Content-Type": "application/json"})
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "dropbox: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"dropbox: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"dropbox: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "dropbox: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Dropbox sends ISO timestamps (``2024-05-20T11:30:00Z``)."""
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
    """A timestamp, as a readable moment in UTC."""
    ts = _ts(value)
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")


def _entries(answer: Any) -> tuple[list[dict], bool]:
    """The entries of a ``files/list_folder`` answer, and whether there are
    more behind them.

    Dropbox answers with the entries under ``entries`` and a cursor with
    ``has_more`` when there is another page behind: the answer says so, so
    nothing is pruned as if the set were complete.
    """
    items = answer.get("entries") if isinstance(answer, dict) else None
    if not isinstance(items, list):
        raise base.TokenError("bad_response", "dropbox: the answer has no entries", 502)
    rows = [row for row in items if isinstance(row, dict)]
    more = bool(answer.get("has_more")) if isinstance(answer, dict) else False
    return rows, more


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the account answers."""
    answer = _post(c, "/2/users/get_current_account")
    account = answer if isinstance(answer, dict) else {}
    name = account.get("name")
    name = name if isinstance(name, dict) else {}
    label = _text(name.get("display_name")) or _text(account.get("email"))
    return f"Dropbox ({label})" if label else "Dropbox"


def _kind(entry: dict) -> str:
    """The kind of an entry: a file, a folder or nothing we understand."""
    tag = _text(entry.get(".tag")).lower()
    if tag in ("file", "folder"):
        return tag
    return ""


def _parent(path_display: str) -> str:
    """The folder an entry lives in, as a plain name."""
    parent = path_display.rsplit("/", 1)[0].strip("/") if "/" in path_display else ""
    return parent.rsplit("/", 1)[-1] if parent else ""


def _entry_item(entry: dict) -> base.Item | None:
    """One file or folder, as a vault document."""
    kind = _kind(entry)
    name = _text(entry.get("name"))
    path_display = _text(entry.get("path_display"))
    entry_id = _text(entry.get("id"))
    if not kind or (not name and not path_display):
        return None
    title = name or path_display
    size = entry.get("size")
    modified = _text(entry.get("server_modified"))

    lines = [f"Dropbox {kind}: {title}"]
    if name:
        lines.append(f"name: {name}")
    if path_display:
        lines.append(f"path: {path_display}")
    lines.append(f"type: {kind}")
    if isinstance(size, int) and not isinstance(size, bool):
        lines.append(f"size: {size} bytes")
    if modified:
        lines.append(f"last modified: {_moment(modified)}")

    tags = ["dropbox", kind]
    parent = _parent(path_display)
    if parent:
        tags.append(_slug(parent))
    return base.Item(kind=kind, key=entry_id or _slug(path_display or name), title=title,
                     content="\n".join(lines), updated=_ts(modified), tags=tuple(tags))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the files and folders the account can reach."""
    answer = _post(c, "/2/files/list_folder", dict(LIST_FOLDER_BODY))
    entries, more = _entries(answer)
    for entry in entries[:FILES_LIMIT]:
        item = _entry_item(entry)
        if item is not None:
            yield item
    if more or len(entries) >= FILES_LIMIT:
        # There may be more entries behind the ones we read: say so, so
        # nothing is pruned as if the set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="dropbox", name="Dropbox", auth="token", allowed_hosts=("api.dropboxapi.com",),
        description="Cloud files: the files and folders your Dropbox lists",
        description_es="Archivos en la nube: los archivos y carpetas que lista tu Dropbox",
        category="work", brand="#0061FF",
        docs_url="https://www.dropbox.com/developers/documentation/http/documentation",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import files and folders into the vault",
                                        base.sync_action("dropbox"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de acceso de Dropbox (Dropbox → Ajustes → Apps → Tokens de acceso). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Dropbox.",
    token_help_en="Paste your Dropbox access token (Dropbox → Settings → Apps → Access tokens). It is stored only in the system keychain. Read-only: nothing is ever written to Dropbox.",
))


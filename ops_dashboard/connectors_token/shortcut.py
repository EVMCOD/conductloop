"""Shortcut - read-only: the epics of the workspace and the recent stories
land in the vault as clean, searchable documents.

The credential is a **Shortcut API token** (Shortcut -> Settings -> API
tokens). It lives only in the OS keychain (``connector_tokens``): it is
never written to the database, never logged, never put in a URL and never
pasted into a document.

Shortcut does not want the token in ``Authorization``: it wants it in its own
header, ``Shortcut-Token``. So the connector reads its own credential, keeps
the token in the parts of the credential and sends that header itself. The kit
puts nothing in a URL, and the token travels in exactly one header.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the epics of the workspace (what the big piece of work is and what it
is about) and the recent stories (what the work items are, in which state
they are and who owns them). Each one is a small thing: one document per epic
or per story, with the words a person reads.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.app.shortcut.com/api/v3"
EPICS_LIMIT = 25                  # how many epics are read
STORIES_LIMIT = 25                # how many recent stories are read
PAGE_SIZE = 25                    # the page size asked for, in stories
STORY_QUERY = "is:story"          # the search that returns the stories

# The action takes no arguments.
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The shape of a Shortcut API token: a string of letters and digits (and the
# few punctuation characters a base64 tail may carry). Only that shape is
# accepted, so a paste that is not a token is refused before anything is
# stored. The value itself is never echoed back.
TOKEN_RE = re.compile(r"^[A-Za-z0-9._~+/=-]{16,512}$")

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("shortcut: the API token was rejected (401). Paste a valid Shortcut "
          "API token (Shortcut -> Settings -> API tokens) and make sure it is "
          "not revoked."),
    403: ("shortcut: the token was accepted but may not read this (403). "
          "Check that the token belongs to this workspace, that it has not "
          "been revoked and that the workspace can read the epics and the "
          "stories."),
}


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: the Shortcut API token, and nothing else.

    Shortcut takes the token in its own header, so what the kit needs is the
    token itself and no ``Authorization`` header at all. The credential stays
    in the keychain; only the header travels. Nothing from the paste is
    echoed back - the message says what is wrong, never what was pasted.
    """
    token = (paste or "").strip()
    if not token:
        raise ValueError("shortcut: paste your Shortcut API token")
    if not TOKEN_RE.fullmatch(token):
        raise ValueError("shortcut: that does not look like a Shortcut API token")
    return dict(token=token)


def _headers(c: base.TokenClient) -> dict[str, str]:
    """The one header the token travels in.

    The token is read from the parts of the credential (the connector put it
    there), never from a URL and never from a second header.
    """
    token = str(c.parts.get("token") or "").strip()
    if not token:
        raise base.TokenError("not_connected", "shortcut: the API token is missing", 409)
    return {"Accept": "application/json", "Shortcut-Token": token}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Shortcut resource and map its failures to the kit's errors.

    Shortcut answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params, headers=_headers(c))
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "shortcut: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"shortcut: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"shortcut: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "shortcut: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Shortcut sends ISO timestamps (``2024-05-02T09:00:00Z``)."""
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


def _day(value: Any) -> str:
    """A date, as a person reads it (``2024-05-02``)."""
    s = _text(value)
    if not s:
        return ""
    return s[:10]


def _state(story: dict) -> str:
    """The state of a story, said the way Shortcut says it.

    Shortcut sends the name of the state next to the story; the object of
    the state is read too, so a change upstream does not break the sync.
    """
    name = _text(story.get("workflow_state_name"))
    if name:
        return name
    state = story.get("workflow_state")
    if isinstance(state, dict):
        return _text(state.get("name"))
    return _text(state)


def _rows(answer: Any, what: str) -> list[dict]:
    """The rows of an answer, whatever shape it comes in.

    Shortcut answers with a plain list for the epics and with an object
    (``data``) for the search; both shapes are read, so a change upstream
    does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get("data")
        if rows is None:
            rows = answer.get(what)
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"shortcut: the answer is not a list of {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the account answers."""
    me = _get(c, "/member")
    if not isinstance(me, dict):
        raise base.TokenError("bad_response", "shortcut: the answer is not a member", 502)
    name = _text(me.get("name"))
    workspace = me.get("workspace2")
    space = _text(workspace.get("name")) if isinstance(workspace, dict) else ""
    if name and space:
        return f"Shortcut ({name} - {space})"
    return f"Shortcut ({name})" if name else "Shortcut"


def _epic_item(epic: dict) -> base.Item | None:
    """One epic, as a vault document."""
    eid = _text(epic.get("id"))
    name = _text(epic.get("name"))
    if not eid and not name:
        return None
    title = name or f"Epic {eid}"
    lines = [f"Shortcut epic: {title}"]
    for label, value in (("id", eid),
                         ("name", name),
                         ("description", _text(epic.get("description"))),
                         ("created", _moment(epic.get("created_at"))),
                         ("updated", _moment(epic.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="epic", key=eid or _slug(title), title=title,
                     content="\n".join(lines),
                     url=f"https://app.shortcut.com/epic/{eid}" if eid else "",
                     updated=_ts(epic.get("updated_at")),
                     tags=("shortcut", "epic"))


def _story_item(story: dict) -> base.Item | None:
    """One story, as a vault document."""
    sid = _text(story.get("id"))
    name = _text(story.get("name"))
    description = _text(story.get("description"))
    if not sid and not name:
        return None
    title = name or f"Story {sid}"
    state = _state(story)
    owner = _text(story.get("owner_name"))
    estimate = story.get("estimate")
    estimate = (str(int(estimate)) if isinstance(estimate, (int, float))
                and not isinstance(estimate, bool) else "")
    lines = [f"Shortcut story: {title}"]
    for label, value in (("id", sid),
                         ("name", name),
                         ("description", description),
                         ("state", state),
                         ("type", _text(story.get("type"))),
                         ("estimate", estimate),
                         ("owner", owner),
                         ("created", _moment(story.get("created_at"))),
                         ("updated", _moment(story.get("updated_at"))),
                         ("completed", _day(story.get("completed_at")))):
        if value:
            lines.append(f"{label}: {value}")
    doc_tags = ["shortcut", "story"]
    if state:
        doc_tags.append(_slug(state))
    if owner:
        doc_tags.append(_slug(owner))
    url = _text(story.get("app_url")) or _text(story.get("url"))
    return base.Item(kind="story", key=sid or _slug(title), title=title,
                     content="\n".join(lines),
                     url=url if url.startswith("https://") else "",
                     updated=_ts(story.get("updated_at")),
                     tags=tuple(t for t in doc_tags if t)[:10])


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the epics of the workspace and the recent stories."""
    epics = _rows(_get(c, "/epics"), "epics")
    for epic in epics[:EPICS_LIMIT]:
        item = _epic_item(epic)
        if item is not None:
            yield item
    if len(epics) > EPICS_LIMIT:
        # There are more epics than the ones read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    answer = _get(c, "/search/stories", {"query": STORY_QUERY, "page_size": PAGE_SIZE})
    stories = _rows(answer, "stories")
    for story in stories[:STORIES_LIMIT]:
        item = _story_item(story)
        if item is not None:
            yield item
    if len(stories) > STORIES_LIMIT or (isinstance(answer, dict) and answer.get("next")):
        # There are more stories than the ones read (the search says there is
        # a next page): say so, so nothing is pruned as if the set were
        # complete.
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import epics and stories into the vault",
                             base.sync_action("shortcut"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="shortcut", name="Shortcut", auth="token",
        allowed_hosts=("api.app.shortcut.com",),
        description="Your Shortcut epics and stories",
        description_es="Tus epics e historias de Shortcut",
        category="work", brand="#4A154B",
        docs_url="https://api.app.shortcut.com/docs",
        actions=ACTIONS),
    # The token travels in Shortcut's own header (``Shortcut-Token``), not in
    # ``Authorization``: the connector reads its own credential and the kit
    # sends no header of its own, so the secret is in one place and in no URL.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu token de API de Shortcut (Shortcut -> Ajustes -> Tokens de API). Se guarda solo en el llavero del sistema y viaja solo en la cabecera Shortcut-Token. Solo lectura: nunca se escribe nada en Shortcut.",
    token_help_en="Paste your Shortcut API token (Shortcut -> Settings -> API tokens). It is stored only in the system keychain and travels only in the Shortcut-Token header. Read-only: nothing is ever written to Shortcut.",
))

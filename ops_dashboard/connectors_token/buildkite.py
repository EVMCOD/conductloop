"""Buildkite - read-only: the recent builds of the pipelines land in the
vault as clean, searchable documents.

The credential is a **Buildkite API Access Token** (Buildkite -> User
settings -> API Access Tokens). It lives only in the OS keychain
(``connector_tokens``): it is never written to the database, never logged,
never put in a URL and never pasted into a document.

Buildkite wants the token in ``Authorization: Bearer <token>``. So the
connector reads its own credential, keeps the token in the parts of the
credential and sends that header itself. The kit puts nothing in a URL, and
the token travels in exactly one header.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the recent builds of the account (the pipeline they belong to, their
number, their branch, their state, the message of the commit and when they
ran). The log of a build is not copied: a vault document is text to read and
search, not a log to render.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.buildkite.com/v2"
PAGE_SIZE = 25                   # the page size asked for, in builds
LIMIT = 25                       # how many recent builds are read

# The action takes no arguments.
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The shape of a Buildkite API access token: a string of letters and digits
# (and the few punctuation characters a token may carry). Only that shape is
# accepted, so a paste that is not a token is refused before anything is
# stored. The value itself is never echoed back.
TOKEN_RE = re.compile(r"^[A-Za-z0-9._~+/=-]{16,512}$")

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("buildkite: the API access token was rejected (401). Paste a valid "
          "Buildkite API access token (Buildkite -> User settings -> API "
          "Access Tokens) and make sure it has not been revoked."),
    403: ("buildkite: the token was accepted but may not read this (403). "
          "Check that the token belongs to this account, that it has not "
          "been revoked and that it can read the builds."),
}


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: the Buildkite API access token, and nothing else.

    What the kit gets is the token itself; the credential stays in the
    keychain and only the header travels. Nothing from the paste is echoed
    back - the message says what is wrong, never what was pasted.
    """
    token = (paste or "").strip()
    if not token:
        raise ValueError("buildkite: paste your Buildkite API access token")
    if not TOKEN_RE.fullmatch(token):
        raise ValueError("buildkite: that does not look like a Buildkite API access token")
    return dict(token=token)


def _headers(c: base.TokenClient) -> dict[str, str]:
    """The one header the token travels in.

    The token is read from the parts of the credential (the connector put it
    there), never from a URL and never from a second header.
    """
    token = str(c.parts.get("token") or "").strip()
    if not token:
        raise base.TokenError("not_connected", "buildkite: the API access token is missing", 409)
    return {"Authorization": "Bearer " + token}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Buildkite resource and map its failures to the kit's errors.

    Buildkite answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params, headers=_headers(c))
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "buildkite: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"buildkite: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"buildkite: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "buildkite: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Buildkite sends ISO timestamps (``2024-05-02T09:00:00.000Z``)."""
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


def _number(value: Any) -> str:
    """The number of a build, as Buildkite writes it."""
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return str(int(value))
    return _text(value)


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the account answers."""
    me = _get(c, "/user")
    if not isinstance(me, dict):
        raise base.TokenError("bad_response", "buildkite: the answer is not a user", 502)
    name = _text(me.get("name"))
    email = _text(me.get("email"))
    if name and email:
        return f"Buildkite ({name} - {email})"
    if name:
        return f"Buildkite ({name})"
    return f"Buildkite ({email})" if email else "Buildkite"


def _pipeline(build: dict) -> dict:
    """The pipeline a build belongs to, whatever shape it comes in."""
    pipeline = build.get("pipeline")
    return pipeline if isinstance(pipeline, dict) else {}


def _build_item(build: dict) -> base.Item | None:
    """One build, as a vault document."""
    bid = _text(build.get("id"))
    number = _number(build.get("number"))
    pipeline = _pipeline(build)
    pipeline_name = _text(pipeline.get("name"))
    branch = _text(build.get("branch"))
    state = _text(build.get("state"))
    message = _text(build.get("message"))
    if not bid and not number and not pipeline_name:
        return None
    if pipeline_name and number:
        title = f"{pipeline_name} #{number}"
    elif pipeline_name:
        title = pipeline_name
    elif number:
        title = f"Build #{number}"
    else:
        title = bid
    creator = build.get("creator")
    creator = creator if isinstance(creator, dict) else {}
    lines = [f"Buildkite build: {title}"]
    for label, value in (("id", bid),
                         ("number", number),
                         ("pipeline", pipeline_name),
                         ("branch", branch),
                         ("state", state),
                         ("message", message),
                         ("commit", _text(build.get("commit"))),
                         ("source", _text(build.get("source"))),
                         ("creator", _text(creator.get("name"))),
                         ("created", _moment(build.get("created_at"))),
                         ("started", _moment(build.get("started_at"))),
                         ("finished", _moment(build.get("finished_at")))):
        if value:
            lines.append(f"{label}: {value}")
    tags = tuple(t for t in ("buildkite", "build", _slug(state), _slug(pipeline_name)) if t)[:10]
    url = _text(build.get("web_url"))
    return base.Item(kind="build", key=bid or _slug(f"{pipeline_name}-{number}") or title,
                     title=title, content="\n".join(lines),
                     url=url if url.startswith("https://") else "",
                     updated=(_ts(build.get("finished_at")) or _ts(build.get("started_at"))
                              or _ts(build.get("created_at"))),
                     tags=tags)


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the recent builds, as vault documents."""
    answer = _get(c, "/builds", {"per_page": str(PAGE_SIZE)})
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get("builds")
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", "buildkite: the answer is not a list of builds", 502)
    builds = [row for row in rows if isinstance(row, dict)]
    for build in builds[:LIMIT]:
        item = _build_item(build)
        if item is not None:
            yield item
    if len(builds) >= LIMIT:
        # There are more builds than the ones read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the recent builds into the vault",
                             base.sync_action("buildkite"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="buildkite", name="Buildkite", auth="token",
        allowed_hosts=("api.buildkite.com",),
        description="Your Buildkite pipelines and their latest builds",
        description_es="Tus pipelines de Buildkite y sus últimas builds",
        category="work", brand="#14CC80",
        docs_url="https://buildkite.com/docs/apis/rest-api",
        actions=ACTIONS),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: the connector reads its own credential and the kit sends
    # no header of its own, so the secret is in one place and in no URL.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu token de acceso a la API de Buildkite (Buildkite -> Ajustes de usuario -> API Access Tokens). Se guarda solo en el llavero del sistema y viaja solo en la cabecera Authorization. Solo lectura: nunca se escribe nada en Buildkite.",
    token_help_en="Paste your Buildkite API access token (Buildkite -> User settings -> API Access Tokens). It is stored only in the system keychain and travels only in the Authorization header. Read-only: nothing is ever written to Buildkite.",
))

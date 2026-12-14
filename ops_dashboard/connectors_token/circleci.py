"""CircleCI - read-only: the orgs you collaborate with and their most recent
pipelines land in the vault as clean, searchable documents.

The credential is a **CircleCI personal API token** (CircleCI -> User Settings
-> Personal API Tokens). It lives only in the OS keychain
(``connector_tokens``): it is never written to the database, never logged,
never put in a URL and never pasted into a document.

CircleCI does not want the token in ``Authorization``: it wants it in its own
header, ``Circle-Token``. So the connector reads its own credential, keeps the
token in the parts of the credential and sends that header itself. The kit puts
nothing in a URL, and the token travels in exactly one header.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the collaborations of the account (the orgs it works with) and the most
recent pipelines of the top orgs (their project, their number, their branch,
their state and when they ran). The log of a pipeline is not copied: a vault
document is text to read and search, not a log to render.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://circleci.com/api/v2"
COLLABORATIONS_LIMIT = 25         # how many collaborations are read
PIPELINES_LIMIT = 10              # how many pipelines of an org are read
TOP_ORGS = 3                      # how many orgs get their pipelines read
NO_ARGUMENTS = {"type": "object", "properties": {}, "required": []}

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("circleci: the personal API token was rejected (401). Paste a valid "
          "CircleCI token (User Settings -> Personal API Tokens) and make "
          "sure it is not revoked."),
    403: ("circleci: the token was accepted but may not read this (403). "
          "Check that the token belongs to this account, that it has not "
          "been revoked and that the account can read the orgs."),
}


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: the personal API token, and nothing else.

    CircleCI takes the token in its own header, so what the kit needs is the
    token itself and no ``Authorization`` header at all. The credential stays
    in the keychain; only the header travels. Nothing from the paste is
    echoed back - the message says what is wrong, never what was pasted.
    """
    token = (paste or "").strip()
    if not token:
        raise ValueError("circleci: paste a personal API token")
    if len(token) > 4096 or any(ch.isspace() for ch in token):
        raise ValueError("circleci: paste the token without spaces")
    return dict(token=token)


def _headers(c: base.TokenClient) -> dict[str, str]:
    """The one header the token travels in.

    The token is read from the parts of the credential (the connector put it
    there), never from a URL and never from a second header.
    """
    token = str(c.parts.get("token") or "").strip()
    if not token:
        raise base.TokenError("not_connected", "circleci: the token is missing", 409)
    return {"Circle-Token": token}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a CircleCI resource and map its failures to the kit's errors.

    CircleCI answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params, headers=_headers(c))
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "circleci: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"circleci: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"circleci: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "circleci: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """CircleCI sends ISO timestamps (``2024-05-02T10:30:00.000Z``)."""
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


def _items(answer: Any, what: str) -> tuple[list[dict], bool]:
    """The rows of a CircleCI list, and whether there was more behind them.

    CircleCI answers with the rows under ``items`` and, when there is a next
    page, a ``next_page_token``: when there is one, the set we read is not
    the whole set.
    """
    rows = answer.get("items") if isinstance(answer, dict) else None
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"circleci: the answer has no {what}", 502)
    out = [row for row in rows if isinstance(row, dict)]
    more = bool(answer.get("next_page_token")) if isinstance(answer, dict) else False
    return out, more


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the account answers."""
    me = _get(c, "/me")
    if not isinstance(me, dict):
        raise base.TokenError("bad_response", "circleci: the answer is not a user", 502)
    name = _text(me.get("name")) or _text(me.get("login"))
    return f"CircleCI ({name})" if name else "CircleCI"


def _collaboration_item(collaboration: dict) -> base.Item | None:
    """One collaboration (one org the account works with), as a vault document."""
    cid = _text(collaboration.get("id"))
    name = _text(collaboration.get("name"))
    org = _text(collaboration.get("org-slug"))
    if not cid and not name and not org:
        return None
    title = name or org or cid
    lines = [f"CircleCI collaboration: {title}"]
    for label, value in (("id", cid),
                         ("name", name),
                         ("org", org),
                         ("vcs", _text(collaboration.get("vcs-type")))):
        if value:
            lines.append(f"{label}: {value}")
    tags = tuple(t for t in ("circleci", "collaboration", _slug(org)) if t)[:10]
    return base.Item(kind="collaboration", key=cid or _slug(org or title),
                     title=title, content="\n".join(lines), tags=tags)


def _pipeline_item(pipeline: dict, org: str) -> base.Item | None:
    """One pipeline, as a vault document."""
    pid = _text(pipeline.get("id"))
    number = _text(pipeline.get("number"))
    project = _text(pipeline.get("project_slug"))
    state = _text(pipeline.get("state"))
    branch = _text(pipeline.get("branch"))
    if not pid and not project and not number:
        return None
    if project and number:
        title = f"{project} #{number}"
    elif project:
        title = project
    elif number:
        title = f"Pipeline #{number}"
    else:
        title = pid
    vcs = pipeline.get("vcs")
    vcs = vcs if isinstance(vcs, dict) else {}
    trigger = pipeline.get("trigger")
    trigger = trigger if isinstance(trigger, dict) else {}
    lines = [f"CircleCI pipeline: {title}"]
    for label, value in (("id", pid),
                         ("org", org),
                         ("project", project),
                         ("number", number),
                         ("state", state),
                         ("branch", branch),
                         ("trigger", _text(trigger.get("type"))),
                         ("vcs", _text(vcs.get("provider_name"))),
                         ("created", _moment(pipeline.get("created_at"))),
                         ("updated", _moment(pipeline.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    tags = tuple(t for t in ("circleci", "pipeline", _slug(state), _slug(org)) if t)[:10]
    url = _text(pipeline.get("web_url"))
    if not url and project and number:
        url = f"https://app.circleci.com/pipelines/{project}/{number}"
    return base.Item(kind="pipeline", key=pid or _slug(title), title=title,
                     content="\n".join(lines), url=url,
                     updated=_ts(pipeline.get("updated_at")) or _ts(pipeline.get("created_at")),
                     tags=tags)


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the collaborations and the recent pipelines, as vault documents."""
    partial = False

    collaborations, more_collaborations = _items(_get(c, "/me/collaborations"), "collaborations")
    if len(collaborations) > COLLABORATIONS_LIMIT:
        collaborations = collaborations[:COLLABORATIONS_LIMIT]
        partial = True
    partial = partial or more_collaborations
    for collaboration in collaborations:
        item = _collaboration_item(collaboration)
        if item is not None:
            yield item

    orgs: list[str] = []
    for collaboration in collaborations:
        org = _text(collaboration.get("org-slug"))
        if org and org not in orgs:
            orgs.append(org)
    if len(orgs) > TOP_ORGS:
        # There are more orgs than the ones whose pipelines are read: say so,
        # so nothing is pruned as if the set were complete.
        partial = True
    for org in orgs[:TOP_ORGS]:
        pipelines, more_pipelines = _items(_get(c, "/pipeline", {"org-slug": org}), "pipelines")
        if len(pipelines) > PIPELINES_LIMIT:
            pipelines = pipelines[:PIPELINES_LIMIT]
            partial = True
        partial = partial or more_pipelines
        for pipeline in pipelines:
            item = _pipeline_item(pipeline, org)
            if item is not None:
                yield item

    if partial:
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="circleci", name="CircleCI", auth="token",
        allowed_hosts=("circleci.com",),
        description="Your CircleCI orgs and their latest pipelines",
        description_es="Tus orgs de CircleCI y sus últimas pipelines",
        category="work", brand="#343434",
        docs_url="https://circleci.com/docs/api-v2/",
        actions={
            "sync": registry.ActionSpec("sync", "read",
                                        "Import collaborations and pipelines into the vault",
                                        base.sync_action("circleci"),
                                        input_schema=NO_ARGUMENTS),
        }),
    # The token travels in CircleCI's own header (``Circle-Token``), not in
    # ``Authorization``: the connector reads its own credential and the kit
    # sends no header of its own, so the secret is in one place and in no URL.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu token de API personal de CircleCI (User Settings -> Personal API Tokens). Se guarda solo en el llavero del sistema y viaja solo en la cabecera Circle-Token. Solo lectura: nunca se escribe nada en CircleCI.",
    token_help_en="Paste your CircleCI personal API token (User Settings -> Personal API Tokens). It is stored only in the system keychain and travels only in the Circle-Token header. Read-only: nothing is ever written to CircleCI.",
))


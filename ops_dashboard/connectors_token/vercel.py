"""Vercel (API token) — read-only: the projects of an account and their
recent deployments land in the vault as clean, searchable documents.

The credential is a **Vercel API token**: a token that belongs to one
account and to the scopes that account granted. It lives only in the OS
keychain (``connector_tokens``): it is never written to the database, never
logged, never put in a URL and never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 first projects of the account and the 25 most recent
deployments.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.vercel.com"
LIMIT = 25                       # how many projects and deployments are read

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("vercel: the API token was rejected (401). Paste a valid Vercel API "
          "token (Vercel → Account Settings → Tokens) and make sure it is not "
          "revoked."),
    403: ("vercel: the token was accepted but may not read this (403). Give the "
          "token access to the teams and the projects it must read, and make "
          "sure it has not expired."),
}
NOT_FOUND = ("vercel: not found (404). Check the account and the project the "
             "token may read.")


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Vercel resource and map its failures to the kit's errors.

    Vercel answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", NOT_FOUND, 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "vercel: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"vercel: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"vercel: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "vercel: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Vercel sends epoch milliseconds (``1616162631170``); a number in
    seconds and an ISO timestamp are read too."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        v = int(value)
        return v // 1000 if v > 100_000_000_000 else v
    s = str(value).strip()
    if not s:
        return 0
    if s.isdigit():
        return _ts(int(s))
    try:
        return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def _moment(value: Any) -> str:
    ts = _ts(value)
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")


def _url(value: Any) -> str:
    """Only an https URL is kept; anything else is dropped."""
    url = _text(value)
    if not url:
        return ""
    if url.startswith("https://"):
        return url
    if url.startswith("http://"):
        return ""
    # Vercel answers the deployment URL without a scheme.
    return f"https://{url}" if "." in url else ""


def _records(answer: Any, key: str, what: str) -> list[dict]:
    """The records of an answer, whatever shape it comes in.

    Vercel wraps the list in an object (a JSON object whose "projects" key
    holds the list); a plain list is read too, so a change of shape upstream
    does not break the sync.
    """
    if isinstance(answer, dict):
        answer = answer.get(key)
    if not isinstance(answer, list):
        raise base.TokenError("bad_response",
                              f"vercel: the {what} answer is not a list", 502)
    return [x for x in answer if isinstance(x, dict)]


def _has_more(answer: Any, count: int) -> bool:
    """Whether there was more than what was read.

    A full page means there may be more behind it: say so, so nothing is
    pruned as if the set were complete.
    """
    if count >= LIMIT:
        return True
    if isinstance(answer, dict):
        page = answer.get("pagination")
        if isinstance(page, dict) and page.get("next") not in (None, "", 0):
            return True
    return False


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and Vercel answers."""
    answer = _get(c, "/v2/user")
    user = answer.get("user") if isinstance(answer, dict) else None
    if not isinstance(user, dict):
        raise base.TokenError("bad_response", "vercel: the answer is not a user", 502)
    username = _text(user.get("username"))
    email = _text(user.get("email"))
    name = _text(user.get("name"))
    if username and email:
        return f"{username} ({email})"
    return username or email or name or "Vercel"


def _project_item(project: dict) -> base.Item:
    """One project, as a vault document."""
    pid = _text(project.get("id"))
    name = _text(project.get("name"))
    framework = _text(project.get("framework"))
    created = _ts(project.get("createdAt"))
    lines = [f"Vercel project {pid}"]
    for label, value in (("name", name), ("framework", framework),
                         ("created", _moment(project.get("createdAt")))):
        if value:
            lines.append(f"{label}: {value}")
    tags = ["vercel", "project"]
    if framework:
        tags.append(_slug(framework))
    return base.Item(kind="project", key=pid, title=name or f"Project {pid}",
                     content="\n".join(lines),
                     updated=created,
                     tags=tuple(t for t in tags if t))


def _deployment_item(deployment: dict, names: dict[str, str]) -> base.Item:
    """One deployment, as a vault document."""
    uid = _text(deployment.get("uid")) or _text(deployment.get("id"))
    name = _text(deployment.get("name"))
    state = _text(deployment.get("state"))
    target = _text(deployment.get("target"))
    project_id = _text(deployment.get("projectId"))
    project = names.get(project_id) or project_id
    link = _url(deployment.get("url"))
    created = _ts(deployment.get("created"))
    lines = [f"Vercel deployment {uid}"]
    for label, value in (("deployment", name), ("project", project),
                         ("url", link), ("state", state), ("target", target),
                         ("created", _moment(deployment.get("created")))):
        if value:
            lines.append(f"{label}: {value}")
    tags = ["vercel", "deployment"]
    if state:
        tags.append(_slug(state))
    if target:
        tags.append(_slug(target))
    if project:
        tags.append(_slug(project))
    title = " · ".join(p for p in (name, state) if p) or f"Deployment {uid}"
    return base.Item(kind="deployment", key=uid, title=title,
                     content="\n".join(lines),
                     url=link, updated=created,
                     tags=tuple(t for t in tags if t))


def _projects(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The projects of the account, and whether there were more than we
    read."""
    answer = _get(c, "/v9/projects", {"limit": LIMIT})
    projects = _records(answer, "projects", "projects")
    return projects[:LIMIT], _has_more(answer, len(projects))


def _deployments(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The recent deployments of the account, and whether there were more
    than we read."""
    answer = _get(c, "/v6/deployments", {"limit": LIMIT})
    deployments = _records(answer, "deployments", "deployments")
    return deployments[:LIMIT], _has_more(answer, len(deployments))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the projects of the account and their recent deployments,
    as vault documents."""
    projects, more = _projects(c)
    names = {_text(p.get("id")): _text(p.get("name")) for p in projects}
    deployments, more_deployments = _deployments(c)
    for project in projects[:LIMIT]:
        if _text(project.get("id")):
            yield _project_item(project)
    for deployment in deployments[:LIMIT]:
        uid = _text(deployment.get("uid")) or _text(deployment.get("id"))
        if uid:
            yield _deployment_item(deployment, names)
    if more or more_deployments:
        # More was there than we read: say so, so nothing is pruned as if the
        # set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="vercel", name="Vercel", auth="token", allowed_hosts=("api.vercel.com",),
        description="Projects and deployments of your Vercel account",
        description_es="Proyectos y despliegues de tu cuenta de Vercel",
        category="work", brand="#000000",
        docs_url="https://vercel.com/account/tokens",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import projects and deployments into the vault",
                                        base.sync_action("vercel"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de API de Vercel (Vercel → Ajustes de la cuenta → Tokens). El token viaja solo en la cabecera Authorization: Bearer y se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Vercel.",
    token_help_en="Paste your Vercel API token (Vercel → Account Settings → Tokens). The token travels only in the Authorization: Bearer header and is stored only in the system keychain. Read-only: nothing is ever written to Vercel.",
))

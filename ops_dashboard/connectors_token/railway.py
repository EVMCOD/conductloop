"""Railway (API Token) - read-only: the projects of the account and the
services inside them land in the vault as clean, searchable documents.

The credential is a **Railway API Token**: a token that belongs to one person
and to the read access that person granted. It lives only in the OS keychain
(``connector_tokens``): it is never written to the database, never logged,
never put in a URL and never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``. The GraphQL it sends is always a query: there is not a single
mutation in this file.

Sync: the 25 first projects of the account and the 25 first services of each
of them.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://backboard.railway.app/graphql/v2"
CONSOLE = "https://railway.app/project"
PROJECTS_LIMIT = 25               # how many projects are read
SERVICES_LIMIT = 25               # how many services of each project are read
NO_ARGUMENTS = {"type": "object", "properties": {}, "required": []}

# The connection test and the sync. Both are queries: Railway only accepts a
# mutation with a token that may write, and this connector never sends one.
Q_ME = "query Me { me { id name email } }"
Q_PROJECTS = ("query Projects { me { projects { edges { node { id name description "
              "updatedAt services { edges { node { id name } } } } } } } }")


# The failures a user can fix by themselves. The token is never part of the
# message: a message can end up in a log, in the audit trail or on screen.
AUTH_HELP = {
    401: ("railway: the API token was rejected (401). Paste a valid Railway "
          "API token (Railway -> Account Settings -> API Tokens) and make "
          "sure it is not revoked."),
    403: ("railway: the token was accepted but may not read this (403). Make "
          "sure the token belongs to the account that owns the projects and "
          "that it has not expired."),
}
AUTH_GRAPHQL = ("railway: the API token was rejected. Paste a valid Railway "
                "API token (Railway -> Account Settings -> API Tokens) and "
                "make sure it is not revoked.")


def _is_auth_error(message: str) -> bool:
    """Whether a GraphQL error is about the credential and not about the query."""
    m = message.lower()
    return any(word in m for word in ("auth", "token", "permission", "forbidden",
                                       "unauthorized", "unauthenticated"))


def _gql(c: base.TokenClient, op: str, query: str) -> dict:
    """Send a GraphQL **query** to Railway and map its failures to the kit's
    errors.

    Railway answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("POST", API, json={"operationName": op, "query": query, "variables": {}})
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "railway: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"railway: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"railway: HTTP {r.status_code}", 502)
    try:
        res = r.json()
    except ValueError:
        raise base.TokenError("bad_response", "railway: the answer is not JSON", 502) from None
    if not isinstance(res, dict):
        raise base.TokenError("bad_response", "railway: the answer is not JSON", 502)
    errs = res.get("errors")
    if isinstance(errs, list) and errs:
        first = errs[0] if isinstance(errs[0], dict) else {}
        message = str(first.get("message") or "")
        if _is_auth_error(message):
            raise base.TokenError("unauthorized", AUTH_GRAPHQL, 401)
        raise base.TokenError("graphql_error", base.clean_text(message, 200), 502)
    data = res.get("data")
    return data if isinstance(data, dict) else {}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Railway sends ISO timestamps (``2024-05-02T09:15:00.000Z``)."""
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


def _nodes(container: Any) -> list[dict]:
    """The nodes of a GraphQL connection, whatever shape it comes in.

    Railway answers with ``edges { node { ... } }``; a plain list of nodes is
    read too, so a change of shape upstream does not break the sync.
    """
    if isinstance(container, dict):
        container = container.get("edges")
    if not isinstance(container, list):
        return []
    out: list[dict] = []
    for edge in container:
        if not isinstance(edge, dict):
            continue
        node = edge.get("node")
        out.append(node if isinstance(node, dict) else edge)
    return out


def _projects(answer: Any) -> list[dict]:
    """The projects of an answer, whatever shape it comes in."""
    me = answer.get("me")
    me = me if isinstance(me, dict) else {}
    return _nodes(me.get("projects"))


def _services(project: dict) -> list[dict]:
    """The services of a project, whatever shape they come in."""
    return _nodes(project.get("services"))


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and Railway answers."""
    me = _gql(c, "Me", Q_ME).get("me") or {}
    me = me if isinstance(me, dict) else {}
    name = _text(me.get("name"))
    email = _text(me.get("email"))
    if name and email:
        return f"{name} ({email})"
    return name or email or "Railway"


def _project_item(project: dict, services: list[dict]) -> base.Item:
    """One project, as a vault document."""
    pid = _text(project.get("id"))
    name = _text(project.get("name"))
    description = _text(project.get("description"))
    lines = [f"Railway project: {name or pid}"]
    if pid:
        lines.append(f"id: {pid}")
    if name:
        lines.append(f"name: {name}")
    if description:
        lines.append(f"description: {description}")
    lines.append(f"services: {len(services)}")
    moment = _moment(project.get("updatedAt"))
    if moment:
        lines.append(f"updated: {moment}")
    doc_tags = ["railway", "project"]
    if name:
        doc_tags.append(_slug(name))
    return base.Item(kind="project", key=pid, title=name or f"Project {pid}",
                     content="\n".join(lines),
                     url=f"{CONSOLE}/{pid}" if pid else "",
                     updated=_ts(project.get("updatedAt")),
                     tags=tuple(t for t in doc_tags if t))


def _service_item(service: dict, project: dict) -> base.Item:
    """One service of a project, as a vault document."""
    sid = _text(service.get("id"))
    name = _text(service.get("name"))
    pid = _text(project.get("id"))
    pname = _text(project.get("name"))
    lines = [f"Railway service: {name or sid}"]
    if sid:
        lines.append(f"id: {sid}")
    if name:
        lines.append(f"name: {name}")
    if pname and pid:
        lines.append(f"project: {pname} ({pid})")
    elif pname or pid:
        lines.append(f"project: {pname or pid}")
    doc_tags = ["railway", "service"]
    if pname:
        doc_tags.append(_slug(pname))
    url = f"{CONSOLE}/{pid}/service/{sid}" if pid and sid else ""
    return base.Item(kind="service", key=sid, title=name or f"Service {sid}",
                     content="\n".join(lines), url=url,
                     tags=tuple(t for t in doc_tags if t))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the projects and their services, as vault documents."""
    projects = [p for p in _projects(_gql(c, "Projects", Q_PROJECTS))
                if _text(p.get("id"))]
    more = len(projects) > PROJECTS_LIMIT
    for project in projects[:PROJECTS_LIMIT]:
        services = _services(project)
        more = more or len(services) > SERVICES_LIMIT
        services = services[:SERVICES_LIMIT]
        yield _project_item(project, services)
        for service in services:
            if _text(service.get("id")):
                yield _service_item(service, project)
    if more:
        # More was there than we read: say so, so nothing is pruned as if the
        # set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="railway", name="Railway", auth="token",
        allowed_hosts=("backboard.railway.app",),
        description="Your Railway projects and the services inside them",
        description_es="Tus proyectos de Railway y los servicios que hay dentro",
        category="work", brand="#0F0F0F",
        docs_url="https://docs.railway.com/reference/public-api",
        actions={
            "sync": registry.ActionSpec("sync", "read",
                                        "Import projects and services into the vault",
                                        base.sync_action("railway"),
                                        input_schema=NO_ARGUMENTS),
        }),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de API de Railway (Railway -> Ajustes de la cuenta -> Tokens de API). El token viaja solo en la cabecera Authorization: Bearer y se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Railway.",
    token_help_en="Paste your Railway API token (Railway -> Account Settings -> API Tokens). The token travels only in the Authorization: Bearer header and is stored only in the system keychain. Read-only: nothing is ever written to Railway.",
))

"""PostHog (personal API key) — read-only: the projects you can reach and
their recent insights land in the vault as clean, searchable documents.

The credential is a **PostHog personal API key**: a key that belongs to one
person and to the scopes that person granted (``read:projects`` and
``read:insights`` are enough). It lives only in the OS keychain
(``connector_tokens``): it is never written to the database, never logged,
never put in a URL and never pasted into a document.

The key travels in one header, ``Authorization: Bearer <key>``, and nowhere
else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: every project the key can reach (25) and the 25 most recent insights
of each of them.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from .. import connector_registry as registry
from . import base

API = "https://us.posthog.com/api"
MAX_PROJECTS = 25               # how many projects are read
LIMIT = 25                      # how many insights per project are read
MAX_INSIGHTS = 100              # how many insights are read in total
MAX_DESC = 600                  # how much of a description is kept

# The two failures a user can fix by themselves. The key is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("posthog: the personal API key was rejected (401). Paste a valid "
          "PostHog personal API key (PostHog → Settings → Personal API "
          "keys)."),
    403: ("posthog: the key was accepted but may not read this (403). Give "
          "the key the read:projects and read:insights scopes, and check "
          "that it has not expired."),
}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a PostHog resource and map its failures to the kit's errors.

    PostHog answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", f"{API}{path}", params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "posthog: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"posthog: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"posthog: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "posthog: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _flat(value: Any, limit: int = MAX_DESC) -> str:
    """A description, in one line and bounded: an insight description can be
    a whole page, and a vault document is not a page."""
    return " ".join(str(value or "").split())[:limit]


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """PostHog sends ISO timestamps (``2024-05-02T09:15:00.123456Z``)."""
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
    ts = _ts(value)
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")


def _url(value: Any, fallback: str = "") -> str:
    """Only an https URL is kept; anything else is dropped."""
    url = _text(value)
    return url if url.startswith("https://") else fallback


def _results(answer: Any) -> list[dict]:
    """The objects of an answer, whatever shape it comes in.

    PostHog answers a list of projects with a plain list and a list of
    insights with a paginated object (``count``/``results``). Both are read
    here, so a change of shape upstream does not break the sync.
    """
    if isinstance(answer, dict):
        answer = answer.get("results")
    if not isinstance(answer, list):
        raise base.TokenError("bad_response", "posthog: the answer is not a list", 502)
    return [x for x in answer if isinstance(x, dict)]


def _projects(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The projects the key can reach, and whether there were more than we
    read."""
    projects = _results(_get(c, "/projects/"))
    projects = [p for p in projects if _text(p.get("id"))]
    return projects[:MAX_PROJECTS], len(projects) > MAX_PROJECTS


def _insights(c: base.TokenClient, project_id: str) -> tuple[list[dict], bool]:
    """The insights of one project, and whether there were more than we read."""
    insights = _results(_get(c, f"/projects/{quote(project_id, safe='')}/insights/",
                              {"limit": LIMIT}))
    insights = [i for i in insights if _text(i.get("id"))]
    # A full page means there may be more behind it: say so, so nothing is
    # pruned as if the set were complete.
    return insights, len(insights) >= LIMIT


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the projects it can
    reach are readable."""
    projects, _ = _projects(c)
    if not projects:
        raise base.TokenError("bad_response", "posthog: the answer has no projects", 502)
    names = [_text(p.get("name")) for p in projects]
    names = [n for n in names if n]
    if len(names) == 1:
        return names[0]
    if names:
        return f"{len(names)} projects ({', '.join(names[:3])})"
    return "PostHog"


def _project_item(project: dict) -> base.Item:
    """One project, as a vault document."""
    pid = _text(project.get("id"))
    name = _text(project.get("name")) or pid
    organization = project.get("organization")
    organization = organization if isinstance(organization, dict) else {}
    org = _text(organization.get("name"))
    lines = [f"PostHog project: {name}"]
    if org:
        lines.append(f"organization: {org}")
    desc = _flat(project.get("description"))
    if desc:
        lines.append(f"description: {desc}")
    created = _moment(project.get("created_at"))
    if created:
        lines.append(f"created: {created}")
    link = _url(project.get("url"))
    if link:
        lines.append(f"link: {link}")
    tags = ["posthog", "project"] + ([_slug(org)] if org else [])
    return base.Item(kind="project", key=pid, title=name,
                     content="\n".join(lines),
                     url=link, updated=_ts(project.get("created_at")),
                     tags=tuple(t for t in tags if t))


def _insight_item(insight: dict, project: dict) -> base.Item:
    """One insight, as a vault document."""
    iid = _text(insight.get("id"))
    name = _text(insight.get("name")) or iid
    project_name = _text(project.get("name"))
    lines = [f"PostHog insight: {name}"]
    if project_name:
        lines.append(f"project: {project_name}")
    desc = _flat(insight.get("description"))
    if desc:
        lines.append(f"description: {desc}")
    modified = _moment(insight.get("last_modified_at"))
    if modified:
        lines.append(f"last modified: {modified}")
    link = _url(insight.get("url"))
    if link:
        lines.append(f"link: {link}")
    tags = ["posthog", "insight"]
    if project_name:
        tags.append(_slug(project_name))
    return base.Item(kind="insight", key=iid, title=name,
                     content="\n".join(lines),
                     url=link, updated=_ts(insight.get("last_modified_at")),
                     tags=tuple(t for t in tags if t))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the projects and their recent insights, as vault documents."""
    projects, truncated = _projects(c)
    total = 0
    for project in projects:
        yield _project_item(project)
        pid = _text(project.get("id"))
        insights, more = _insights(c, pid)
        truncated = truncated or more
        for insight in insights[:LIMIT]:
            if total >= MAX_INSIGHTS:
                truncated = True
                break
            yield _insight_item(insight, project)
            total += 1
        if total >= MAX_INSIGHTS:
            break
    if truncated:
        # More was there than we read: say so, so nothing is pruned as if the
        # set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="posthog", name="PostHog", auth="token", allowed_hosts=("us.posthog.com",),
        description="Product analytics: projects and insights",
        description_es="Analítica de producto: proyectos e insights",
        category="work", brand="#F54E00",
        docs_url="https://posthog.com/docs/api",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import projects and insights into the vault",
                                        base.sync_action("posthog"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The key travels in one header (``Authorization: Bearer <key>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu clave de API personal de PostHog (PostHog → Ajustes → Personal API keys) con los permisos de lectura (read:projects, read:insights). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en PostHog.",
    token_help_en="Paste your PostHog personal API key (PostHog → Settings → Personal API keys) with the read scopes (read:projects, read:insights). It is stored only in the system keychain. Read-only: nothing is ever written to PostHog.",
))


"""Sentry (auth token) — read-only: the unresolved issues of the
organizations you can reach land in the vault as clean, searchable documents.

The credential is a **Sentry auth token**: a token that belongs to one
person and to the scopes that person granted (``organization:read``,
``project:read`` and ``event:read`` are enough). It lives only in the OS
keychain (``connector_tokens``): it is never written to the database, never
logged, never put in a URL and never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 most recent unresolved issues of each organization the token
can reach.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from .. import connector_registry as registry
from . import base

API = "https://sentry.io/api/0"
MAX_ORGS = 25                   # how many organizations are read
LIMIT = 25                      # how many unresolved issues per organization are read
MAX_ISSUES = 100                # how many unresolved issues are read in total
MAX_DESC = 600                  # how much of a culprit is kept

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("sentry: the auth token was rejected (401). Paste a valid Sentry "
          "auth token (Sentry → Settings → API → Auth tokens)."),
    403: ("sentry: the token was accepted but may not read this (403). Give "
          "the token the organization:read, project:read and event:read "
          "scopes, and check that it has not expired."),
}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Sentry resource and map its failures to the kit's errors.

    Sentry answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", f"{API}{path}", params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "sentry: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"sentry: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"sentry: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "sentry: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _flat(value: Any, limit: int = MAX_DESC) -> str:
    """A culprit, in one line and bounded: it can be a whole stack trace, and
    a vault document is not a page."""
    return " ".join(str(value or "").split())[:limit]


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Sentry sends ISO timestamps (``2024-05-02T09:15:00.000000Z``)."""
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


def _url(value: Any) -> str:
    """Only an https URL is kept; anything else is dropped."""
    url = _text(value)
    return url if url.startswith("https://") else ""


def _organizations(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The organizations the token can reach, and whether there were more
    than we read."""
    answer = _get(c, "/organizations/")
    if not isinstance(answer, list):
        raise base.TokenError("bad_response", "sentry: the organizations answer is not a list", 502)
    orgs = [o for o in answer if isinstance(o, dict) and _text(o.get("slug"))]
    return orgs[:MAX_ORGS], len(orgs) > MAX_ORGS


def _issues(c: base.TokenClient, slug: str) -> tuple[list[dict], bool]:
    """The unresolved issues of one organization, and whether there were more
    than we read."""
    answer = _get(c, f"/organizations/{quote(slug, safe='')}/issues/",
                  {"query": "is:unresolved", "limit": LIMIT})
    if not isinstance(answer, list):
        raise base.TokenError("bad_response", "sentry: the issues answer is not a list", 502)
    issues = [i for i in answer if isinstance(i, dict) and _text(i.get("id"))]
    # A full page means there may be more behind it: say so, so nothing is
    # pruned as if the set were complete.
    return issues, len(issues) >= LIMIT


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the organizations it
    can reach are readable."""
    orgs, _ = _organizations(c)
    if not orgs:
        raise base.TokenError("bad_response", "sentry: the answer has no organizations", 502)
    names = [_text(o.get("name")) or _text(o.get("slug")) for o in orgs]
    names = [n for n in names if n]
    if len(names) == 1:
        return names[0]
    if names:
        return f"{len(names)} organizations ({', '.join(names[:3])})"
    return "Sentry"


def _issue_item(issue: dict, org: dict) -> base.Item:
    """One unresolved issue, as a vault document."""
    iid = _text(issue.get("id"))
    title = _text(issue.get("title")) or iid
    project = issue.get("project")
    project = project if isinstance(project, dict) else {}
    pname = _text(project.get("name"))
    pslug = _text(project.get("slug"))
    org_slug = _text(org.get("slug"))
    org_name = _text(org.get("name"))
    level = _text(issue.get("level")).lower()
    count = _text(issue.get("count"))
    culprit = _flat(issue.get("culprit"))
    link = _url(issue.get("permalink"))
    last_seen = _ts(issue.get("lastSeen"))
    lines = [f"Sentry issue: {title}"]
    if org_name or org_slug:
        lines.append(f"organization: {org_name or org_slug}")
    if pname or pslug:
        lines.append(f"project: {pname or pslug}")
    if culprit:
        lines.append(f"culprit: {culprit}")
    if level:
        lines.append(f"level: {level}")
    if count:
        lines.append(f"count: {count}")
    moment = _moment(issue.get("lastSeen"))
    if moment:
        lines.append(f"last seen: {moment}")
    if link:
        lines.append(f"link: {link}")
    tags = ["sentry", "issue", _slug(org_slug), _slug(level), _slug(pslug or pname)]
    return base.Item(kind="issue", key=iid, title=title,
                     content="\n".join(lines),
                     url=link, updated=last_seen,
                     tags=tuple(t for t in tags if t))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the unresolved issues of every organization, as vault documents."""
    orgs, truncated = _organizations(c)
    total = 0
    for org in orgs:
        slug = _text(org.get("slug"))
        issues, more = _issues(c, slug)
        truncated = truncated or more
        for issue in issues[:LIMIT]:
            if total >= MAX_ISSUES:
                truncated = True
                break
            yield _issue_item(issue, org)
            total += 1
        if total >= MAX_ISSUES:
            break
    if truncated:
        # More was there than we read: say so, so nothing is pruned as if the
        # set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="sentry", name="Sentry", auth="token", allowed_hosts=("sentry.io",),
        description="Unresolved issues and error tracking",
        description_es="Incidencias sin resolver y seguimiento de errores",
        category="work", brand="#362D59",
        docs_url="https://sentry.io/settings/account/api/auth-tokens/",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import unresolved issues into the vault",
                                        base.sync_action("sentry"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de autenticación de Sentry (Sentry → Ajustes → API → Auth tokens) con los permisos de lectura (organization:read, project:read, event:read). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Sentry.",
    token_help_en="Paste your Sentry auth token (Sentry → Settings → API → Auth tokens) with the read scopes (organization:read, project:read, event:read). It is stored only in the system keychain. Read-only: nothing is ever written to Sentry.",
))


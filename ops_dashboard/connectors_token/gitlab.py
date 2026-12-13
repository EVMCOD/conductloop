"""GitLab (personal access token) — read-only: your open issues and your open
merge requests land in the vault as clean, searchable documents.

The credential is a **GitLab personal access token**: a token that belongs to
one person and to the scopes that person granted (``read_api`` is enough).
It lives only in the OS keychain (``connector_tokens``): it is never written
to the database, never logged, never put in a URL and never pasted into a
document.

GitLab does not want the token in ``Authorization``: it wants it in its own
header, ``PRIVATE-TOKEN``. So the connector reads its own credential, keeps
the token in the parts of the credential and sends that header itself. The
kit puts nothing in a URL, and the token travels in exactly one header.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: your open issues (25) and your open merge requests (25).
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://gitlab.com/api/v4"
MAX_ISSUES = 25                 # how many open issues are read
MAX_MERGE_REQUESTS = 25         # how many open merge requests are read
MAX_DESC = 600                  # how much of a description is kept

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("gitlab: the personal access token was rejected (401). Paste a "
          "valid GitLab token (User settings → Access tokens)."),
    403: ("gitlab: the token was accepted but may not read this (403). Give "
          "the token the read_api scope and check that the token has not "
          "expired."),
}


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: the personal access token, and nothing else.

    GitLab takes the token in its own header, so what the kit needs is the
    token itself and no ``Authorization`` header at all. The credential
    stays in the keychain; only the header travels. Nothing from the paste
    is echoed back — the message says what is wrong, never what was pasted.
    """
    token = (paste or "").strip()
    if not token:
        raise ValueError("gitlab: paste a personal access token")
    if len(token) > 4096 or any(ch.isspace() for ch in token):
        raise ValueError("gitlab: paste the token without spaces")
    return dict(token=token)


def _headers(c: base.TokenClient) -> dict[str, str]:
    """The one header the token travels in.

    The token is read from the parts of the credential (the connector put it
    there), never from a URL and never from a second header.
    """
    token = str(c.parts.get("token") or "").strip()
    if not token:
        raise base.TokenError("not_connected", "gitlab: the token is missing", 409)
    return {"PRIVATE-TOKEN": token}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a GitLab resource and map its failures to the kit's errors.

    GitLab answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", f"{API}{path}", params=params, headers=_headers(c))
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "gitlab: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"gitlab: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"gitlab: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "gitlab: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _flat(value: Any, limit: int = MAX_DESC) -> str:
    """A description, in one line and bounded: an issue description can be a
    whole page, and a vault document is not a page."""
    return " ".join(str(value or "").split())[:limit]


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """GitLab sends ISO timestamps (``2024-05-02T09:15:00.000Z``)."""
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


def _day(value: Any) -> str:
    ts = _ts(value)
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d") if ts else ""


def _url(value: Any, fallback: str = "") -> str:
    """Only an https URL is kept; anything else is dropped."""
    url = _text(value)
    return url if url.startswith("https://") else fallback


def _reference(item: dict, prefix: str) -> str:
    """``acme/web#12`` (or ``acme/web!34``): how a person names it."""
    refs = item.get("references")
    refs = refs if isinstance(refs, dict) else {}
    full = _text(refs.get("full"))
    if full:
        return full
    iid = _text(item.get("iid"))
    return f"{prefix}{iid}" if iid else ""


def _project(item: dict) -> str:
    """The project the issue or the merge request belongs to."""
    refs = item.get("references")
    refs = refs if isinstance(refs, dict) else {}
    full = _text(refs.get("full"))
    for sep in ("#", "!"):
        if sep in full:
            return full.rsplit(sep, 1)[0]
    m = re.search(r"gitlab\.com/(.+?)/-/", _text(item.get("web_url")))
    return m.group(1) if m else ""


def _author(item: dict) -> str:
    author = item.get("author")
    author = author if isinstance(author, dict) else {}
    name = _text(author.get("name"))
    user = _text(author.get("username"))
    if name and user:
        return f"{name} (@{user})"
    return name or (f"@{user}" if user else "")


def _labels(item: dict) -> list[str]:
    return [_text(label) for label in (item.get("labels") or []) if _text(label)]


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the account answers."""
    me = _get(c, "/user")
    if not isinstance(me, dict):
        raise base.TokenError("bad_response", "gitlab: the answer is not a user", 502)
    name = _text(me.get("name"))
    user = _text(me.get("username"))
    if name and user:
        return f"{name} (@{user})"
    return name or (f"@{user}" if user else "GitLab")


def _issue_item(item: dict) -> base.Item:
    """One open issue, as a vault document."""
    ref = _reference(item, "#")
    title = _text(item.get("title"))
    project = _project(item)
    labels = _labels(item)
    head = f"GitLab issue {ref}: {title}" if ref else f"GitLab issue: {title}"
    lines = [head]
    if project:
        lines.append(f"project: {project}")
    state = _text(item.get("state"))
    if state:
        lines.append(f"state: {state}")
    author = _author(item)
    if author:
        lines.append(f"author: {author}")
    if labels:
        lines.append(f"labels: {', '.join(labels[:10])}")
    updated = _day(item.get("updated_at"))
    if updated:
        lines.append(f"updated: {updated}")
    desc = _flat(item.get("description"))
    if desc:
        lines.append(f"description: {desc}")
    tags = ["gitlab", "issue"] + ([_slug(project)] if project else []) + [_slug(l) for l in labels[:5]]
    return base.Item(kind="issue", key=_text(item.get("id")) or ref or title,
                     title=f"{ref} · {title}" if ref else title,
                     content="\n".join(lines),
                     url=_url(item.get("web_url")),
                     updated=_ts(item.get("updated_at")),
                     tags=tuple(t for t in tags if t))


def _merge_request_item(item: dict) -> base.Item:
    """One open merge request, as a vault document."""
    ref = _reference(item, "!")
    title = _text(item.get("title"))
    project = _project(item)
    labels = _labels(item)
    head = (f"GitLab merge request {ref}: {title}" if ref
            else f"GitLab merge request: {title}")
    lines = [head]
    if project:
        lines.append(f"project: {project}")
    state = _text(item.get("state"))
    if state:
        lines.append(f"state: {state}")
    source = _text(item.get("source_branch"))
    target = _text(item.get("target_branch"))
    if source and target:
        lines.append(f"branches: {source} → {target}")
    author = _author(item)
    if author:
        lines.append(f"author: {author}")
    if labels:
        lines.append(f"labels: {', '.join(labels[:10])}")
    updated = _day(item.get("updated_at"))
    if updated:
        lines.append(f"updated: {updated}")
    desc = _flat(item.get("description"))
    if desc:
        lines.append(f"description: {desc}")
    tags = (["gitlab", "merge-request"] + ([_slug(project)] if project else [])
            + [_slug(l) for l in labels[:5]])
    return base.Item(kind="merge_request", key=_text(item.get("id")) or ref or title,
                     title=f"{ref} · {title}" if ref else title,
                     content="\n".join(lines),
                     url=_url(item.get("web_url")),
                     updated=_ts(item.get("updated_at")),
                     tags=tuple(t for t in tags if t))


def _list(c: base.TokenClient, path: str, params: dict) -> list[dict]:
    answer = _get(c, path, params)
    if not isinstance(answer, list):
        raise base.TokenError("bad_response", "gitlab: the answer is not a list", 502)
    return [x for x in answer if isinstance(x, dict)]


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the open issues and the open merge requests, as vault documents."""
    issues = _list(c, "/issues", {"scope": "all", "state": "opened", "per_page": MAX_ISSUES})
    merge_requests = _list(c, "/merge_requests",
                            {"scope": "all", "state": "opened", "per_page": MAX_MERGE_REQUESTS})
    # A full page means there may be more behind it: say so, so nothing is
    # pruned as if the set were complete.
    truncated = len(issues) >= MAX_ISSUES or len(merge_requests) >= MAX_MERGE_REQUESTS
    for item in issues[:MAX_ISSUES]:
        yield _issue_item(item)
    for item in merge_requests[:MAX_MERGE_REQUESTS]:
        yield _merge_request_item(item)
    if truncated:
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="gitlab", name="GitLab", auth="token", allowed_hosts=("gitlab.com",),
        description="Open issues and merge requests",
        description_es="Incidencias abiertas y merge requests",
        category="work", brand="#FC6D26",
        docs_url="https://gitlab.com/-/user_settings/personal_access_tokens",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import issues and merge requests into the vault",
                                        base.sync_action("gitlab"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The token travels in GitLab's own header (``PRIVATE-TOKEN``), not in
    # ``Authorization``: the connector reads its own credential and the kit
    # sends no header of its own, so the secret is in one place and in no URL.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu token de acceso personal de GitLab (User settings → Access tokens) con el alcance read_api. Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en GitLab.",
    token_help_en="Paste your GitLab personal access token (User settings → Access tokens) with the read_api scope. It is stored only in the system keychain. Read-only: nothing is ever written to GitLab.",
))

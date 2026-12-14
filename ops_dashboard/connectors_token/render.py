"""Render (API Key) - read-only: the services of the account land in the
vault as clean, searchable documents.

The credential is a **Render API Key**: a key that belongs to one person and
to the read access that person granted. It lives only in the OS keychain
(``connector_tokens``): it is never written to the database, never logged,
never put in a URL and never pasted into a document.

The key travels in one header, ``Authorization: Bearer <key>``, and nowhere
else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 first services the key can read.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.render.com/v1"
CONSOLE = "https://dashboard.render.com"
LIMIT = 25                       # how many services are read
PAGE = {"limit": LIMIT}         # the first page, of the size we read
NO_ARGUMENTS = {"type": "object", "properties": {}, "required": []}

# The two failures a user can fix by themselves. The key is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("render: the API key was rejected (401). Paste a valid Render API "
          "key (Render -> Account Settings -> API Keys) and make sure it is "
          "not revoked."),
    403: ("render: the API key was accepted but may not read this (403). "
          "Make sure the key belongs to an account that can read these "
          "services and that it has not expired."),
}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Render resource and map its failures to the kit's errors.

    Render answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "render: not found (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "render: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"render: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"render: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "render: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Render sends ISO timestamps (``2024-05-02T09:15:00.123Z``); a number
    in seconds is read too."""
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


def _url(value: Any) -> str:
    """Only an https URL is kept; anything else is dropped."""
    url = _text(value)
    return url if url.startswith("https://") else ""


def _flag(value: Any) -> bool:
    """A boolean flag, whatever shape it comes in.

    Render answers with a real boolean; a string is read too, so a change of
    shape upstream does not turn a suspended service into a running one.
    """
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() == "true"


def _records(answer: Any, key: str, what: str) -> list[dict]:
    """The records of an answer, whatever shape it comes in.

    Render answers with a plain list (owners or services); a list wrapped in
    an object is read too, so a change of shape upstream does not break the
    sync.
    """
    if isinstance(answer, dict):
        answer = answer.get(key)
    if not isinstance(answer, list):
        raise base.TokenError("bad_response",
                              f"render: the {what} answer is not a list", 502)
    return [x for x in answer if isinstance(x, dict)]


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and Render answers."""
    answer = _get(c, "/owners", {"limit": 1})
    owners = _records(answer, "owners", "owners")
    if not owners:
        raise base.TokenError("bad_response", "render: the answer is not an owner", 502)
    owner = owners[0]
    email = _text(owner.get("email"))
    name = _text(owner.get("name"))
    if email and name:
        return f"{name} ({email})"
    return email or name or "Render"


def _repo(service: dict) -> str:
    """The repository of a service, as ``owner/repo``.

    Render answers with the short form (``acme/storefront``) and, inside the
    details, with the full URL; both are read and the short one is kept.
    """
    repo = _text(service.get("repo"))
    if repo:
        return repo
    details = service.get("serviceDetails")
    details = details if isinstance(details, dict) else {}
    repo = _text(details.get("repo"))
    if repo.startswith("https://"):
        repo = repo[len("https://"):]
        repo = re.sub(r"^github\.com/", "", repo)
    repo = repo.removesuffix(".git")
    return repo


def _branch(service: dict) -> str:
    """The branch a service deploys from."""
    branch = _text(service.get("branch"))
    if branch:
        return branch
    details = service.get("serviceDetails")
    details = details if isinstance(details, dict) else {}
    return _text(details.get("branch"))


def _service_item(service: dict) -> base.Item:
    """One service, as a vault document."""
    sid = _text(service.get("id"))
    name = _text(service.get("name"))
    kind = _text(service.get("type"))
    repo = _repo(service)
    branch = _branch(service)
    link = _url(service.get("url"))
    suspended = _flag(service.get("suspended"))
    state = "true" if suspended else "false"
    updated = _ts(service.get("updatedAt"))
    lines = [f"Render service: {name or sid}"]
    if sid:
        lines.append(f"id: {sid}")
    if name:
        lines.append(f"name: {name}")
    if kind:
        lines.append(f"type: {kind}")
    if repo:
        lines.append(f"repo: {repo}")
    if branch:
        lines.append(f"branch: {branch}")
    lines.append(f"suspended: {state}")
    if link:
        lines.append(f"url: {link}")
    moment = _moment(service.get("updatedAt"))
    if moment:
        lines.append(f"updated: {moment}")
    doc_tags = ["render", "service"]
    if kind:
        doc_tags.append(_slug(kind))
    if suspended:
        doc_tags.append("suspended")
    if repo:
        doc_tags.append(_slug(repo))
    # The link of the service when it has one; the page of the service in the
    # Render dashboard otherwise.
    doc_url = link or (f"{CONSOLE}/services/{sid}" if sid else "")
    return base.Item(kind="service", key=sid, title=name or f"Service {sid}",
                     content="\n".join(lines),
                     url=doc_url, updated=updated,
                     tags=tuple(t for t in doc_tags if t))


def _services(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The services the key can read, and whether there were more than we
    read."""
    answer = _get(c, "/services", PAGE)
    services = _records(answer, "services", "services")
    services = [s for s in services if _text(s.get("id"))]
    # A full page means there may be more behind it: say so, so nothing is
    # pruned as if the set were complete.
    return services[:LIMIT], len(services) >= LIMIT


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the services of the account, as vault documents."""
    services, more = _services(c)
    for service in services:
        yield _service_item(service)
    if more:
        # More was there than we read: say so, so nothing is pruned as if the
        # set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="render", name="Render", auth="token",
        allowed_hosts=("api.render.com",),
        description="Your Render services and where they are deployed from",
        description_es="Tus servicios de Render y desde dónde se despliegan",
        category="work", brand="#00A0E9",
        docs_url="https://render.com/docs/api",
        actions={
            "sync": registry.ActionSpec("sync", "read",
                                        "Import services into the vault",
                                        base.sync_action("render"),
                                        input_schema=NO_ARGUMENTS),
        }),
    # The key travels in one header (``Authorization: Bearer <key>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu clave de API de Render (Render -> Ajustes de la cuenta -> Claves API). La clave viaja solo en la cabecera Authorization: Bearer y se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Render.",
    token_help_en="Paste your Render API key (Render -> Account Settings -> API Keys). The key travels only in the Authorization: Bearer header and is stored only in the system keychain. Read-only: nothing is ever written to Render.",
))


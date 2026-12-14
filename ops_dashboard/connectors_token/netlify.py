"""Netlify (Personal Access Token) - read-only: the sites of the account
land in the vault as clean, searchable documents.

The credential is a **Netlify Personal Access Token**: a token that belongs
to one person and to the read access that person granted. It lives only in
the OS keychain (``connector_tokens``): it is never written to the database,
never logged, never put in a URL and never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 first sites the token can read.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.netlify.com"
LIMIT = 25                       # how many sites are read

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("netlify: the personal access token was rejected (401). Paste a "
          "valid Netlify personal access token (Netlify -> User settings -> "
          "Personal access tokens) and make sure it is not revoked."),
    403: ("netlify: the token was accepted but may not read this (403). Give "
          "the token access to the sites it must read, and make sure it has "
          "not expired."),
}
NOT_FOUND = "netlify: not found (404). Check the site the token may read."


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Netlify resource and map its failures to the kit's errors.

    Netlify answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", NOT_FOUND, 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "netlify: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"netlify: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"netlify: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "netlify: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Netlify sends ISO timestamps (``2024-05-02T09:15:00.000Z``); a
    number in seconds is read too."""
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


def _domain(value: Any) -> str:
    """The custom domain of a site: an https URL or a bare host.

    Netlify answers with the domain alone (``acme.example``) but it may also
    answer with a full URL: only the https one is kept, and anything that
    is not a host is dropped.
    """
    raw = _text(value)
    if not raw:
        return ""
    if "://" in raw:
        return raw if raw.startswith("https://") else ""
    return raw if re.fullmatch(r"[A-Za-z0-9.\-]+", raw) else ""


def _records(answer: Any, key: str, what: str) -> list[dict]:
    """The records of an answer, whatever shape it comes in.

    Netlify answers with a plain list of sites; a list wrapped in an object
    is read too, so a change of shape upstream does not break the sync.
    """
    if isinstance(answer, dict):
        answer = answer.get(key)
    if not isinstance(answer, list):
        raise base.TokenError("bad_response",
                              f"netlify: the {what} answer is not a list", 502)
    return [x for x in answer if isinstance(x, dict)]


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and Netlify answers."""
    answer = _get(c, "/api/v1/user")
    if not isinstance(answer, dict):
        raise base.TokenError("bad_response", "netlify: the answer is not a user", 502)
    name = _text(answer.get("full_name"))
    email = _text(answer.get("email"))
    if name and email:
        return f"{name} ({email})"
    return name or email or "Netlify"


def _site_item(site: dict) -> base.Item:
    """One site, as a vault document."""
    sid = _text(site.get("id"))
    name = _text(site.get("name"))
    link = _url(site.get("url"))
    domain = _domain(site.get("custom_domain"))
    state = _text(site.get("state"))
    updated = _ts(site.get("updated_at"))
    lines = [f"Netlify site: {name or sid}"]
    if sid:
        lines.append(f"id: {sid}")
    if name:
        lines.append(f"name: {name}")
    if link:
        lines.append(f"url: {link}")
    if domain:
        lines.append(f"custom_domain: {domain}")
    if state:
        lines.append(f"state: {state}")
    moment = _moment(site.get("updated_at"))
    if moment:
        lines.append(f"updated: {moment}")
    tags = ["netlify", "site"]
    if state:
        tags.append(_slug(state))
    if name:
        tags.append(_slug(name))
    return base.Item(kind="site", key=sid, title=name or f"Site {sid}",
                     content="\n".join(lines),
                     url=link, updated=updated,
                     tags=tuple(t for t in tags if t))


def _sites(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The sites the token can read, and whether there were more than we
    read."""
    answer = _get(c, "/api/v1/sites", {"per_page": LIMIT})
    sites = _records(answer, "sites", "sites")
    sites = [s for s in sites if _text(s.get("id"))]
    # A full page means there may be more behind it: say so, so nothing is
    # pruned as if the set were complete.
    return sites[:LIMIT], len(sites) >= LIMIT


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the sites of the account, as vault documents."""
    sites, more = _sites(c)
    for site in sites:
        yield _site_item(site)
    if more:
        # More was there than we read: say so, so nothing is pruned as if the
        # set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="netlify", name="Netlify", auth="token", allowed_hosts=("api.netlify.com",),
        description="The sites of your Netlify account",
        description_es="Los sitios de tu cuenta de Netlify",
        category="work", brand="#0E1E25",
        docs_url="https://docs.netlify.com/api-and-cli-guides/get-started-with-api/",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import sites into the vault",
                                        base.sync_action("netlify"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de acceso personal de Netlify (Netlify -> Ajustes del usuario -> Tokens de acceso personal). El token viaja solo en la cabecera Authorization: Bearer y se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Netlify.",
    token_help_en="Paste your Netlify personal access token (Netlify -> User settings -> Personal access tokens). The token travels only in the Authorization: Bearer header and is stored only in the system keychain. Read-only: nothing is ever written to Netlify.",
))

"""Confluence Cloud (site + email + API token) — read-only: the pages your
team touched last land in the vault as clean, searchable documents.

The credential is an **Atlassian API token**: a token paired with the email
of the account, plus the site it belongs to. The three travel in a single
paste — ``<sitio>|<correo>:<token>`` — and the whole thing lives only in the
OS keychain (``connector_tokens``): it is never written to the database,
never logged, never put in a URL and never pasted into a document.

The site is the one host that is not known in advance, so it travels with
the credential: the kit only talks to it over https and only when it
resolves to a public address, the same rule the RSS connector applies to
the feeds the user configures.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 most recently modified pages of the site.
"""
from __future__ import annotations

import base64
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

LIMIT = 25                       # how many recent pages are read
CREDENTIAL_FORMAT = "sitio|correo:token_api"

# A Confluence Cloud site is a host name (``acme.atlassian.net``, or the
# custom domain the organisation uses). The value is never echoed back in an
# error: the message says what is wrong, not what was pasted.
SITE_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
                     r"(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")

# The two failures a user can fix by themselves. The credential is never
# part of the message: a message can end up in a log, in the audit trail or
# on screen.
AUTH_401 = ("confluence: the credential was rejected (401). Check the site, the "
            "email and the API token (id.atlassian.com → Security → API tokens).")
AUTH_403 = ("confluence: the account cannot read this site (403). The API token "
            "needs the read scope on the spaces and pages of the site.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _site(raw: str) -> str:
    """The site host, from ``acme.atlassian.net`` or ``https://acme.atlassian.net``.

    The value is never echoed back in an error: the message says what is
    wrong, not what was pasted.
    """
    host = (raw or "").strip().lower()
    if "://" in host:
        host = host.split("://", 1)[1]
    host = host.split("/", 1)[0].strip()
    if ":" in host:                    # a port is not part of the site
        host = host.split(":", 1)[0].strip()
    if not SITE_RE.fullmatch(host):
        raise ValueError("confluence: the site must be the host of your "
                         "Confluence Cloud site (for example acme.atlassian.net)")
    return host


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: ``<sitio>|<correo>:<api_token>``.

    What the kit gets is the Authorization header Confluence Cloud asks for
    (Basic, with the email and the API token) and the host it may talk to.
    The credential itself stays in the keychain: only the header travels.
    """
    site, sep, rest = (paste or "").strip().partition("|")
    if not sep:
        raise ValueError(f"confluence: the credential must be «{CREDENTIAL_FORMAT}»")
    email, sep2, api_token = rest.strip().partition(":")
    email = email.strip()
    api_token = api_token.strip()
    if not sep2 or "@" not in email or not api_token:
        raise ValueError(f"confluence: the credential must be «{CREDENTIAL_FORMAT}»")
    host = _site(site)
    raw = f"{email}:{api_token}".encode()
    return dict(site=host, email=email,
                header="Basic " + base64.b64encode(raw).decode("ascii"),
                hosts=(host,))


def _url(c: base.TokenClient, path: str) -> str:
    site = str(c.parts.get("site") or "")
    if not site:
        raise base.TokenError("bad_config", "confluence: the credential has no site", 400)
    return f"https://{site}{path}"


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Confluence resource and map its failures to the kit's errors.

    Confluence answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", _url(c, path), params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found",
                              "confluence: not found (404). Check the site: a "
                              "Confluence Cloud site answers under /wiki.", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "confluence: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"confluence: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"confluence: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "confluence: the answer is not JSON", 502) from None


def _ts(value: Any) -> int:
    """Confluence sends ISO timestamps (``2024-05-01T10:00:00.000Z``)."""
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


def _day(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d") if ts else ""


def _text(value: Any) -> str:
    return str(value or "").strip()


def _results(answer: Any, what: str) -> list[dict]:
    """The records of an answer, whatever shape it comes in.

    Confluence answers with a ``results`` list; a plain list is read too,
    so a change of shape upstream does not break the sync.
    """
    if isinstance(answer, dict):
        answer = answer.get("results")
    if not isinstance(answer, list):
        raise base.TokenError("bad_response",
                              f"confluence: the {what} answer is not a list", 502)
    return [x for x in answer if isinstance(x, dict)]


def whoami(c: base.TokenClient) -> str:
    """The connection test: the site answers and its spaces can be read."""
    spaces = _results(_get(c, "/wiki/api/v2/spaces", dict(limit=1)), "spaces")
    site = _text(c.parts.get("site"))
    name = _text(spaces[0].get("name")) if spaces else ""
    return f"{name} ({site})" if name and site else (name or site or "Confluence")


def _page_item(page: dict, site: str) -> base.Item:
    """One page, as a vault document."""
    pid = _text(page.get("id"))
    title = _text(page.get("title"))
    space = _text(page.get("spaceId"))
    status = _text(page.get("status"))
    version = page.get("version")
    version = version if isinstance(version, dict) else {}
    number = _text(version.get("number"))
    updated = _ts(version.get("when"))
    links = page.get("_links")
    links = links if isinstance(links, dict) else {}
    webui = _text(links.get("webui")) or _text(links.get("tinyui"))
    url = f"https://{site}/wiki{webui}" if webui else ""

    lines = [f"Confluence page {pid}"]
    for label, value in (("title", title), ("space", space), ("status", status),
                         ("version", number), ("updated", _day(updated))):
        if value:
            lines.append(f"{label}: {value}")
    tags = tuple(t for t in ("confluence", "page", status.lower()) if t)[:10]
    return base.Item(kind="page", key=pid, title=title or f"Page {pid}",
                     content="\n".join(lines),
                     url=url,
                     updated=updated,
                     tags=tags)


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the pages modified last, as vault documents."""
    query = dict(limit=LIMIT, sort="-modified-date")
    pages = _results(_get(c, "/wiki/api/v2/pages", query), "pages")
    site = _text(c.parts.get("site"))
    for page in pages[:LIMIT]:
        if _text(page.get("id")):
            yield _page_item(page, site)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="confluence", name="Confluence", auth="token", allowed_hosts=("*.atlassian.net",),
        description="Recent pages of your Confluence site",
        description_es="Páginas recientes de tu sitio de Confluence",
        category="work", brand="#1868DB",
        docs_url="https://id.atlassian.com/manage-profile/security/api-tokens",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import pages into the vault",
                                        base.sync_action("confluence"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The credential is more than one secret (site + email + API token): the
    # connector reads the paste and the kit sends only the header it asks
    # for. The site itself is not in ``allowed_hosts`` — it travels with the
    # credential, and the kit checks that it resolves to a public address.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu credencial de Confluence Cloud con este formato: «sitio|correo:token» (por ejemplo «acme.atlassian.net|ana@acme.com:ATATT3xxxx»). El token de API se crea en id.atlassian.com → Seguridad → Tokens de API. Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Confluence.",
    token_help_en="Paste your Confluence Cloud credential like this: «site|email:token» (for example «acme.atlassian.net|ana@acme.com:ATATT3xxxx»). Create the API token in id.atlassian.com → Security → API tokens. It is stored only in the system keychain. Read-only: nothing is ever written to Confluence.",
))

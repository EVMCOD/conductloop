"""Jira Cloud (site + email + API token) — read-only: the issues you touched
last land in the vault as clean, searchable documents.

The credential is a **Jira Cloud API token**: an Atlassian API token paired
with the email of the account, plus the site it belongs to. The three travel
in a single paste — ``<sitio>|<correo>:<token>`` — and the whole thing lives
only in the OS keychain (``connector_tokens``): it is never written to the
database, never logged, never put in a URL and never pasted into a document.

The site is the one host that is not known in advance, so it travels with
the credential: the kit only talks to it over https and only when it
resolves to a public address, the same rule the RSS connector applies to the
feeds the user configures.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 most recently updated issues of the site.
"""
from __future__ import annotations

import base64
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

LIMIT = 25                       # how many recent issues are read
JQL = "ORDER BY updated DESC"
FIELDS = "summary,status,priority,assignee,updated,issuetype"
# A Jira Cloud site is always <algo>.atlassian.net (unless the organisation
# pays for a custom domain, which this connector does not pretend to know).
SITE_RE = re.compile(r"^[a-z0-9][a-z0-9.-]*\.atlassian\.net$")
CREDENTIAL_FORMAT = "site|email:api_token"

# The two failures a user can fix by themselves. The credential is never
# part of the message: a message can end up in a log, in the audit trail or
# on screen.
AUTH_401 = ("jira: the credential was rejected (401). Check the site, the email "
            "and the API token (id.atlassian.com → Security → API tokens).")
AUTH_403 = ("jira: the account cannot read this site (403). The API token needs "
            "the Browse projects and Read issue permissions on the site.")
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
    if not SITE_RE.fullmatch(host):
        raise ValueError("jira: the site must be a Jira Cloud site "
                         "(for example acme.atlassian.net)")
    return host


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: ``<site>|<email>:<api_token>``.

    What the kit gets is the Authorization header Jira Cloud asks for
    (Basic, with the email and the API token) and the host it may talk to.
    The credential itself stays in the keychain: only the header travels.
    """
    site, sep, rest = (paste or "").strip().partition("|")
    if not sep:
        raise ValueError(f"jira: the credential must be «{CREDENTIAL_FORMAT}»")
    email, sep2, api_token = rest.strip().partition(":")
    email = email.strip()
    api_token = api_token.strip()
    if not sep2 or "@" not in email or not api_token:
        raise ValueError(f"jira: the credential must be «{CREDENTIAL_FORMAT}»")
    host = _site(site)
    raw = f"{email}:{api_token}".encode()
    return dict(site=host, email=email,
                header="Basic " + base64.b64encode(raw).decode("ascii"),
                hosts=(host,))


def _url(c: base.TokenClient, path: str) -> str:
    site = str(c.parts.get("site") or "")
    if not site:
        raise base.TokenError("bad_config", "jira: the credential has no site", 400)
    return f"https://{site}{path}"


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Jira resource and map its failures to the kit's errors.

    Jira answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", _url(c, path), params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "jira: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"jira: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"jira: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "jira: the answer is not JSON", 502) from None


def _ts(value: Any) -> int:
    """Jira sends ISO timestamps (``2024-05-01T10:00:00.000+0000``)."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value).strip()
    if not s:
        return 0
    s = s.replace("Z", "+00:00")
    m = re.search(r"([+-]\d{2})(\d{2})$", s)
    if m:
        s = s[:m.start()] + m.group(1) + ":" + m.group(2)
    try:
        return int(datetime.fromisoformat(s).timestamp())
    except ValueError:
        return 0


def _day(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d") if ts else ""


def _text(value: Any) -> str:
    return str(value or "").strip()


def _name(value: Any) -> str:
    """A field that arrives as an object with a ``name`` inside."""
    if isinstance(value, dict):
        return _text(value.get("name"))
    return _text(value)


def _assignee(value: Any) -> str:
    """Who the issue is assigned to, as one readable name."""
    if not isinstance(value, dict):
        return _text(value)
    return _text(value.get("displayName") or value.get("emailAddress"))


def whoami(c: base.TokenClient) -> str:
    """The connection test: the account is accepted and the site answers."""
    me = _get(c, "/rest/api/3/myself")
    label = ""
    if isinstance(me, dict):
        label = _text(me.get("displayName") or me.get("emailAddress"))
    site = _text(c.parts.get("site"))
    return f"{label} ({site})" if label and site else (label or site or "Jira")


def _issue(issue: dict, site: str) -> base.Item:
    key = _text(issue.get("key"))
    fields = issue.get("fields")
    fields = fields if isinstance(fields, dict) else {}
    summary = _text(fields.get("summary"))
    status = _name(fields.get("status"))
    priority = _name(fields.get("priority"))
    assignee = _assignee(fields.get("assignee"))
    kind = _name(fields.get("issuetype"))
    updated = _ts(fields.get("updated"))
    lines = [f"Jira issue {key}"]
    for label, value in (("summary", summary), ("status", status), ("priority", priority),
                         ("assignee", assignee), ("updated", _day(updated))):
        if value:
            lines.append(f"{label}: {value}")
    title = " · ".join(p for p in (key, summary) if p)
    tags = tuple(t for t in ("jira", kind.lower(), status.lower(), priority.lower()) if t)[:10]
    return base.Item(kind="issue", key=key, title=title,
                     content="\n".join(lines),
                     url=f"https://{site}/browse/{key}",
                     updated=updated,
                     tags=tags)


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the issues touched last, as vault documents."""
    answer = _get(c, "/rest/api/3/search/jql",
                  {"jql": JQL, "maxResults": LIMIT, "fields": FIELDS})
    issues = answer.get("issues") if isinstance(answer, dict) else None
    if not isinstance(issues, list):
        raise base.TokenError("bad_response", "jira: the answer is not a list of issues", 502)
    site = _text(c.parts.get("site"))
    for issue in issues:
        if isinstance(issue, dict) and issue.get("key"):
            yield _issue(issue, site)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="jira", name="Jira", auth="token", allowed_hosts=("*.atlassian.net",),
        description="Recent issues of your Jira site",
        description_es="Incidencias recientes de tu sitio de Jira",
        category="work", brand="#1868DB",
        docs_url="https://id.atlassian.com/manage-profile/security/api-tokens",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import issues into the vault",
                                        base.sync_action("jira"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The credential is more than one secret (site + email + API token): the
    # connector reads the paste and the kit sends only the header it asks
    # for. The site itself is not in ``allowed_hosts`` — it travels with the
    # credential, and the kit checks that it resolves to a public address.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu credencial de Jira Cloud con este formato: «sitio|correo:token» (por ejemplo «acme.atlassian.net|ana@acme.com:ATATT3xxxx»). El token de API se crea en id.atlassian.com → Seguridad → Tokens de API. Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Jira.",
    token_help_en="Paste your Jira Cloud credential like this: «site|email:token» (for example «acme.atlassian.net|ana@acme.com:ATATT3xxxx»). Create the API token in id.atlassian.com → Security → API tokens. It is stored only in the system keychain. Read-only: nothing is ever written to Jira.",
))

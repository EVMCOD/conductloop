"""Fly.io (API Token) - read-only: the apps of the organization land in the
vault as clean, searchable documents.

The credential is a **Fly.io API Token**: a token that belongs to one person
and to the read access that person granted. It lives only in the OS keychain
(``connector_tokens``): it is never written to the database, never logged,
never put in a URL and never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

The organization is a second, harmless piece of information: an ``org_slug``
that says which organization the apps are read from (``personal`` when the
user says nothing). It is not a secret: it is configuration, kept with the
connector and never mixed with the token.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 first apps the token can read.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.machines.dev/v1"
CONSOLE = "https://fly.io/apps"
LIMIT = 25                       # how many apps are read
DEFAULT_ORG = "personal"         # the organization when the user says none
NO_ARGUMENTS = {"type": "object", "properties": {}, "required": []}

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("flyio: the API token was rejected (401). Paste a valid Fly.io API "
          "token (Fly.io -> Account -> Personal access tokens) and make sure "
          "it is not revoked."),
    403: ("flyio: the token was accepted but may not read this (403). Make "
          "sure the token belongs to an organization the apps can be read "
          "from and that it has not expired."),
}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Fly.io resource and map its failures to the kit's errors.

    Fly.io answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found",
                              "flyio: not found (404). Check the organization "
                              "(org_slug) and that the apps are there", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "flyio: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"flyio: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"flyio: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "flyio: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Fly.io sends ISO timestamps (``2024-05-02T09:15:00Z``); a number in
    seconds is read too."""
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


def _network(network: Any) -> str:
    """The network of an app, as a readable line.

    Fly.io answers with an object (the flynet part of it); the parts that
    are on are the ones that are kept.
    """
    if isinstance(network, dict):
        return ", ".join(str(k) for k, v in network.items() if v)
    return _text(network)


def _records(answer: Any, key: str, what: str) -> list[dict]:
    """The records of an answer, whatever shape it comes in.

    Fly.io answers with a plain list of apps; a list wrapped in an object is
    read too, so a change of shape upstream does not break the sync.
    """
    if isinstance(answer, dict):
        answer = answer.get(key)
    if not isinstance(answer, list):
        raise base.TokenError("bad_response",
                              f"flyio: the {what} answer is not a list", 502)
    return [x for x in answer if isinstance(x, dict)]


def _org_slug(config: dict | None = None) -> str:
    """The organization the apps are read from.

    It is configuration, not a secret: it comes from the connector's own
    settings and it travels in the query string, where the API expects it.
    """
    cfg = config if isinstance(config, dict) else {}
    slug = _text(cfg.get("org_slug")).lower()
    return slug or DEFAULT_ORG


def _org_of(c: base.TokenClient) -> str:
    """The organization the user configured, read from the connector's own
    settings. The connection test asks for the apps of that organization."""
    try:
        return _org_slug(base.config_of(c.nc))
    except Exception:
        # No settings yet (first connection): the default organization.
        return DEFAULT_ORG


def _machines(app: dict) -> int:
    """How many machines an app has. A number is read; anything else is 0."""
    count = app.get("machine_count")
    if isinstance(count, bool) or not isinstance(count, (int, float)):
        return 0
    return int(count)


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and Fly.io answers."""
    org = _org_of(c)
    answer = _get(c, "/apps", {"org_slug": org})
    _records(answer, "apps", "apps")
    return f"Fly.io ({org})"


def _app_item(app: dict) -> base.Item:
    """One app, as a vault document."""
    aid = _text(app.get("id"))
    name = _text(app.get("name"))
    status = _text(app.get("status"))
    org = _text(app.get("org_slug"))
    machines = _machines(app)
    network = _network(app.get("network"))
    lines = [f"Fly.io app: {name or aid}"]
    if aid:
        lines.append(f"id: {aid}")
    if name:
        lines.append(f"name: {name}")
    if status:
        lines.append(f"status: {status}")
    if org:
        lines.append(f"org: {org}")
    if machines:
        lines.append(f"machines: {machines}")
    if network:
        lines.append(f"network: {network}")
    moment = _moment(app.get("updated_at"))
    if moment:
        lines.append(f"updated: {moment}")
    doc_tags = ["flyio", "app"]
    if status:
        doc_tags.append(_slug(status))
    if org:
        doc_tags.append(_slug(org))
    if network:
        doc_tags.append(_slug(network))
    return base.Item(kind="app", key=aid, title=name or f"App {aid}",
                     content="\n".join(lines),
                     url=f"{CONSOLE}/{name}" if name else "",
                     updated=_ts(app.get("updated_at")),
                     tags=tuple(t for t in doc_tags if t))


def _apps(c: base.TokenClient, org: str) -> tuple[list[dict], bool]:
    """The apps the token can read, and whether there were more than we
    read."""
    answer = _get(c, "/apps", {"org_slug": org})
    apps = _records(answer, "apps", "apps")
    apps = [a for a in apps if _text(a.get("id"))]
    # A full page means there may be more behind it: say so, so nothing is
    # pruned as if the set were complete.
    return apps[:LIMIT], len(apps) >= LIMIT


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the apps of the organization, as vault documents."""
    org = _org_slug(config)
    apps, more = _apps(c, org)
    for app in apps:
        yield _app_item(app)
    if more:
        # More was there than we read: say so, so nothing is pruned as if the
        # set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="flyio", name="Fly.io", auth="token",
        allowed_hosts=("api.machines.dev",),
        description="Your Fly.io apps, their status and their machines",
        description_es="Tus apps de Fly.io, su estado y sus máquinas",
        category="work", brand="#7C3AED",
        docs_url="https://fly.io/docs/machines/api/",
        actions={
            "sync": registry.ActionSpec("sync", "read",
                                        "Import apps into the vault",
                                        base.sync_action("flyio"),
                                        input_schema=NO_ARGUMENTS),
        }),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    config_fields=(base.ConfigField("org_slug", "text",
                                    "Organización (slug; vacío = personal)",
                                    "Organization (slug; empty = personal)",
                                    pattern=r"[a-z0-9][a-z0-9\-_]{0,63}"),),
    token_help_es="Pega tu token de API de Fly.io (Fly.io -> Cuenta -> Tokens de acceso personal). El token viaja solo en la cabecera Authorization: Bearer y se guarda solo en el llavero del sistema. La organización (personal por defecto) va en la configuración del conector. Solo lectura: nunca se escribe nada en Fly.io.",
    token_help_en="Paste your Fly.io API token (Fly.io -> Account -> Personal access tokens). The token travels only in the Authorization: Bearer header and is stored only in the system keychain. The organization (personal by default) lives in the connector settings. Read-only: nothing is ever written to Fly.io.",
))

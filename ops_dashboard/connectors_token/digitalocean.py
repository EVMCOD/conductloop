"""DigitalOcean (Personal Access Token) - read-only: the droplets and the
App Platform apps of the account land in the vault as clean, searchable
documents.

The credential is a **DigitalOcean Personal Access Token**: a token that
belongs to one person and to the read access that person granted. It lives
only in the OS keychain (``connector_tokens``): it is never written to the
database, never logged, never put in a URL and never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 first droplets and the 25 first App Platform apps the token can
read.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.digitalocean.com/v2"
CONSOLE = "https://cloud.digitalocean.com"
LIMIT = 25                       # how many droplets and apps are read
PAGE = {"per_page": LIMIT}       # the first page, of the size we read
NO_ARGUMENTS = {"type": "object", "properties": {}, "required": []}

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("digitalocean: the personal access token was rejected (401). Paste "
          "a valid DigitalOcean personal access token (DigitalOcean -> "
          "Account -> API Tokens -> Generate new token) and make sure it is "
          "not revoked."),
    403: ("digitalocean: the token was accepted but may not read this (403). "
          "Give the token the read scopes it needs (read:droplets, "
          "read:apps) and make sure it has not expired."),
}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a DigitalOcean resource and map its failures to the kit's errors.

    DigitalOcean answers with a JSON body and a status code; the kit speaks
    in error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "digitalocean: not found (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "digitalocean: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"digitalocean: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"digitalocean: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "digitalocean: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """DigitalOcean sends ISO timestamps (``2024-05-02T09:15:00Z``); a number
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


def _records(answer: Any, key: str, what: str) -> list[dict]:
    """The records of an answer, whatever shape it comes in.

    DigitalOcean answers with an object holding the list (droplets or apps);
    a plain list is read too, so a change of shape upstream does not break
    the sync.
    """
    if isinstance(answer, dict):
        answer = answer.get(key)
    if not isinstance(answer, list):
        raise base.TokenError("bad_response",
                              f"digitalocean: the {what} answer is not a list", 502)
    return [x for x in answer if isinstance(x, dict)]


def _has_more(answer: Any, count: int) -> bool:
    """Whether there was more than what was read.

    A full page means there may be more behind it: say so, so nothing is
    pruned as if the set were complete.
    """
    if count >= LIMIT:
        return True
    if isinstance(answer, dict):
        meta = answer.get("meta")
        if isinstance(meta, dict):
            total = meta.get("total")
            if isinstance(total, (int, float)) and total > count:
                return True
    return False


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and DigitalOcean answers."""
    answer = _get(c, "/account")
    account = answer.get("account") if isinstance(answer, dict) else None
    if not isinstance(account, dict):
        raise base.TokenError("bad_response", "digitalocean: the answer is not an account", 502)
    email = _text(account.get("email"))
    status = _text(account.get("status"))
    if status and status.lower() not in ("active", ""):
        raise base.TokenError("unauthorized", f"digitalocean: the account is {status}", 401)
    if email:
        return email
    uuid = _text(account.get("uuid"))
    return f"DigitalOcean account {uuid}" if uuid else "DigitalOcean"


def _addresses(networks: Any) -> list[str]:
    """The addresses of a droplet: the public one first, then the private
    one. Only what DigitalOcean answers is kept."""
    out: list[str] = []
    if not isinstance(networks, dict):
        return out
    v4 = networks.get("v4")
    if isinstance(v4, list):
        entries = [e for e in v4 if isinstance(e, dict)]
        entries.sort(key=lambda e: 0 if _text(e.get("type")).lower() == "public" else 1)
        for e in entries:
            ip = _text(e.get("ip_address"))
            if ip:
                out.append(ip)
    return out[:4]


def _droplet_item(droplet: dict) -> base.Item:
    """One droplet, as a vault document."""
    did = _text(droplet.get("id"))
    name = _text(droplet.get("name"))
    status = _text(droplet.get("status"))
    region = droplet.get("region")
    region = _text(region.get("slug") or region.get("name")) if isinstance(region, dict) else _text(region)
    size = _text(droplet.get("size_slug"))
    image = droplet.get("image")
    image = _text(image.get("name")) if isinstance(image, dict) else _text(image)
    tags = droplet.get("tags")
    tags = [_text(t) for t in tags if _text(t)] if isinstance(tags, list) else []
    addresses = _addresses(droplet.get("networks"))
    lines = [f"DigitalOcean droplet: {name or did}"]
    if did:
        lines.append(f"id: {did}")
    if name:
        lines.append(f"name: {name}")
    if status:
        lines.append(f"status: {status}")
    if region:
        lines.append(f"region: {region}")
    if size:
        lines.append(f"size: {size}")
    if image:
        lines.append(f"image: {image}")
    if addresses:
        lines.append(f"ip: {', '.join(addresses)}")
    if tags:
        lines.append(f"tags: {', '.join(tags)}")
    moment = _moment(droplet.get("created_at"))
    if moment:
        lines.append(f"created: {moment}")
    doc_tags = ["digitalocean", "droplet"]
    if status:
        doc_tags.append(_slug(status))
    if region:
        doc_tags.append(_slug(region))
    return base.Item(kind="droplet", key=did, title=name or f"Droplet {did}",
                     content="\n".join(lines),
                     url=f"{CONSOLE}/droplets/{did}" if did else "",
                     updated=_ts(droplet.get("created_at")),
                     tags=tuple(t for t in doc_tags if t))


def _first_domain(domains: Any) -> str:
    """The first domain of an app, as a plain host."""
    if not isinstance(domains, list):
        return ""
    for d in domains:
        if isinstance(d, dict):
            host = _text(d.get("domain"))
        else:
            host = _text(d)
        if host:
            return host
    return ""


def _app_item(app: dict) -> base.Item:
    """One App Platform app, as a vault document."""
    aid = _text(app.get("id"))
    spec = app.get("spec")
    spec = spec if isinstance(spec, dict) else {}
    name = _text(spec.get("name"))
    region = _text(spec.get("region"))
    domain = _first_domain(spec.get("domains"))
    link = _url(app.get("live_url"))
    services = spec.get("services")
    services = [_text(s.get("name")) for s in services
                if isinstance(s, dict) and _text(s.get("name"))] if isinstance(services, list) else []
    deployment = app.get("active_deployment")
    phase = _text(deployment.get("phase")) if isinstance(deployment, dict) else ""
    lines = [f"DigitalOcean app: {name or aid}"]
    if aid:
        lines.append(f"id: {aid}")
    if name:
        lines.append(f"name: {name}")
    if region:
        lines.append(f"region: {region}")
    if domain:
        lines.append(f"domain: {domain}")
    if services:
        lines.append(f"services: {', '.join(services)}")
    if phase:
        lines.append(f"deployment: {phase}")
    moment = _moment(app.get("updated_at"))
    if moment:
        lines.append(f"updated: {moment}")
    doc_tags = ["digitalocean", "app"]
    if region:
        doc_tags.append(_slug(region))
    if phase:
        doc_tags.append(_slug(phase))
    return base.Item(kind="app", key=aid, title=name or f"App {aid}",
                     content="\n".join(lines),
                     url=link,
                     updated=_ts(app.get("updated_at")),
                     tags=tuple(t for t in doc_tags if t))


def _droplets(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The droplets the token can read, and whether there were more than we
    read."""
    answer = _get(c, "/droplets", PAGE)
    droplets = _records(answer, "droplets", "droplets")
    droplets = [d for d in droplets if _text(d.get("id"))]
    # A full page means there may be more behind it: say so, so nothing is
    # pruned as if the set were complete.
    return droplets[:LIMIT], _has_more(answer, len(droplets))


def _apps(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The App Platform apps the token can read, and whether there were more
    than we read."""
    answer = _get(c, "/apps", PAGE)
    apps = _records(answer, "apps", "apps")
    apps = [a for a in apps if _text(a.get("id"))]
    return apps[:LIMIT], _has_more(answer, len(apps))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the droplets and the apps of the account, as vault
    documents."""
    droplets, more_droplets = _droplets(c)
    for droplet in droplets:
        yield _droplet_item(droplet)
    apps, more_apps = _apps(c)
    for app in apps:
        yield _app_item(app)
    if more_droplets or more_apps:
        # More was there than we read: say so, so nothing is pruned as if the
        # set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="digitalocean", name="DigitalOcean", auth="token",
        allowed_hosts=("api.digitalocean.com",),
        description="Your DigitalOcean droplets and App Platform apps",
        description_es="Tus droplets de DigitalOcean y tus apps de App Platform",
        category="work", brand="#0080FF",
        docs_url="https://docs.digitalocean.com/reference/api/api-reference/",
        actions={
            "sync": registry.ActionSpec("sync", "read",
                                        "Import droplets and apps into the vault",
                                        base.sync_action("digitalocean"),
                                        input_schema=NO_ARGUMENTS),
        }),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de acceso personal de DigitalOcean (DigitalOcean -> Cuenta -> API Tokens -> Generar nuevo token) con los permisos de lectura (read:droplets, read:apps). El token viaja solo en la cabecera Authorization: Bearer y se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en DigitalOcean.",
    token_help_en="Paste your DigitalOcean personal access token (DigitalOcean -> Account -> API Tokens -> Generate new token) with the read scopes (read:droplets, read:apps). The token travels only in the Authorization: Bearer header and is stored only in the system keychain. Read-only: nothing is ever written to DigitalOcean.",
))

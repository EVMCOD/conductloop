"""Datadog (API key + application key) - read-only: the monitors of the
account land in the vault as clean, searchable documents.

The credential is a **Datadog API key + application key**: two secrets that
belong to one person and to the read access that person granted. They travel
in a single paste - ``<api_key>:<app_key>`` - and the whole thing lives only
in the OS keychain (``connector_tokens``): it is never written to the
database, never logged, never put in a URL and never pasted into a document.

Datadog does not want them in an ``Authorization`` header: it wants two
headers of its own, ``DD-API-KEY`` and ``DD-APPLICATION-KEY``. So the
connector reads its own credential, keeps the two keys in the parts of the
credential and sends those two headers itself. The kit puts nothing in a
URL, and the keys travel in headers only.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 first monitors of the account.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.datadoghq.com"
CONSOLE = "https://app.datadoghq.com/monitors"
LIMIT = 25                      # how many monitors are read
MAX_MONITORS = 25               # how many monitors are read in total
MAX_MESSAGE = 600               # how much of a message is kept
NO_ARGUMENTS = {"type": "object", "properties": {}, "required": []}

# The two failures a user can fix by themselves. The keys are never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("datadog: the credential was rejected (401). Paste a valid API key "
          "and application key (Datadog -> Organization Settings -> API Keys) "
          "as «api_key:app_key»."),
    403: ("datadog: the keys were accepted but may not read this (403). Give "
          "the application key read access to the monitors, and check that "
          "the API key and the application key belong to the same "
          "organization and have not been revoked."),
}
# Datadog may answer a validation with a body that says the keys are not good.
AUTH_INVALID = ("datadog: the keys were rejected. Paste a valid API key and "
                "application key (Datadog -> Organization Settings -> API "
                "Keys) as «api_key:app_key».")


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: ``<api_key>:<app_key>``, and nothing else.

    What the kit gets is the two keys the Datadog headers are built from.
    The credential itself stays in the keychain; only the headers travel.
    Nothing from the paste is echoed back - the message says what is wrong,
    never what was pasted.
    """
    raw = (paste or "").strip()
    api_key, sep, app_key = raw.partition(":")
    api_key = api_key.strip()
    app_key = app_key.strip()
    if not sep or not api_key or not app_key or ":" in app_key:
        raise ValueError("datadog: the credential must be «api_key:app_key»")
    if any(ch.isspace() for ch in api_key + app_key):
        raise ValueError("datadog: paste the keys without spaces")
    if len(api_key) > 512 or len(app_key) > 512:
        raise ValueError("datadog: the credential must be «api_key:app_key»")
    return {"api_key": api_key, "app_key": app_key}


def _headers(c: base.TokenClient) -> dict[str, str]:
    """The two headers the keys travel in.

    The keys are read from the parts of the credential (the connector put
    them there), never from a URL and never from a third header.
    """
    api_key = str(c.parts.get("api_key") or "").strip()
    app_key = str(c.parts.get("app_key") or "").strip()
    if not api_key or not app_key:
        raise base.TokenError("not_connected",
                              "datadog: the credential is missing", 409)
    return {"DD-API-KEY": api_key, "DD-APPLICATION-KEY": app_key}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Datadog resource and map its failures to the kit's errors.

    Datadog answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", f"{API}{path}", params=params, headers=_headers(c))
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "datadog: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"datadog: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"datadog: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "datadog: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _flat(value: Any, limit: int = MAX_MESSAGE) -> str:
    """A message, in one line and bounded: it can be a whole page, and a
    vault document is not a page."""
    return " ".join(str(value or "").split())[:limit]


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Datadog sends ISO timestamps (``2024-05-02T09:15:00+00:00``)."""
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


def _tags(value: Any) -> list[str]:
    """The tags of a monitor, whatever shape they come in."""
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list):
        return []
    return [t for t in (_text(v) for v in value) if t]


def whoami(c: base.TokenClient) -> str:
    """The connection test: the keys are accepted and Datadog answers."""
    answer = _get(c, "/api/v1/validate")
    if isinstance(answer, dict) and answer.get("valid") is False:
        raise base.TokenError("unauthorized", AUTH_INVALID, 401)
    return "Datadog"


def _monitors(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The monitors of the account, and whether there were more than we read."""
    answer = _get(c, "/api/v1/monitor", {"page_size": LIMIT})
    rows: Any = answer
    if isinstance(answer, dict):
        # Some answers wrap the list in an object; both are read, so a change
        # of shape upstream does not break the sync.
        rows = answer.get("data")
        if not isinstance(rows, list):
            rows = answer.get("monitors")
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", "datadog: the answer is not a list of monitors", 502)
    monitors = [m for m in rows if isinstance(m, dict) and _text(m.get("id"))]
    return monitors[:MAX_MONITORS], len(monitors) >= MAX_MONITORS


def _monitor_item(monitor: dict) -> base.Item:
    """One monitor, as a vault document."""
    mid = _text(monitor.get("id"))
    name = _text(monitor.get("name")) or mid
    kind = _text(monitor.get("type"))
    state = _text(monitor.get("overall_state"))
    message = _flat(monitor.get("message"))
    tags = _tags(monitor.get("tags"))
    lines = [f"Datadog monitor: {name}"]
    lines.append(f"id: {mid}")
    if name:
        lines.append(f"name: {name}")
    if kind:
        lines.append(f"type: {kind}")
    if state:
        lines.append(f"state: {state}")
    if message:
        lines.append(f"message: {message}")
    if tags:
        lines.append("tags: " + ", ".join(tags))
    created = _moment(monitor.get("created"))
    if created:
        lines.append(f"created: {created}")
    moment = _moment(monitor.get("modified"))
    if moment:
        lines.append(f"modified: {moment}")
    lines.append(f"link: {CONSOLE}/{mid}")
    doc_tags = ["datadog", "monitor", _slug(state), _slug(kind)]
    doc_tags += [_slug(t) for t in tags]
    return base.Item(kind="monitor", key=mid, title=name,
                     content="\n".join(lines),
                     url=f"{CONSOLE}/{mid}",
                     updated=_ts(monitor.get("modified")),
                     tags=tuple(t for t in doc_tags if t))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the monitors of the account, as vault documents."""
    monitors, more = _monitors(c)
    for monitor in monitors:
        yield _monitor_item(monitor)
    if more:
        # More was there than we read: say so, so nothing is pruned as if the
        # set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="datadog", name="Datadog", auth="token",
        allowed_hosts=("api.datadoghq.com",),
        description="Your Datadog monitors and the state they are in",
        description_es="Tus monitores de Datadog y el estado en el que están",
        category="work", brand="#632CA6",
        docs_url="https://docs.datadoghq.com/api/latest/authentication/",
        actions={
            "sync": registry.ActionSpec("sync", "read",
                                        "Import monitors into the vault",
                                        base.sync_action("datadog"),
                                        input_schema=NO_ARGUMENTS),
        }),
    # The two keys travel in two headers (``DD-API-KEY`` and
    # ``DD-APPLICATION-KEY``) and nowhere else: never in a URL, never in the
    # body, never in a document.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync,
    credential=credential,
    token_help_es="Pega tu clave de API y tu clave de aplicación de Datadog (Datadog -> Ajustes de la organización -> API Keys) como «api_key:app_key». Se guardan solo en el llavero del sistema y viajan solo en las cabeceras DD-API-KEY y DD-APPLICATION-KEY. Solo lectura: nunca se escribe nada en Datadog.",
    token_help_en="Paste your Datadog API key and application key (Datadog -> Organization Settings -> API Keys) as «api_key:app_key». They are stored only in the system keychain and travel only in the DD-API-KEY and DD-APPLICATION-KEY headers. Read-only: nothing is ever written to Datadog.",
))


"""Honeycomb (team API key) - read-only: the team and its datasets land in
the vault as clean, searchable documents.

The credential is a **Honeycomb team API key** (Honeycomb -> Team settings ->
API keys). It lives only in the OS keychain (``connector_tokens``): it is
never written to the database, never logged, never put in a URL and never
pasted into a document.

Honeycomb does not want the key in an ``Authorization`` header: it wants a
header of its own, ``X-Honeycomb-Team``. So the connector reads its own
credential and sends that header itself: the key travels in one header and
nowhere else - not in the query string, not in a path, not in a body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the team (``GET /auth``) and its datasets (``GET /datasets``).
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.honeycomb.io/1"
AUTH_PATH = "/auth"
TEAM_HEADER = "X-Honeycomb-Team"      # the header Honeycomb wants the key in
DATASETS_LIMIT = 25              # how many datasets are read
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The key is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("honeycomb: the team API key was rejected (401). Paste a valid "
            "Honeycomb API key (Honeycomb -> Team settings -> API keys) and "
            "make sure it has not been revoked.")
AUTH_403 = ("honeycomb: the key was accepted but may not read this (403). "
            "Check that the key belongs to this team and that it has not been "
            "revoked.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: the Honeycomb team API key, and nothing else.

    What the kit gets is the key the ``X-Honeycomb-Team`` header is built
    from. The credential itself stays in the keychain; only the header
    travels. Nothing from the paste is echoed back - the message says what
    is wrong, never what was pasted.
    """
    raw = (paste or "").strip()
    if not raw:
        raise ValueError("honeycomb: paste the team API key")
    if any(ch.isspace() for ch in raw):
        raise ValueError("honeycomb: paste the team API key without spaces")
    if len(raw) > 512:
        raise ValueError("honeycomb: the team API key is too long")
    return dict(api_key=raw)


def _headers(c: base.TokenClient) -> dict[str, str]:
    """The headers the key travels in.

    The key is read from the parts of the credential (the connector put it
    there), never from a URL and never from a second header.
    """
    key = str(c.parts.get("api_key") or "").strip()
    if not key:
        raise base.TokenError("not_connected", "honeycomb: the API key is missing", 409)
    headers = dict()
    headers[TEAM_HEADER] = key
    headers["Accept"] = "application/json"
    return headers


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Honeycomb resource and map its failures to the kit's errors.

    Honeycomb answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params, headers=_headers(c))
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "honeycomb: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "honeycomb: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"honeycomb: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"honeycomb: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "honeycomb: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """Honeycomb sends ISO timestamps (``2024-01-20T10:00:00Z``)."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    s = _text(value)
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


def _rows(answer: Any, what: str) -> list[dict]:
    """The rows of a Honeycomb list, whatever shape the answer comes in.

    Honeycomb answers with an object whose rows sit under the name of the
    resource (``datasets``); a plain list is read too, so a change of
    shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get(what)
        if rows is None:
            rows = answer.get("data")
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"honeycomb: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _team(answer: Any) -> dict:
    """The team, whether Honeycomb nests it or not."""
    if isinstance(answer, dict):
        inner = answer.get("api")
        if isinstance(inner, dict):
            return inner
        return answer
    return {}


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the team answers."""
    team = _team(_get(c, AUTH_PATH))
    name = _text(team.get("name"))
    return f"Honeycomb ({name})" if name else "Honeycomb"


def _team_item(team: dict) -> base.Item | None:
    """The team, as a vault document."""
    tid = _text(team.get("id"))
    name = _text(team.get("name"))
    if not tid and not name:
        return None
    lines = [f"Honeycomb team {name or tid}"]
    for label, value in (("id", tid),
                         ("name", name),
                         ("type", _text(team.get("type")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="team", key=tid or name, title=name or f"Team {tid}",
                     content="\n".join(lines),
                     tags=("honeycomb", "team"))


def _dataset_item(row: dict) -> base.Item | None:
    """One dataset, as a vault document."""
    slug = _text(row.get("slug")) or _text(row.get("name"))
    name = _text(row.get("name"))
    if not slug and not name:
        return None
    lines = [f"Honeycomb dataset {name or slug}"]
    for label, value in (("name", name),
                         ("slug", slug),
                         ("description", _text(row.get("description"))),
                         ("created at", _moment(row.get("created_at")
                                                or row.get("created"))),
                         ("last written", _moment(row.get("last_written")
                                                  or row.get("last_written_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="dataset", key=slug or name, title=name or f"Dataset {slug}",
                     content="\n".join(lines),
                     updated=_ts(row.get("last_written") or row.get("last_written_at"))
                     or _ts(row.get("created_at") or row.get("created")),
                     tags=("honeycomb", "dataset"))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the team and its datasets, as vault documents."""
    team = _team(_get(c, AUTH_PATH))
    item = _team_item(team)
    if item is not None:
        yield item

    rows = _rows(_get(c, "/datasets"), "datasets")
    for row in rows[:DATASETS_LIMIT]:
        item = _dataset_item(row)
        if item is not None:
            yield item
    if len(rows) >= DATASETS_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the team and its datasets into the vault",
                             base.sync_action("honeycomb"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="honeycomb", name="Honeycomb", auth="token",
        allowed_hosts=("api.honeycomb.io",),
        description="Your Honeycomb team and the datasets you send traces and events to",
        description_es="Tu equipo de Honeycomb y los datasets donde envías trazas y eventos",
        category="work", brand="#F5A623",
        docs_url="https://docs.honeycomb.io/api/",
        actions=ACTIONS),
    # The key travels in one header (``X-Honeycomb-Team``) and nowhere else:
    # never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync,
    credential=credential,
    token_help_es="Pega tu clave de API de equipo de Honeycomb (Honeycomb -> Ajustes del equipo -> Claves de API). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Honeycomb.",
    token_help_en="Paste your Honeycomb team API key (Honeycomb -> Team settings -> API keys). It is stored only in the system keychain. Read-only: nothing is ever written to Honeycomb.",
))

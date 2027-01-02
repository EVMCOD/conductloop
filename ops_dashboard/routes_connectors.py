"""Conectores page + API (connectors framework). Registered on the shared route
registry (imported from routes_meta), so server.py does not grow.

Every route is **local-only and same-origin**. On ``main`` the server reflects
any ``Origin`` with credentials and loopback POSTs skip CSRF (fixed by #24/#26,
still open), so this module carries its own guard instead of relying on them:

* loopback peer, no ``X-Forwarded-For`` / ``X-Relay`` (``handler._is_local``);
* ``Host`` must be a loopback name (DNS-rebinding);
* ``Origin`` (when sent) must equal ``http://<Host>``; ``Sec-Fetch-Site`` (when
  sent) must be ``same-origin`` or ``none``;
* POST bodies must be ``application/json`` (no simple cross-site form posts).

Confirming a queued write additionally needs the payload hash shown on the
confirmation card, so a stale or tampered request cannot run another payload.

No answer of the group is a 500 of the server:

* a body that is not an object, an id that is not an id and a name that is
  not a name are the 400 and the 404 of their own;
* a local database that cannot be read is an empty list, not a failure of
  the server — the page shows what it can and keeps working;
* a failure nobody expected (a keychain that broke, a provider that
  answered with nonsense) stays in the log: the client gets a clean answer
  and the traceback of the server never leaves the machine.
"""
from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import action_trust, connector_health, connector_schedule, mcp_catalog, mcp_install
from . import connector_actions as actions
from . import connector_oauth as oauth
from . import connector_registry as registry
from . import connector_store as store
from . import connector_tokens as tokens
from .routing import router

log = logging.getLogger(__name__)

_WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
PAGE_CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'none'")
MAX_BODY = 128 * 1024
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]")
_CLIENT_ID_RE = re.compile(r"^[\x21-\x7e]{1,256}$")
# The largest integer SQLite holds: a value above it cannot be a row, and
# the driver answers with an overflow that is not the caller's fault.
_MAX_SQLITE_INT = 2 ** 63 - 1
# The same number, named for what it is where an action id is expected.
_MAX_ACTION_ID = _MAX_SQLITE_INT


def _send_json(handler: Any, status: int, obj: dict) -> None:
    handler._send(status, json.dumps(obj, ensure_ascii=False, default=str).encode(),
                  "application/json; charset=utf-8")


def _err(handler: Any, status: int, code: str, message: str = "") -> None:
    _send_json(handler, status, {"ok": False, "error": code, "message": message or code})


def _host_ok(host: str) -> bool:
    host = (host or "").strip().lower()
    name = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
    return name in _LOOPBACK_HOSTS


def guard_failure(handler: Any) -> tuple[int, str] | None:
    """Return (status, code) if the request must be refused, else None."""
    if not handler._is_local():
        return 403, "local_only"
    host = handler.headers.get("Host") or ""
    if not _host_ok(host):
        return 421, "invalid_host"
    origin = handler.headers.get("Origin")
    if origin is not None and origin != f"http://{host}":
        return 403, "cross_origin"
    site = handler.headers.get("Sec-Fetch-Site")
    if site is not None and site not in ("same-origin", "none"):
        return 403, "cross_site"
    if handler.command == "POST":
        ctype = (handler.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            return 415, "json_required"
    return None


def _guarded(fn: Callable) -> Callable:
    def wrapper(handler: Any, **kw: Any) -> None:
        bad = guard_failure(handler)
        if bad:
            _err(handler, bad[0], bad[1], "connectors are only reachable from this Mac's own pages")
            return
        try:
            fn(handler, **kw)
        except (oauth.OAuthError, actions.ActionError) as e:
            _err(handler, e.status, e.code, str(e))
        except tokens.TokenStoreUnavailable as e:
            _err(handler, 503, "keychain_unavailable", str(e))
        except registry.RegistryError as e:
            _err(handler, 400, "bad_request", str(e))
        except (BrokenPipeError, ConnectionResetError):
            raise          # the client went away: there is nobody to answer
        except Exception as e:
            # A failure nobody expected is not a 500 of the server: the reason
            # stays in the log (with its traceback) and the client gets a
            # clean answer. A page of the dashboard asks these answers on
            # every visit, and a traceback in one of them is a broken page.
            log.warning("the connector route %s failed: %s: %s",
                        getattr(handler, "path", "?"), type(e).__name__, e, exc_info=True)
            _err(handler, 503, "unavailable", "the connectors could not answer")
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


def _body(handler: Any) -> dict:
    try:
        length = int(handler.headers.get("Content-Length", "0") or 0)
    except ValueError:
        length = -1
    if length < 0 or length > MAX_BODY:
        raise actions.ActionError("body_too_large", f"body must be <= {MAX_BODY} bytes", 413)
    raw = handler.rfile.read(length) if length else b"{}"
    try:
        data = json.loads(raw.decode("utf-8") or "{}")
    except (UnicodeDecodeError, ValueError) as e:
        raise actions.ActionError("bad_json", "body must be a JSON object") from e
    if not isinstance(data, dict):
        raise actions.ActionError("bad_json", "body must be a JSON object")
    return data


# ── the shape of a body ────────────────────────────────────────────────────
#
# The guard of the request layer (the server) already refuses a body that is
# not an object. What is left is the shape of the fields *inside* it: a name
# that is a list, an id that is a string, a permission that is a number. Those
# are the 400 of their own — never an overflow of SQLite, never a 500.


def _text_field(data: dict, key: str, *, code: str, missing_code: str | None = None,
                required: bool = True, allow_empty: bool = False,
                max_len: int = 4096) -> str | None:
    """A field of the body, as text.

    A field that is not text — a list, a number, a bool, null — is a 400 of
    its own: the body of a request carries text where text is expected, and a
    value of another kind is not a name, a slug or a token.
    """
    raw = data.get(key)
    if raw is None:
        if required:
            raise actions.ActionError(missing_code or code, f"{key} is required")
        return None
    if not isinstance(raw, str):
        raise actions.ActionError(code, f"{key} must be a string")
    value = raw.strip()
    if not value and not allow_empty:
        raise actions.ActionError(missing_code or code, f"{key} is required")
    if len(value) > max_len:
        raise actions.ActionError(code, f"{key} must be at most {max_len} characters")
    return value


def _int_field(data: dict, key: str, *, code: str, required: bool = False) -> int | None:
    """A field of the body, as an integer a database can hold.

    A number too big for SQLite is a 400 of its own: the row it would name
    cannot exist, and the overflow of the driver is not the caller's fault.
    """
    raw = data.get(key)
    if raw is None:
        if required:
            raise actions.ActionError(code, f"{key} is required")
        return None
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise actions.ActionError(code, f"{key} must be an integer")
    if raw > _MAX_SQLITE_INT or raw < -_MAX_SQLITE_INT:
        raise actions.ActionError(code, f"{key} is too large to be an id")
    return raw


def _dict_field(data: dict, key: str, *, code: str, required: bool = False) -> dict | None:
    """A field of the body, as an object."""
    raw = data.get(key)
    if raw is None:
        if required:
            raise actions.ActionError(code, f"{key} is required")
        return None
    if not isinstance(raw, dict):
        raise actions.ActionError(code, f"{key} must be an object")
    return raw


def _spec(connector_id: str) -> registry.ConnectorSpec:
    spec = registry.get(connector_id)
    if spec is None:
        raise actions.ActionError("unknown_connector", connector_id, 404)
    return spec


def _installed_mcp_names() -> set[str]:
    """The names of the MCP servers that are already in the local store.

    The catalogue says which of its servers are already there, so the page
    draws an "Added" badge instead of offering to add them again. A store
    that cannot be read is an empty store: the page offers the button, and
    the install answers the truth of what it finds.
    """
    from . import db
    try:
        return {str(row.get("name") or "") for row in db.list_mcp_servers()}
    except Exception as e:
        log.warning("the MCP servers could not be listed: %s", e)
        return set()


def _action_id(raw: str) -> int:
    """The id of a pending action — or a clean 404.

    A path segment carries whatever the client sends: a number too big for
    the database, a digit of another alphabet, a superscript. The action of
    an id that cannot exist is a 404, never an overflow of SQLite.
    """
    if not raw.isdigit() or not raw.isascii():
        raise actions.ActionError("unknown_action_id", raw, 404)
    value = int(raw)
    if value > _MAX_ACTION_ID:
        raise actions.ActionError("unknown_action_id", raw, 404)
    return value


def connector_view(spec: registry.ConnectorSpec) -> dict[str, Any]:
    try:
        acc = store.get_account(spec.id)
    except Exception as e:
        # A local database that cannot be read is a card that says nothing is
        # connected: the page shows what it can, and it is not a 500.
        log.warning("the account of %s could not be read: %s", spec.id, e)
        acc = {"status": "disconnected", "permission": "read", "granted_scopes": [],
               "account_label": None, "client_id": None, "last_error": None, "connected_at": None}
    # The credential's expiry, so the card can tell the truth instead of
    # failing later. "Connect once" is only true for a personal token; an
    # OAuth credential has a date, and the user should see it.
    try:
        cred = oauth.credential_state(spec.id)
    except Exception:
        cred = {}
    return {**spec.public(), "status": acc["status"], "permission": acc["permission"],
            "granted_scopes": acc["granted_scopes"], "account_label": acc["account_label"],
            "client_id": acc["client_id"] or "", "client_id_set": bool(acc["client_id"] or spec.default_client_id),
            "last_error": acc["last_error"], "connected_at": acc["connected_at"],
            "credential": cred}


# ---------- page ----------

def _serve_web(name: str, ctype: str, headers: dict | None = None) -> Callable:
    @_guarded
    def serve(handler: Any) -> None:
        with open(os.path.join(_WEB_DIR, name), "rb") as fh:
            body = fh.read()
        handler._send(200, body, ctype, headers or None)
    serve.__name__ = f"serve_{name.replace('.', '_').replace('-', '_')}"
    return serve


router.add("GET", "/connectors", _serve_web("connectors.html", "text/html; charset=utf-8",
                                            {"Content-Security-Policy": PAGE_CSP}))
router.add("GET", "/connectors.css", _serve_web("connectors.css", "text/css; charset=utf-8"))


# ---------- API ----------

@router.get("/api/connectors")
@_guarded
def connectors_list(handler: Any) -> None:
    from . import db
    legacy = 0
    try:
        legacy = len(db.list_connections())
    except Exception:
        legacy = 0
    try:
        cards = [connector_view(s) for s in registry.all_specs() if s.auth != "mcp"]
    except Exception as e:
        # A list that cannot be read is an empty list: the page shows nothing
        # and it is not a 500 of the server.
        log.warning("the connectors could not be listed: %s", e)
        cards = []
    try:
        pending = len(actions.list_actions("pending"))
    except Exception as e:
        log.warning("the pending actions could not be listed: %s", e)
        pending = 0
    _send_json(handler, 200, {"ok": True, "keychain": tokens.available(),
                              "connectors": cards,
                              "pending": pending,
                              "legacy_token_connections": legacy})


@router.get("/api/connectors/mcp-catalog")
@_guarded
def connectors_mcp_catalog(handler: Any) -> None:
    """The curated catalogue of MCP servers: a hundred and twenty-six popular ones, one click away.

    The list is written in the code (``mcp_catalog.py``): what a person
    finds in one click is a product decision, not something the machine
    learns at runtime. Nothing here runs a server and no secret is here:
    the entry says which key a server needs, and the person types it.

    Every entry says whether the server is already in the local MCP
    configuration (``installed``), so the page can draw an "Added" badge
    instead of offering to add it again.

    A catalogue that cannot be read is an empty catalogue: the page shows
    nothing and it is not a 500 of the server.
    """
    try:
        entries = mcp_catalog.entries()
    except Exception as e:
        log.warning("the MCP catalogue could not be read: %s", e)
        entries = []
    installed = _installed_mcp_names()
    for entry in entries:
        entry["installed"] = entry.get("id") in installed
    _send_json(handler, 200, {"ok": True, "catalog": entries, "count": len(entries)})


@router.post("/api/connectors/mcp-catalog/install")
@_guarded
def connectors_mcp_catalog_install(handler: Any) -> None:
    """Add a server of the catalogue to the local MCP configuration.

    One click on the catalogue: the server is written into the local MCP
    store, the same store the form of the page writes, so the card of the
    server shows it right away.

    The secrets are not written: their names are recorded (the card says
    "missing") and the person types the values, which go to the keychain.

    The answers are clean: a body that is not JSON, or one without an id,
    is a 400; an id that is not in the catalogue is a 404; and nothing
    here is a 500 of the server.
    """
    data = _body(handler)
    server_id = _text_field(data, "id", code="bad_id", missing_code="missing_id", max_len=64)
    if not server_id:
        raise actions.ActionError("missing_id", "the body must carry the id of a server")
    server = mcp_catalog.by_id(server_id)
    if server is None:
        raise actions.ActionError("unknown_catalog_id",
                                  f"there is no server {server_id} in the catalogue", 404)
    answer = mcp_install.install(server)
    _send_json(handler, 200, {"ok": True, **answer})


@router.post("/api/connectors/mcp-catalog/uninstall")
@_guarded
def connectors_mcp_catalog_uninstall(handler: Any) -> None:
    """Take a server of the catalogue out of the local MCP configuration.

    The other half of the one click: what was added with one click is
    taken away with one click too. The entry goes with it — its secrets
    leave the keychain and it stops being one of the connectors.

    The answers are clean: a body that is not JSON, or one without an id,
    is a 400; an id that is not in the catalogue is a 404; removing a
    server that is not there is a 200 that says it was not there; and
    nothing here is a 500 of the server.
    """
    data = _body(handler)
    server_id = _text_field(data, "id", code="bad_id", missing_code="missing_id", max_len=64)
    if not server_id:
        raise actions.ActionError("missing_id", "the body must carry the id of a server")
    if mcp_catalog.by_id(server_id) is None:
        raise actions.ActionError("unknown_catalog_id",
                                  f"there is no server {server_id} in the catalogue", 404)
    answer = mcp_install.uninstall_mcp_server(server_id)
    _send_json(handler, 200, {"ok": True, **answer})


@router.post("/api/connectors/<connector_id>/client")
@_guarded
def connector_client(handler: Any, connector_id: str) -> None:
    """BYOK: save (or clear with "") the user's own OAuth client id, and the
    client secret for providers that require one (keychain only)."""
    spec = _spec(connector_id)
    data = _body(handler)
    cid = data.get("client_id")
    if not isinstance(cid, str) or (cid and not _CLIENT_ID_RE.match(cid.strip())):
        raise actions.ActionError("bad_client_id", "client_id must be printable ASCII (<= 256)")
    cid = cid.strip()
    secret = data.get("client_secret")
    if secret is not None and not isinstance(secret, str):
        raise actions.ActionError("bad_client_secret", "client_secret must be printable ASCII")
    if cid and secret:
        if not _CLIENT_ID_RE.match(secret.strip()):
            raise actions.ActionError("bad_client_secret", "client_secret must be printable ASCII")
        tokens.save_client_secret(spec.id, secret.strip())
    if not cid:
        tokens.delete_client_secret(spec.id)
    store.upsert_account(spec.id, client_id=cid or None)
    store.audit(spec.id, "client_saved" if cid else "client_cleared",
                {"client_secret_set": bool(cid and secret)})
    _send_json(handler, 200, {"ok": True, "connector": connector_view(spec)})


@router.post("/api/connectors/<connector_id>/connect")
@_guarded
def connector_connect(handler: Any, connector_id: str) -> None:
    spec = _spec(connector_id)
    if spec.auth == "token":
        # Token connectors connect through the token kit, never through OAuth.
        raise actions.ActionError("token_connector",
                                  f"{connector_id} uses a token: POST /api/connectors/token/{connector_id}/token")
    data = _body(handler)
    permission = data.get("permission", "read")
    if not isinstance(permission, str) or permission not in registry.PERMISSIONS:
        raise actions.ActionError("bad_permission", "permission must be read or write")
    _send_json(handler, 200, {"ok": True, **oauth.start(connector_id, permission)})


@router.post("/api/connectors/<connector_id>/connect-token")
@_guarded
def connector_connect_token(handler: Any, connector_id: str) -> None:
    """Connect with a personal token instead of an OAuth consent.

    The path to "connect once": a personal token does not expire on the
    provider's schedule, so the user does not have to come back and press
    "Connect" every 30 days (Slack, Microsoft with PKCE) or every 7 (Google in
    *Testing* mode).
    """
    spec = _spec(connector_id)
    data = _body(handler)
    raw_token = data.get("token")
    if raw_token is None:
        raw_token = ""
    if not isinstance(raw_token, str):
        raise actions.ActionError("bad_token", "token must be a string", 400)
    token = raw_token.strip()
    if not token:
        raise actions.ActionError("bad_token", "paste the token without spaces", 400)
    if len(token) > 4096 or any(c.isspace() for c in token):
        raise actions.ActionError("bad_token", "paste the token without spaces", 400)
    if not spec.token_auth:
        raise actions.ActionError("token_not_supported",
                                  f"{connector_id} cannot be connected with a token", 400)
    # Verify with the provider BEFORE storing: a token that does not work
    # must never be saved, or the user believes it is connected and only
    # finds out at the first sync.
    #
    # Two ways to verify, and one of them is NOT optional:
    #   - a connector in the token kit has its own ``whoami``;
    #   - an OAuth connector has a registered token verifier.
    # If neither exists the token is refused rather than stored unverified.
    whoami = None
    try:
        from .connectors_token import base as token_base
        nc = token_base.get(connector_id)
    except Exception:
        nc = None
    if nc is not None:
        def whoami(t: str) -> str:  # noqa: F811
            return token_base.clean_text(nc.whoami(token_base.client_for(nc, t)), 200)
    try:
        out = oauth.connect_with_token(connector_id, token, whoami=whoami)
    except oauth.OAuthError as e:
        raise actions.ActionError(e.code, str(e), e.status) from e
    _send_json(handler, 200, out)


@router.get("/api/connectors/flows/<state>")
@_guarded
def connector_flow(handler: Any, state: str) -> None:
    st = oauth.flow_status(state)
    if st is None:
        raise actions.ActionError("unknown_state", "unknown flow", 404)
    _send_json(handler, 200, {"ok": True, **st})


@router.post("/api/connectors/<connector_id>/disconnect")
@_guarded
def connector_disconnect(handler: Any, connector_id: str) -> None:
    spec = _spec(connector_id)
    _body(handler)
    oauth.disconnect(spec.id)
    _send_json(handler, 200, {"ok": True, "connector": connector_view(spec)})


@router.post("/api/connectors/<connector_id>/permission")
@_guarded
def connector_permission(handler: Any, connector_id: str) -> None:
    """Downgrade to read-only locally (pending writes expire). Upgrading to
    write needs a new consent: POST /connect with permission=write."""
    spec = _spec(connector_id)
    data = _body(handler)
    permission = data.get("permission")
    if permission is not None and not isinstance(permission, str):
        raise actions.ActionError("bad_permission", "permission must be read or write")
    if permission != "read":
        raise actions.ActionError("reconnect_required", "granting write needs a new consent (connect)", 409)
    store.upsert_account(spec.id, permission="read")
    expired = actions.expire_for_connector(spec.id)
    store.audit(spec.id, "permission_changed", {"permission": "read", "pending_expired": expired})
    _send_json(handler, 200, {"ok": True, "connector": connector_view(spec)})


@router.get("/api/connectors/actions")
@_guarded
def connector_actions_list(handler: Any) -> None:
    qs = parse_qs(urlparse(handler.path).query)
    status = (qs.get("status") or ["pending"])[0]
    if status not in ("pending", "done", "failed", "rejected", "expired", "all"):
        raise actions.ActionError("bad_status", status)
    try:
        rows = actions.list_actions(None if status == "all" else status)
    except Exception as e:
        # A list that cannot be read is an empty list: the panel of the
        # pending writes shows nothing, and it is not a 500 of the server.
        log.warning("the actions could not be listed: %s", e)
        rows = []
    _send_json(handler, 200, {"ok": True, "actions": rows})


@router.get("/api/connectors/trust")
@_guarded
def connector_trust(handler: Any) -> None:
    """GET /api/connectors/trust — the writes the owner confirmed in a row.

    One entry per seat, connector and action the owner decided on, with its
    streak and whether it is ``eligible`` (``TRUST_AFTER`` confirmations in a
    row): only an offer, nothing goes alone from here (plan step 6).
    """
    _send_json(handler, 200, {"ok": True, "trust_after": action_trust.TRUST_AFTER,
                              "paused": action_trust.paused(), "items": action_trust.standing()})


@router.post("/api/connectors/trust")
@_guarded
def connector_trust_set(handler: Any) -> None:
    """POST /api/connectors/trust — the owner lets a write go alone, or asks again.

    Body: {requested_by (id or null), connector_id, action, auto (bool)}.
    Turning it on needs the write to be eligible (409 ``not_eligible``);
    turning it off is always allowed. Only reachable from this Mac's own
    pages, like every connector route.
    """
    data = _body(handler)
    who = _int_field(data, "requested_by", code="bad_requested_by")
    cid = _text_field(data, "connector_id", code="bad_connector_id", max_len=128) or ""
    act = _text_field(data, "action", code="bad_action", max_len=128) or ""
    auto = data.get("auto")
    if not isinstance(auto, bool):
        raise actions.ActionError("bad_auto", "auto must be true or false")
    try:
        row = action_trust.set_auto(who, cid, act, auto)
    except ValueError as e:
        raise actions.ActionError("not_eligible", str(e), 409) from e
    if not row:
        raise actions.ActionError("unknown_trust", "the owner never decided on this write", 404)
    store.audit(cid, "trust_auto_on" if auto else "trust_auto_off", {"action": act, "requested_by": who})
    _send_json(handler, 200, {"ok": True, "trust": row})


@router.post("/api/connectors/trust/pause")
@_guarded
def connector_trust_pause(handler: Any) -> None:
    """POST /api/connectors/trust/pause — "nothing goes alone", on or off.

    Body: {paused (bool)}. While it is on, every write asks for confirmation
    again; the streaks and the switches of each write are kept.
    """
    data = _body(handler)
    on = data.get("paused")
    if not isinstance(on, bool):
        raise actions.ActionError("bad_paused", "paused must be true or false")
    value = action_trust.set_paused(on)
    store.audit("trust", "trust_paused" if value else "trust_resumed", {})
    _send_json(handler, 200, {"ok": True, "paused": value})


@router.post("/api/connectors/actions/<action_id>/confirm")
@_guarded
def connector_action_confirm(handler: Any, action_id: str) -> None:
    data = _body(handler)
    # The id of the action first: an id that cannot exist is a 404, and the
    # hash is only looked at when there is an action to confirm.
    action = _action_id(action_id)
    payload_hash = data.get("payload_hash")
    if payload_hash is None:
        payload_hash = ""
    if not isinstance(payload_hash, str):
        raise actions.ActionError("bad_payload_hash",
                                  "payload_hash must be the hash the card of the action shows")
    _send_json(handler, 200, actions.confirm(action, payload_hash))


@router.post("/api/connectors/actions/<action_id>/reject")
@_guarded
def connector_action_reject(handler: Any, action_id: str) -> None:
    _body(handler)
    _send_json(handler, 200, actions.reject(_action_id(action_id)))


@router.get("/api/connectors/expiring")
@_guarded
def connectors_expiring(handler: Any) -> None:
    """The connected credentials that are about to stop working.

    The user cannot act on a failure they did not see coming. This is
    cheap: it reads the stored records, it does not call any provider.
    """
    _send_json(handler, 200, {"ok": True, "expiring": oauth.expiring_credentials()})


@router.get("/api/connectors/health")
@_guarded
def connectors_health(handler: Any) -> None:
    """The health of the connectors: the last sync of each one and the
    tokens that no longer work (task #276).

    The page asks for this to draw the banner of the expired tokens and
    the state of the last sync on the card of every connector that has
    one. It reads the local history of the syncs: it does not call any
    provider, so it is cheap and it never fails because a provider is
    down.

    ``?limit=`` says how many connectors are wanted (50 by default, 200 at
    most). A limit that is not a number, or that is zero or negative, is
    a 400 of its own: the caller wrote it wrong, and the server says so
    in a clean JSON answer. Never a 500.
    """
    qs = parse_qs(urlparse(handler.path).query)
    raw = str((qs.get("limit") or [""])[0] or "").strip()
    limit = connector_health.DEFAULT_LIMIT
    if raw:
        try:
            limit = int(raw)
        except ValueError:
            raise actions.ActionError("bad_limit", "limit must be a number") from None
        if limit < 1:
            raise actions.ActionError("bad_limit", "limit must be at least 1")
        limit = min(limit, connector_health.MAX_LIMIT)
    try:
        answer = connector_health.health(limit)
    except Exception as e:
        # A history that cannot be read is an empty history: the page shows
        # no banner and it is not a 500 of the server.
        log.warning("the health of the connectors could not be read: %s: %s",
                    type(e).__name__, e)
        answer = {"summary": {"total_tracked": 0, "healthy": 0,
                              "auth_errors": 0, "errors": 0},
                  "connectors": [], "alerts": []}
    _send_json(handler, 200, {"ok": True, **answer})


@router.get("/api/connectors/schedule")
@_guarded
def connectors_schedule(handler: Any) -> None:
    """The schedule of the automatic sync of the connectors (task #291).

    The page asks for this to draw the select of the auto-sync: how often
    the connected connectors sync themselves (``off``, ``every_15m``,
    ``hourly``, ``daily``), when the last automatic sync happened and how
    many there have been.

    It reads the local schedule: it does not call any provider, so it is
    cheap and it never fails because a provider is down. A schedule that
    cannot be read is a schedule that is off, and it is not a 500 of the
    server.
    """
    try:
        config = connector_schedule.get_auto_sync_config()
    except Exception as e:
        log.warning("the auto-sync schedule could not be read: %s: %s",
                    type(e).__name__, e)
        config = {"cadence": connector_schedule.DEFAULT_CADENCE,
                  "last_auto_sync_at": 0, "last_auto_sync_count": 0}
    _send_json(handler, 200, {"ok": True, **config,
                              "cadences": list(connector_schedule.CADENCES)})


@router.patch("/api/connectors/schedule")
@_guarded
def connectors_schedule_update(handler: Any) -> None:
    """Set the cadence of the automatic sync (task #291).

    The body carries the cadence and nothing else: a body that is not an
    object, a cadence that is not one of the four and a field nobody
    asked for are the 400 of their own, in clean JSON. Never a 500.
    """
    data = _body(handler)
    unknown = sorted(set(data) - {"cadence"})
    if unknown:
        raise actions.ActionError("unknown_field",
                                  "unknown field(s): " + ", ".join(unknown))
    cadence = _text_field(data, "cadence", code="bad_cadence",
                          missing_code="missing_cadence",
                          max_len=connector_schedule.MAX_CADENCE)
    if not cadence:
        raise actions.ActionError("missing_cadence",
                                  "the body must carry the cadence")
    try:
        config = connector_schedule.update_auto_sync_config(cadence)
    except connector_schedule.CadenceError:
        raise actions.ActionError(
            "bad_cadence",
            "cadence must be one of: " + ", ".join(connector_schedule.CADENCES),
        ) from None
    _send_json(handler, 200, {"ok": True, **config,
                              "cadences": list(connector_schedule.CADENCES)})


@router.get("/api/connectors/audit")
@_guarded
def connector_audit(handler: Any) -> None:
    qs = parse_qs(urlparse(handler.path).query)
    try:
        limit = int((qs.get("limit") or ["100"])[0])
    except ValueError:
        limit = 100
    try:
        events = store.list_audit(limit)
    except Exception as e:
        # The audit that cannot be read is an empty audit: the page shows
        # nothing, and it is not a 500 of the server.
        log.warning("the audit could not be read: %s", e)
        events = []
    _send_json(handler, 200, {"ok": True, "events": events})


# ── the methods the group does not serve ──────────────────────────────────

@router.put("/api/connectors")
@router.put("/api/connectors/<rest...>")
@router.patch("/api/connectors")
@router.patch("/api/connectors/<rest...>")
@router.delete("/api/connectors")
@router.delete("/api/connectors/<rest...>")
@_guarded
def connector_no_such_method(handler: Any, rest: str = "") -> None:
    """The group is configured, not replaced: a PUT, a PATCH or a DELETE on
    its paths is a path that does not exist.

    The answer is a clean 404 in JSON, like every other answer of the group,
    instead of the plain text of the generic 404 of the server.
    """
    _err(handler, 404, "not_found", "there is no such path")


# Native connectors (Google, Slack, Notion, Microsoft…): each one registers itself
# from its own module in ops_dashboard/connectors_native/. Appended at EOF on
# purpose so it never collides with other edits to this file.
from . import connectors_native  # noqa: E402,F401

"""The settings of the app: the connections it holds, and their credentials.

The group left server.py's if/elif chain in task #43:

* ``GET    /api/connections``            the connections — never a credential
* ``GET    /api/connections/catalog``    the providers the app can talk to
* ``POST   /api/connections``            add one (its config and its credentials)
* ``PUT    /api/connections``            refused: the collection is not written
* ``GET    /api/connections/<id>``       one connection — never a credential
* ``PUT    /api/connections/<id>``       change it
* ``DELETE /api/connections/<id>``       remove it
* ``POST   /api/connections/<id>/test``  check the credentials against the provider
* ``GET    /api/connections/<id>/tools`` the tools this connection exposes

A connection is the app's own configuration of an outside service: the
provider, the name, a ``config`` and the ``credentials``. The credentials are
encrypted at rest (see ``db_connections``) and the answers never show a
value: the list says which keys a connection holds, never what they are.
The same holds for one connection read on its own: the answer says which
keys it holds, never what they are.

Every answer of the group is a status and never a traceback: a body that is
not an object, a provider that is not a name and an id that is not a number
are refused with a 400, not with a 500.

The specific routes are registered before the generic ones: the router takes
the first match, so ``/api/connections/catalog`` is not read as a connection
called "catalog".
"""
from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import db
from .routing import router


def _send(handler: Any, status: int, body: bytes) -> None:
    """Answer with the bytes of the body, as JSON."""
    handler._send(status, body, "application/json")


def _pretty(obj: Any) -> bytes:
    """The body of the answers the legacy chain wrote with server.py's _json."""
    return json.dumps(obj, ensure_ascii=False, default=str, indent=2).encode()


def _read_json(handler: Any) -> Any:
    """The body of the request: what JSON says, or {} when it says nothing.

    A body that is not JSON at all, a header that is not a length and a
    body that is not text are all read as "no body": the caller decides
    what an empty body means, and the server does not crash on it.
    """
    try:
        length = int(handler.headers.get("Content-Length", "0") or 0)
    except Exception:
        length = 0
    try:
        body = handler.rfile.read(length).decode("utf-8") if length > 0 else "{}"
    except Exception:
        return {}
    try:
        return json.loads(body)
    except Exception:
        return {}


def _conn_id(raw: str) -> int | None:
    """The id in front of the tail, or None when it is not a number.

    A number too big for the database is not a number either: the ids of
    the table are 64-bit integers, and a bigger one is a bad id (and not
    a crash of the server).
    """
    try:
        cid = int(raw)
    except (ValueError, IndexError):
        return None
    if not -(2 ** 63) <= cid <= 2 ** 63 - 1:
        return None
    return cid


def _credential_keys(stored: str) -> list[str]:
    """The names of the credentials of a connection — never the values.

    The same answer as the group gave from server.py: an encrypted
    connection lists no key (the blob is not opened here), a legacy
    plain-text row lists the keys it holds. The old chain asked the db
    module for a helper it does not have, and the error was swallowed, so
    the keys of an encrypted connection were never listed; that is what
    the app answers today, and what it answers after the move.
    """
    if stored.startswith("enc:"):
        return []
    if stored.startswith("plain:"):
        stored = stored[5:]
    try:
        return list(json.loads(stored).keys())
    except Exception:
        return []


# ── the catalog of the providers ─────────────────────────────────────────

@router.get("/api/connections/catalog")
def connections_catalog(handler: Any) -> None:
    """The providers the app can talk to, and the fields each one asks for."""
    from . import connectors

    _send(handler, 200, _pretty(connectors.list_provider_catalog()))


# ── the connections ───────────────────────────────────────────────────────

@router.put("/api/connections")
def connections_collection_refuses_a_put(handler: Any) -> None:
    """A PUT on the collection is refused: it is read and added to.

    The legacy chain answered 405 here, in JSON: the answer of the group is
    always JSON, and a client of the API can read it.
    """
    _send(handler, 405, b'{"error":"method not allowed"}')


@router.get("/api/connections")
def connections_list(handler: Any) -> None:
    """The connections of the app, and where their credentials live.

    A value never comes back: only the names of the keys a connection holds.
    """
    qs = parse_qs(urlparse(handler.path).query)
    provider = (qs.get("provider") or [None])[0]
    rows = db.list_connections(provider=provider)
    safe = []
    for r in rows:
        stored = r.get("credentials") or ""
        safe.append({
            "id": r["id"], "provider": r["provider"], "name": r["name"],
            "status": r["status"], "enabled": bool(r["enabled"]),
            "last_used_at": r["last_used_at"], "last_check_at": r["last_check_at"],
            "last_error": r["last_error"],
            "credential_keys": _credential_keys(stored),
            "encrypted": stored.startswith("enc:"),
            "created_at": r["created_at"], "updated_at": r["updated_at"],
        })
    _send(handler, 200, json.dumps({"rows": safe}).encode())


@router.post("/api/connections")
def connections_create(handler: Any) -> None:
    """Add a connection: its provider, its name and its credentials."""
    data = _read_json(handler)
    if not isinstance(data, dict):
        _send(handler, 400, b'{"error":"body must be an object"}')
        return
    provider = data.get("provider")
    name = data.get("name")
    if provider is None:
        provider = ""
    if name is None:
        name = ""
    if not isinstance(provider, str) or not isinstance(name, str):
        _send(handler, 400, b'{"error":"provider and name must be strings"}')
        return
    provider = provider.strip()
    name = name.strip()
    credentials = data.get("credentials") or {}
    if not provider or not name:
        _send(handler, 400, b'{"error":"provider and name required"}')
        return
    if not isinstance(credentials, dict):
        _send(handler, 400, b'{"error":"credentials must be object"}')
        return
    try:
        cid = db.add_connection(provider, name, credentials, config=data.get("config"))
    except Exception as e:
        _send(handler, 400, json.dumps({"error": str(e)}).encode())
        return
    _send(handler, 200, json.dumps({"ok": True, "id": cid}).encode())


@router.get("/api/connections/<conn_id>")
def connections_one(handler: Any, conn_id: str) -> None:
    """One connection — with the names of its credentials, never their values.

    A secret never comes back in the clear: the answer says which keys the
    connection holds (the catalog says which keys the provider asks for),
    and the values stay in the vault of the machine.
    """
    cid = _conn_id(conn_id)
    if cid is None:
        _send(handler, 400, b'{"error":"bad id"}')
        return
    c = db.get_connection_by_id(cid)
    if not c:
        _send(handler, 404, b'{"error":"not found"}')
        return
    creds = c.get("credentials")
    row = {k: v for k, v in c.items() if k != "credentials"}
    row["credential_keys"] = sorted(creds) if isinstance(creds, dict) else []
    _send(handler, 200, _pretty(row))


@router.put("/api/connections/<conn_id>")
def connections_update(handler: Any, conn_id: str) -> None:
    """Change a connection: its name, its config or its credentials."""
    cid = _conn_id(conn_id)
    if cid is None:
        _send(handler, 400, b'{"error":"bad id"}')
        return
    _update(handler, cid)


@router.delete("/api/connections/<conn_id>")
def connections_delete(handler: Any, conn_id: str) -> None:
    """Take a connection (and its credentials) out."""
    cid = _conn_id(conn_id)
    if cid is None:
        _send(handler, 400, b'{"error":"bad id"}')
        return
    _delete(handler, cid)


# ── the check of a connection ─────────────────────────────────────────────

@router.get("/api/connections/<conn_id>/test")
def connections_test_refuses_a_get(handler: Any, conn_id: str) -> None:
    """The check of a connection is a POST: a GET is refused, as it always was."""
    _send(handler, 405, b'{"error":"method not allowed"}')


@router.post("/api/connections/<conn_id>/test")
def connections_test(handler: Any, conn_id: str) -> None:
    """Check the credentials of a connection against its provider.

    The answer says whether the provider was reached; the credentials
    themselves never come back.
    """
    cid = _conn_id(conn_id)
    if cid is None:
        _send(handler, 400, b'{"error":"bad id"}')
        return
    c = db.get_connection_by_id(cid)
    if not c:
        _send(handler, 404, b'{"error":"not found"}')
        return
    from . import connectors

    ok, error, info = connectors.test_connection(c["provider"], c["credentials"])
    db.record_connection_check(cid, ok=ok, error=error)
    if ok:
        _send(handler, 200, json.dumps({"ok": True, "info": info}).encode())
    else:
        _send(handler, 200, json.dumps({"ok": False, "error": error}).encode())


@router.get("/api/connections/<conn_id>/tools")
def connections_tools(handler: Any, conn_id: str) -> None:
    """The tools this connection exposes."""
    cid = _conn_id(conn_id)
    if cid is None:
        _send(handler, 400, b'{"error":"bad id"}')
        return
    c = db.get_connection_by_id(cid)
    if not c:
        _send(handler, 404, b'{"error":"not found"}')
        return
    from . import connectors

    tools = connectors.tools_for_provider(c["provider"])
    _send(handler, 200, json.dumps({"tools": tools}).encode())


# ── the tails the legacy chain answered ───────────────────────────────────
# The chain took the id in front of the tail and looked at what followed:
# "test" and "tools" were the two subpaths it knew. Everything else was
# refused. The same, so nothing that used to answer stops answering.

@router.get("/api/connections/<rest...>")
def connections_unknown_get(handler: Any, rest: str) -> None:
    """A tail that is not one of the routes above."""
    parts = rest.split("/")
    if _conn_id(parts[0]) is None:
        _send(handler, 400, b'{"error":"bad id"}')
        return
    _send(handler, 404, b'{"error":"unknown subpath"}')


@router.post("/api/connections/<rest...>")
def connections_unknown_post(handler: Any, rest: str) -> None:
    """A tail that is not one of the routes above."""
    parts = rest.split("/")
    if _conn_id(parts[0]) is None:
        _send(handler, 400, b'{"error":"bad id"}')
        return
    _send(handler, 404, b'{"error":"unknown subpath"}')


@router.put("/api/connections/<rest...>")
def connections_update_tail(handler: Any, rest: str) -> None:
    """A PUT with a tail changes the connection in front of it.

    The chain took the id in front and ignored the rest of the tail, so
    /api/connections/7/test changed connection 7. The same here.
    """
    cid = _conn_id(rest.split("/")[0])
    if cid is None:
        _send(handler, 400, b'{"error":"bad id"}')
        return
    _update(handler, cid)


@router.delete("/api/connections/<rest...>")
def connections_delete_tail(handler: Any, rest: str) -> None:
    """A DELETE with a tail removes the connection in front of it."""
    cid = _conn_id(rest.split("/")[0])
    if cid is None:
        _send(handler, 400, b'{"error":"bad id"}')
        return
    _delete(handler, cid)


# ── the two writes, shared by the route and by the tail ───────────────────

def _update(handler: Any, cid: int) -> None:
    """Write the body over the connection: only the known columns are kept."""
    payload = _read_json(handler)
    if not isinstance(payload, dict):
        _send(handler, 400, b'{"error":"body must be an object"}')
        return
    if "credentials" in payload:
        # The credentials are encrypted on the way in: a value that is not
        # an object would be written in the clear next to the database.
        creds = payload["credentials"] or {}
        if not isinstance(creds, dict):
            _send(handler, 400, b'{"error":"credentials must be object"}')
            return
        payload["credentials"] = creds
    # The id is the one of the path, never one of the body.
    payload.pop("conn_id", None)
    try:
        ok = db.update_connection(cid, **payload)
    except Exception as e:
        _send(handler, 400, json.dumps({"error": str(e)}).encode())
        return
    if not ok:
        _send(handler, 400, b'{"error":"bad update"}')
        return
    _send(handler, 200, b'{"ok":true}')


def _delete(handler: Any, cid: int) -> None:
    """Take the connection out of the app."""
    ok = db.delete_connection(cid)
    if not ok:
        _send(handler, 404, b'{"error":"not found"}')
        return
    _send(handler, 200, b'{"ok":true}')

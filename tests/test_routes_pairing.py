"""The pairing group, out of the monolith (task #19).

``/pair`` and ``/api/pair/*`` moved from server.py's if/elif onto the shared
route registry (``ops_dashboard/routes_pairing.py``). This file pins what the
move must not change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies;
* the same security: the endpoints that mint a token, revoke one or flip the
  switch of the network are **local only** — a device on the LAN (or a
  tunnel) gets nothing from them, not even with a valid paired-device token.

The people in the fixtures are fictional on purpose (``alex``): no name of the
team is used here.
"""
from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

PAIRING_ROUTES = (
    ("GET", "/pair"),
    ("GET", "/api/pair/devices"),
    ("GET", "/api/pair/network"),
    ("GET", "/api/pair/test"),
    ("GET", "/api/pair/qr.svg"),
    ("POST", "/api/pair/start"),
    ("POST", "/api/pair/revoke"),
    ("POST", "/api/pair/network"),
)


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from ops_dashboard import db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "pair.db")
    _db.init_db()
    return _db


@pytest.fixture()
def server(db, tmp_path, monkeypatch):
    """The real handler on a real port; ``peer`` fakes where the request came
    from (a phone on the LAN)."""
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPS_ALLOW_MOBILE", "setting")
    servers: list[ThreadingHTTPServer] = []

    def start(peer: str | None = None) -> str:
        class Handler(DashboardHandler):
            def setup(self):
                super().setup()
                if peer:
                    self.client_address = (peer, 51000)

            def log_message(self, *args):
                pass

        port = _free_port()
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        servers.append(httpd)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{port}"

    yield start
    for httpd in servers:
        httpd.shutdown()


def _call(base: str, method: str, path: str, body: dict | None = None,
          token: str | None = None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"{base}{path}", method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_pairing_routes_are_registered():
    """The group left server.py: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in PAIRING_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_pairing_group_back():
    """The point of the move: server.py does not answer /pair any more.

    The paths stay in ``_PUBLIC_POSTS`` on purpose: that set is the auth
    gate, and the two POSTs that mint or revoke a token skip the session +
    CSRF gate there and are gated by ``_is_local()`` inside their handler.
    """
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    assert "def _pair_start" not in src
    assert "def _pair_revoke" not in src
    assert "def _pair_network" not in src
    assert "def _network_state" not in src
    assert "def _lan_ips" not in src
    assert "def _tailscale_ips" not in src
    assert 'path == "/api/pair/start"' not in src
    assert 'path == "/api/pair/revoke"' not in src
    assert 'path == "/api/pair/network"' not in src
    assert 'path == "/api/pair/devices"' not in src
    assert 'path == "/api/pair/test"' not in src
    assert 'path == "/api/pair/qr.svg"' not in src
    assert 'path == "/pair"' not in src


# ── the same answers as before ────────────────────────────────────────────

def test_the_pair_page_is_served(server):
    st, body = _call(server(), "GET", "/pair")
    assert st == 200
    assert b"<html" in body.lower()


def test_the_devices_of_the_machine_are_listed(server, db):
    db.create_device_token(name="iPhone")
    st, body = _call(server(), "GET", "/api/pair/devices")
    assert st == 200
    devices = json.loads(body)
    assert [d["name"] for d in devices] == ["iPhone"]


def test_a_token_is_minted_and_shown_once(server, db):
    st, body = _call(server(), "POST", "/api/pair/start", {"name": "iPhone"})
    assert st == 200
    data = json.loads(body)
    assert data["ok"] is True
    assert data["name"] == "iPhone"
    assert data["token"]
    assert json.loads(data["qr_payload"])["token"] == data["token"]
    # Only the hash is stored, never the raw token.
    assert all(d["name"] == "iPhone" for d in db.list_device_tokens())
    assert all("token" not in d for d in db.list_device_tokens())


def test_a_device_can_be_revoked(server, db):
    db.create_device_token(name="iPhone")
    tid = db.list_device_tokens()[0]["id"]
    st, body = _call(server(), "POST", "/api/pair/revoke", {"id": tid})
    assert st == 200 and json.loads(body) == {"ok": True}
    assert db.list_device_tokens()[0]["revoked"] == 1
    # An id that is not there is a 404, as before.
    st, body = _call(server(), "POST", "/api/pair/revoke", {"id": 4242})
    assert st == 404 and json.loads(body) == {"ok": False}


def test_revoking_without_an_id_is_a_400(server):
    st, body = _call(server(), "POST", "/api/pair/revoke", {})
    assert st == 400
    assert json.loads(body)["error"] == "missing id"


def test_the_phone_can_check_its_pairing(server, db):
    """GET /api/pair/test answers the phone that carries the token."""
    token = db.create_device_token(name="iPhone")
    st, body = _call(server(), "GET", "/api/pair/test", token=token)
    assert st == 200
    assert json.loads(body) == {"ok": True, "name": "iPhone"}
    # Without a token there is nobody to answer to.
    st, body = _call(server(), "GET", "/api/pair/test")
    assert st == 401
    assert json.loads(body)["error"] == "unauthorized"


def test_the_qr_is_a_svg(server):
    st, body = _call(server(), "GET", "/api/pair/qr.svg?data=hello")
    assert st == 200
    assert body.lstrip().startswith(b"<?xml")
    # Without a payload there is nothing to draw.
    st, _ = _call(server(), "GET", "/api/pair/qr.svg")
    assert st == 400


# ── the same security: local only ─────────────────────────────────────────

@pytest.mark.parametrize("method,path,body", [
    ("GET", "/api/pair/devices", None),
    ("GET", "/api/pair/network", None),
    ("GET", "/api/pair/qr.svg?data=hello", None),
    ("POST", "/api/pair/start", {"name": "iPhone"}),
    ("POST", "/api/pair/revoke", {"id": 1}),
    ("POST", "/api/pair/network", {"lan": True}),
])
def test_the_pairing_endpoints_are_local_only(server, db, method, path, body):
    """A device on the LAN must not reach them, not even with a token."""
    token = db.create_device_token(name="iPhone")
    base = server(peer="192.168.50.7")
    st, _ = _call(base, method, path, body)
    assert st in (401, 403), (method, path, st)
    st, _ = _call(base, method, path, body, token=token)
    assert st == 403, (method, path, st)
    # Nothing was minted or revoked.
    assert all(d["revoked"] == 0 for d in db.list_device_tokens())

"""Pairing a phone with this machine (the /pair page and /api/pair/*).

Migrated off server.py's if/elif onto the shared route registry: importing
this module registers the routes (routes_meta imports it), so server.py does
not grow. The behaviour is exactly the one the monolith had:

    GET  /pair                 the page (the QR, the switch for the network)
    GET  /api/pair/devices     the paired devices            LOCAL ONLY
    GET  /api/pair/network     can a phone reach this server  LOCAL ONLY
    GET  /api/pair/test        the phone calls this with its Bearer token
    GET  /api/pair/qr.svg      a QR for an arbitrary payload   LOCAL ONLY
    POST /api/pair/start       mint a paired-device token      LOCAL ONLY
    POST /api/pair/revoke      revoke a paired device          LOCAL ONLY
    POST /api/pair/network     let devices on the network reach this server
                                from the next start, or stop    LOCAL ONLY

"Local only" means the request comes from this machine: loopback, and never
with X-Forwarded-For/X-Relay. Minting a token and flipping the switch are
the owner's decisions; a phone on the LAN (or a tunnel) must not be able to
do either, not even with a valid paired-device token.

The two POSTs that mint or revoke a token are in server.py's ``_PUBLIC_POSTS``:
they skip the session + CSRF gate and are gated here instead, by the same
``_is_local()`` the monolith used. The bodies and the status codes are the
ones the monolith answered with, byte for byte.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import db
from .routes_learning import PAGE_CSP
from .routing import router

STATIC_DIR = Path(__file__).resolve().parent / "web"


def _json(obj) -> str:
    """The same body the monolith sent (``server._json``)."""
    return json.dumps(obj, ensure_ascii=False, default=str, indent=2)


def _qs(handler) -> dict:
    from urllib.parse import parse_qs, urlparse
    return parse_qs(urlparse(handler.path).query)


def _port(handler) -> int:
    """The port the server listens on (7777 when it is not known)."""
    server = getattr(handler, "server", None)
    if server is None:
        return 7777
    try:
        return int(server.server_address[1])
    except (AttributeError, IndexError, TypeError, ValueError):
        return 7777


def lan_ips() -> list[str]:
    """Best-effort LAN IPv4 addresses of this machine (excludes loopback)."""
    import socket
    ips: set[str] = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            # getaddrinfo types the sockaddr as a tuple of str|int; for
            # AF_INET its first item is the address itself.
            ips.add(str(info[4][0]))
    except Exception:
        pass
    return sorted(ip for ip in ips if ip and not ip.startswith("127."))


def tailscale_ips() -> list[str]:
    """Tailscale IPv4(s) of this machine, for remote access from outside the
    LAN. Empty if Tailscale isn't installed/running. Tailscale uses the
    100.64.0.0/10 CGNAT range."""
    import re
    import shutil
    import subprocess
    for exe in (shutil.which("tailscale"),
                "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
                "/opt/homebrew/bin/tailscale", "/usr/local/bin/tailscale"):
        if not exe:
            continue
        try:
            out = subprocess.run([exe, "ip", "-4"], capture_output=True,
                                 text=True, timeout=4)
            ips = [l.strip() for l in out.stdout.splitlines() if l.strip()]
            if ips:
                return ips
        except Exception:
            continue
    # Fallback: scan interfaces for the CGNAT range Tailscale assigns.
    try:
        ifconfig = subprocess.run(["ifconfig"], capture_output=True, text=True, timeout=4).stdout
        return re.findall(r"inet (100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d+\.\d+)", ifconfig)
    except Exception:
        return []


def network_state(handler) -> dict:
    """Whether a phone can reach this server, now and after a restart."""
    from . import network_access
    server = getattr(handler, "server", None)
    try:
        bound = server.server_address[0] if server else "127.0.0.1"
    except (AttributeError, IndexError, TypeError):
        bound = "127.0.0.1"
    return {
        "lan_now": bound not in ("127.0.0.1", "::1", "localhost"),
        "lan_next": network_access.wanted(),
        "managed_by_env": network_access.managed_by_env(),
    }


# ---------- the page ----------

@router.get("/pair")
def pair_page(handler) -> None:
    """The page that pairs a phone: the QR and the switch for the network.

    The page ships no inline code of its own (the styles are pair.css and
    the script is pair.js), so it is served with the strict policy of the
    app: style-src 'self' and script-src 'self', with nothing to allow.
    """
    page = STATIC_DIR / "pair.html"
    if page.exists():
        handler._send(200, page.read_bytes(), "text/html; charset=utf-8",
                      headers={"Content-Security-Policy": PAGE_CSP})
    else:
        handler._send(404, b"not found", "text/plain")


@router.get("/pair.css")
def pair_css(handler) -> None:
    """The styles of the pairing page (they are a file of their own now)."""
    css = STATIC_DIR / "pair.css"
    if css.exists():
        handler._send(200, css.read_bytes(), "text/css; charset=utf-8")
    else:
        handler._send(404, b"not found", "text/plain")


# ---------- the API ----------

@router.get("/api/pair/devices")
def pair_devices(handler) -> None:
    """The paired devices. Local only."""
    if not handler._is_local():
        handler._send(403, b'{"error":"local only"}', "application/json")
        return
    handler._send(200, _json(db.list_device_tokens()).encode(), "application/json")


@router.get("/api/pair/network")
def pair_network_get(handler) -> None:
    """Whether a phone can reach this server, now and after a restart.

    Local only, like the rest of /api/pair: a device on the network must not
    be able to read the switch, not even with a valid paired-device token.
    """
    if not handler._is_local():
        handler._send(403, b'{"error":"local only"}', "application/json")
        return
    handler._send(200, _json(network_state(handler)).encode(), "application/json")


@router.get("/api/pair/test")
def pair_test(handler) -> None:
    """The phone calls this with its Bearer token to confirm pairing works."""
    u = handler._current_user()
    if not u:
        handler._send(401, b'{"error":"unauthorized"}', "application/json")
        return
    handler._send(200, _json({"ok": True, "name": u.get("name")}).encode(), "application/json")


@router.get("/api/pair/qr.svg")
def pair_qr(handler) -> None:
    """Render a QR for an arbitrary payload. Local only."""
    if not handler._is_local():
        handler._send(403, b"local only", "text/plain")
        return
    payload = (_qs(handler).get("data") or [""])[0]
    if not payload:
        handler._send(400, b"missing data", "text/plain")
        return
    try:
        import segno
    except Exception as e:
        # The library of the QR codes is not there: that is a broken install,
        # not a bad payload, and it stays a 500 (a clean one, no traceback).
        handler._send(500, f"qr error: {e}".encode(), "text/plain")
        return
    try:
        import io

        buf = io.BytesIO()
        segno.make(payload, error="m").save(buf, kind="svg", scale=6, border=2)
        handler._send(200, buf.getvalue(), "image/svg+xml",
                      headers={"Cache-Control": "no-store"})
    except segno.DataOverflowError:
        # A payload too big for any QR code is the fault of the payload: a
        # 400, never a 500 (the phone would show the traceback otherwise).
        handler._send(400, b"payload too large for a QR code", "text/plain")
    except Exception as e:
        handler._send(500, f"qr error: {e}".encode(), "text/plain")


@router.post("/api/pair/start")
def pair_start(handler) -> None:
    """Mint a paired-device token. Local only.

    Body (optional): {"name": "iPhone"}. Returns the raw token ONCE plus a
    QR payload + candidate LAN URLs the phone can connect to."""
    if not handler._is_local():
        handler._send(403, b'{"error":"pairing must be started on the host machine"}',
                      "application/json")
        return
    # The guard of the request layer (the server) refused a body that is not
    # an object (a list, a number, a string) before this route ran: what
    # arrives here is an object, or nothing at all.
    try:
        data = handler._read_json()
    except Exception:
        data = {}
    raw_name = data.get("name")
    if raw_name is not None and not isinstance(raw_name, str):
        handler._send(400, b'{"error":"name must be a string"}', "application/json")
        return
    # A name that is empty (or only spaces) is no name at all: the device
    # keeps the default one.
    name = (raw_name or "").strip()[:60] or "device"
    # Attach to the single owner user if exactly one exists (single-tenant local).
    user_id = None
    try:
        u = handler._current_user()
        if u and u.get("id"):
            user_id = u["id"]
    except Exception:
        pass
    raw = db.create_device_token(name=name, user_id=user_id)
    port = _port(handler)
    # LAN first (fast at home), then Tailscale (works remotely). The phone
    # tries each and uses the first reachable.
    lan = [f"http://{ip}:{port}" for ip in lan_ips()]
    ts = [f"http://{ip}:{port}" for ip in tailscale_ips()]
    hosts = lan + [h for h in ts if h not in lan]
    # The mobile companion (task #292): the cockpit of the phone, with the
    # token of this device in the *fragment* of the address. A fragment is
    # never sent to the server, so the token does not end up in the log of
    # the server and the page asks for it with a header instead.
    base = hosts[0] if hosts else f"http://127.0.0.1:{port}"
    mobile = f"{base}/mobile#token={raw}"
    payload = json.dumps({"v": 1, "name": name, "token": raw, "hosts": hosts,
                           "mobile": mobile},
                         separators=(",", ":"))
    handler._send(200, _json({
        "ok": True,
        "name": name,
        "token": raw,           # shown ONCE; only the hash is stored
        "hosts": hosts,
        "mobile": mobile,       # the cockpit of the phone (task #292)
        "qr_payload": payload,
    }).encode(), "application/json")


@router.post("/api/pair/revoke")
def pair_revoke(handler) -> None:
    """Revoke a paired device. Local only. Body: {"id": N}."""
    if not handler._is_local():
        handler._send(403, b'{"error":"local only"}', "application/json")
        return
    try:
        data = handler._read_json()
    except Exception:
        data = {}
    if "id" not in data:
        handler._send(400, b'{"error":"missing id"}', "application/json")
        return
    tid = data["id"]
    # An id is a number: a flag, a list or a name is not one, and neither is
    # a number that is not there.
    if isinstance(tid, bool) or not isinstance(tid, (int, str)):
        handler._send(400, b'{"error":"bad id"}', "application/json")
        return
    try:
        tid = int(tid)
    except (TypeError, ValueError):
        handler._send(400, b'{"error":"bad id"}', "application/json")
        return
    if tid <= 0:
        handler._send(400, b'{"error":"bad id"}', "application/json")
        return
    ok = db.revoke_device_token(tid)
    handler._send(200 if ok else 404, _json({"ok": ok}).encode(), "application/json")


@router.post("/api/pair/network")
def pair_network_set(handler) -> None:
    """Let devices on the network reach this server from the next start, or
    stop. Local only. Body: {"lan": true|false}."""
    if not handler._is_local():
        handler._send(403, b'{"error":"local only"}', "application/json")
        return
    from . import network_access
    try:
        data = handler._read_json()
    except Exception:
        data = {}
    lan = data.get("lan")
    if not isinstance(lan, bool):
        handler._send(400, b'{"error":"lan must be true or false"}', "application/json")
        return
    if network_access.managed_by_env():
        handler._send(409, b'{"error":"network access is set by OPS_ALLOW_MOBILE for this server"}',
                      "application/json")
        return
    network_access.set_wanted(lan)
    handler._send(200, _json(network_state(handler)).encode(), "application/json")

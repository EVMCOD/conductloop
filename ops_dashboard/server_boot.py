"""The startup of the server: the address it binds, the socket it opens and
the options of the command line.

Why: the server (``ops_dashboard/server.py``) starts by answering three
questions — where it listens, how it opens its socket, and what the command
line may change about it. Those are rules, not plumbing: they say what the
app exposes to the network and what happens when the port is taken. They
lived at the bottom of a file of three thousand lines, under the request
router, where nobody reads them twice.

The module imports nothing from ``ops_dashboard.server``: the handler class
is given to :func:`bind_server` by the caller, so the server can import this
module without a cycle.

What it holds:

* :data:`DEFAULT_HOST`, :data:`DEFAULT_PORT` and
  :data:`DEFAULT_SCHEDULER_INTERVAL` — the defaults of the command line.
* :func:`host_option`, :func:`port_option`, :func:`scheduler_option` and
  :func:`scheduler_interval_option` — the options of the command line, so
  the two commands of the server declare the very same flags.
* :func:`resolve_bind` — the address to bind: this machine only, unless the
  network was asked for.
* :func:`exclusive_bind` and :class:`LocalHTTPServer` — the socket of the
  server, with the "port already in use" semantics of every platform.
* :func:`bind_server` — the bind itself, and the refusal when the port is
  taken.
"""
from __future__ import annotations

import socket
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import typer
from rich.console import Console

__all__ = [
    "ALL_INTERFACES",
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "DEFAULT_SCHEDULER_INTERVAL",
    "LOOPBACK_HOST",
    "LocalHTTPServer",
    "bind_server",
    "exclusive_bind",
    "host_option",
    "port_option",
    "resolve_bind",
    "scheduler_interval_option",
    "scheduler_option",
]

# The address the server binds when nobody says otherwise: this machine
# only. The dashboard holds the accounts, the tokens and the files of the
# person, so it stays on the loopback unless the network is asked for.
DEFAULT_HOST = "127.0.0.1"

# The port of the dashboard. The window of the desktop app and the pages of
# the web ask for this port, so it is the port of the app.
DEFAULT_PORT = 7777

# The tick of the agent scheduler, in seconds.
DEFAULT_SCHEDULER_INTERVAL = 30.0

# The host that means "this machine, and nothing else".
LOOPBACK_HOST = "127.0.0.1"

# The host that means "every interface of this machine" (the LAN).
ALL_INTERFACES = "0.0.0.0"

# The console of the boot: it says the LAN addresses when the network is
# opened, so the person knows where the dashboard can be reached.
console = Console()


# ── The options of the command line ─────────────────────────────────────────

def host_option() -> Any:
    """The ``--host`` option: the address to bind.

    A function instead of a value, so the two commands of the server (the
    default one and ``serve``) declare the very same flag, and the default
    lives in one place.
    """
    return typer.Option(DEFAULT_HOST, help="Bind host")


def port_option() -> Any:
    """The ``--port`` option: the port to bind."""
    return typer.Option(DEFAULT_PORT, help="Bind port")


def scheduler_option() -> Any:
    """The ``--with-scheduler/--no-scheduler`` option of the ``serve`` command."""
    return typer.Option(
        True,
        "--with-scheduler/--no-scheduler",
        help="Start the agent scheduler thread",
    )


def scheduler_interval_option() -> Any:
    """The ``--scheduler-interval`` option: the tick of the scheduler."""
    return typer.Option(
        DEFAULT_SCHEDULER_INTERVAL,
        help="Scheduler tick interval in seconds",
    )


# ── The address to bind ─────────────────────────────────────────────────────

def _lan_addresses() -> list[str]:
    """The addresses of this machine on the network.

    The address is asked of the routing table with a socket that sends
    nothing: there is no packet on the wire, and the loopback addresses are
    left out (they are of no use to a phone).
    """
    ips: set[str] = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


def resolve_bind(host: str, port: int) -> str:
    """The address to bind: the one that was asked for, or the network.

    The network is opened only when it is wanted (OPS_ALLOW_MOBILE=1, or the
    person's choice when the desktop app passes OPS_ALLOW_MOBILE=setting --
    see ``network_access``) and the host is still the loopback default: then
    the server binds every interface and says the LAN addresses and the
    pairing hint. An explicit host is never touched: an operator who asked
    for one address gets that address.

    The default stays localhost-only (private).
    """
    from . import network_access

    allow = network_access.wanted()
    if allow and host == LOOPBACK_HOST:
        host = ALL_INTERFACES
    if allow:
        console.print("[bold cyan]▸ MOBILE ACCESS ON[/bold cyan] — bound to LAN")
        for ip in _lan_addresses():
            console.print(f"    http://{ip}:{port}")
        console.print(f"    Pair a phone at [cyan]http://{LOOPBACK_HOST}:{port}/pair[/cyan]")
    return host


# ── The socket ──────────────────────────────────────────────────────────────

def exclusive_bind() -> bool:
    """True where ``SO_REUSEADDR`` would let a second process share our port."""
    return sys.platform == "win32"


class LocalHTTPServer(ThreadingHTTPServer):
    """``ThreadingHTTPServer`` with the right "port already in use" semantics.

    On POSIX ``SO_REUSEADDR`` only allows re-binding a port in TIME_WAIT, and a
    second bind to a port in use still fails. On Windows it allows two processes
    to bind the very same port, so the "refuse to start" guard of
    :func:`bind_server` would never fire. There the server must not set it and must
    set ``SO_EXCLUSIVEADDRUSE`` instead. Everywhere else this is exactly
    ``ThreadingHTTPServer``. UNTESTED on real Windows.
    """

    # The queue of connections waiting to be accepted. The browser opens one
    # connection per resource (the server speaks HTTP/1.0, so it cannot reuse
    # one) and Chrome opens six of them at once: with the default queue of
    # five the extra ones were dropped, the browser got a resource with no
    # response (no error anywhere), and the panel stayed on "cargando..." for
    # ever with half of its scripts missing. Keep-alive is not the fix here:
    # the panel holds four SSE streams open, and those would take the
    # browser's six connections for themselves.
    request_queue_size = 128

    def handle_error(self, request, client_address) -> None:
        # A browser that drops a connection (a tab closed or navigated away, a
        # stream it gave up on) is not a server error, but the stdlib printed
        # the whole traceback for it: the app's log filled with "Connection
        # reset by peer" and hid the errors that matter. Those stay printed.
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError)):
            return
        super().handle_error(request, client_address)

    def server_bind(self) -> None:
        if exclusive_bind():
            self.allow_reuse_address = False
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def bind_server(
    host: str,
    port: int,
    handler: type[BaseHTTPRequestHandler],
) -> ThreadingHTTPServer:
    """Bind the HTTP server, failing loudly if the port is taken.

    A local process that grabs the port first would receive the app's boot
    nonce and become the privileged origin of the app (it could hand out the
    app token). So: refuse to start instead of silently serving somebody
    else, and say so. 2026-10-23.

    The handler is given by the caller: the module of the boot does not
    import the server (that would be a cycle).
    """
    try:
        return LocalHTTPServer((host, port), handler)
    except OSError as e:
        raise SystemExit(
            f"Cannot bind {host}:{port} — {e}.\n"
            f"Another process is already using that port. Close it (or run the "
            f"app on another port) and try again."
        ) from e

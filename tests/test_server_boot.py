"""The startup of the server: the address it binds, the socket and the CLI.

The rules live in ``ops_dashboard/server_boot.py`` now, and this file is their
guard: the dashboard binds this machine only unless the network is asked for,
the port that is taken is refused with a clear refusal, and the command line
parses the same options as before the extraction.

    pytest tests/test_server_boot.py -v
"""
from __future__ import annotations

import json
import sys

import pytest
import typer
from typer.testing import CliRunner

from ops_dashboard import server, server_boot


def _cli() -> typer.Typer:
    """A command that declares the options of the server, and nothing else."""
    app = typer.Typer()

    @app.command()
    def run(
        host: str = server_boot.host_option(),
        port: int = server_boot.port_option(),
        with_scheduler: bool = server_boot.scheduler_option(),
        scheduler_interval: float = server_boot.scheduler_interval_option(),
    ) -> None:
        typer.echo(json.dumps({
            "host": host,
            "port": port,
            "with_scheduler": with_scheduler,
            "scheduler_interval": scheduler_interval,
        }))

    return app


def _parsed(*args: str) -> dict:
    """The options of the command line, as the command parsed them."""
    result = CliRunner().invoke(_cli(), list(args))
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_the_defaults_are_the_ones_of_the_app():
    assert server_boot.DEFAULT_HOST == "127.0.0.1"
    assert server_boot.DEFAULT_PORT == 7777
    assert server_boot.DEFAULT_SCHEDULER_INTERVAL == 30.0
    # The options of the command line carry those defaults.
    assert server_boot.host_option().default == server_boot.DEFAULT_HOST
    assert server_boot.port_option().default == server_boot.DEFAULT_PORT
    assert server_boot.scheduler_option().default is True
    assert server_boot.scheduler_interval_option().default == server_boot.DEFAULT_SCHEDULER_INTERVAL


def test_the_command_line_parses_the_options_of_the_server():
    parsed = _parsed()
    assert parsed["host"] == server_boot.DEFAULT_HOST
    assert parsed["port"] == server_boot.DEFAULT_PORT
    assert parsed["with_scheduler"] is True
    assert parsed["scheduler_interval"] == server_boot.DEFAULT_SCHEDULER_INTERVAL
    # And the flags that say something else.
    parsed = _parsed("--host", "0.0.0.0", "--port", "9000", "--no-scheduler",
                     "--scheduler-interval", "5")
    assert parsed["host"] == "0.0.0.0"
    assert parsed["port"] == 9000
    assert parsed["with_scheduler"] is False
    assert parsed["scheduler_interval"] == 5.0


def test_the_server_declares_the_same_options():
    """The app of the server offers the same flags, with the same defaults.

    The flags are read from the command itself and not from the help: the
    help is painted by Rich, and Rich paints the name of a long option in
    its own way depending on the width of the terminal (on the narrow
    terminal of the CI the option came out as "-host", and the test failed
    on a flag that was there all along).
    """
    result = CliRunner().invoke(server.app, ["--help"])
    assert result.exit_code == 0, result.output
    root = typer.main.get_command(server.app)
    flags = {opt for p in root.params for opt in (*p.opts, *p.secondary_opts)}
    assert "--host" in flags and "--port" in flags
    defaults = {p.name: p.default for p in root.params}
    assert defaults["host"] == "127.0.0.1" and defaults["port"] == 7777
    serve = root.commands["serve"]
    serve_flags = {opt for p in serve.params for opt in (*p.opts, *p.secondary_opts)}
    assert "--with-scheduler" in serve_flags
    assert "--no-scheduler" in serve_flags
    assert "--scheduler-interval" in serve_flags


def test_the_server_binds_this_machine_only_by_default(monkeypatch):
    monkeypatch.delenv("OPS_ALLOW_MOBILE", raising=False)
    assert server_boot.resolve_bind(server_boot.DEFAULT_HOST, 7777) == "127.0.0.1"
    # The rule of the module is the rule of the server: the same function.
    assert server._resolve_bind is server_boot.resolve_bind


def test_the_network_is_opened_only_when_it_is_asked_for(monkeypatch):
    monkeypatch.setenv("OPS_ALLOW_MOBILE", "1")
    assert server_boot.resolve_bind(server_boot.LOOPBACK_HOST, 7777) == "0.0.0.0"
    # An explicit host is never touched: the operator asked for one address.
    assert server_boot.resolve_bind("192.168.1.5", 7777) == "192.168.1.5"
    # And a host that is not the loopback default is left alone even when the
    # network is open.
    assert server_boot.resolve_bind("localhost", 7777) == "localhost"


def test_the_loopback_default_never_leaves_the_machine(monkeypatch):
    """The default is private: the network is never opened without a choice."""
    for mode in ("", "0", "no"):
        monkeypatch.setenv("OPS_ALLOW_MOBILE", mode)
        assert server_boot.resolve_bind(server_boot.DEFAULT_HOST, 7777) == "127.0.0.1"


def test_the_socket_refuses_a_port_that_is_taken():
    first = server_boot.bind_server("127.0.0.1", 0, server.DashboardHandler)
    port = first.server_address[1]
    try:
        with pytest.raises(SystemExit) as error:
            server_boot.bind_server("127.0.0.1", port, server.DashboardHandler)
        assert "Cannot bind" in str(error.value)
    finally:
        first.server_close()


def test_the_server_binds_with_its_own_handler():
    srv = server._bind_server("127.0.0.1", 0)
    try:
        assert isinstance(srv, server_boot.LocalHTTPServer)
        assert srv.RequestHandlerClass is server.DashboardHandler
        assert srv.daemon_threads
    finally:
        srv.server_close()


def test_the_socket_is_the_one_of_the_module():
    assert server._LocalHTTPServer is server_boot.LocalHTTPServer
    assert server._exclusive_bind is server_boot.exclusive_bind
    assert issubclass(server_boot.LocalHTTPServer, server.ThreadingHTTPServer)
    # The queue of the connections is wide: a browser opens six at once.
    assert server_boot.LocalHTTPServer.request_queue_size == 128


def test_the_exclusive_bind_follows_the_platform(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert server_boot.exclusive_bind()
    monkeypatch.setattr(sys, "platform", "linux")
    assert not server_boot.exclusive_bind()

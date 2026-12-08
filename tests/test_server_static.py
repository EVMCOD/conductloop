"""The rules of the static assets of the dashboard.

The server answers with the files of the web folder. The type of the answer,
the place it may read from and the headers that go with it are rules, and
they live in ``ops_dashboard/server_static.py`` now. This file is their
guard: the type of an asset is the one of its extension (the same on every
machine), a path that climbs out of the folder ("../") is refused, and every
answer of the server carries the security headers. The last part of the file
is the server itself: a rule nobody calls is a rule nobody has.

    pytest tests/test_server_static.py -v
"""
from __future__ import annotations

import http.client
import socket
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import server_static


@pytest.mark.parametrize("name,expected", [
    ("index.html", "text/html; charset=utf-8"),
    ("app.js", "application/javascript; charset=utf-8"),
    ("app.css", "text/css; charset=utf-8"),
    ("i18n/en.json", "application/json; charset=utf-8"),
    ("logo.svg", "image/svg+xml"),
])
def test_the_type_of_an_asset_is_the_one_of_its_extension(name, expected):
    assert server_static.content_type_for(name) == expected


def test_the_type_does_not_depend_on_the_case_nor_on_the_query():
    assert server_static.content_type_for("APP.JS") == server_static.content_type_for("app.js")
    assert server_static.content_type_for("app.js?v=3") == "application/javascript; charset=utf-8"
    assert server_static.content_type_for(Path("web/app.js")) == "application/javascript; charset=utf-8"


def test_an_extension_nobody_knows_is_an_opaque_binary():
    assert server_static.content_type_for("data.unknown-extension") == server_static.DEFAULT_CONTENT_TYPE


def test_every_asset_of_the_dashboard_has_a_type_we_know():
    for path in server_static.STATIC_DIR.rglob("*"):
        if path.is_file():
            assert server_static.content_type_for(path) != server_static.DEFAULT_CONTENT_TYPE, path


@pytest.mark.parametrize("path", [
    "../secret.txt",
    "..",
    "../../etc/passwd",
    "i18n/../../secret.txt",
    "/../secret.txt",
    "..\\secret.txt",
    "C:/Windows/system.ini",
    "",
])
def test_a_path_that_climbs_out_of_the_folder_is_refused(path):
    assert server_static.is_safe_relative_path(path) is False
    assert server_static.resolve_static_path(path) is None
    assert server_static.static_file_for(path) is None


def test_a_path_of_the_folder_is_accepted():
    assert server_static.is_safe_relative_path("app.js") is True
    assert server_static.resolve_static_path("app.js") == (server_static.STATIC_DIR / "app.js").resolve()


def test_a_file_of_the_folder_is_found_and_the_other_one_is_not():
    assert server_static.static_file_for("index.html") == (server_static.STATIC_DIR / "index.html").resolve()
    assert server_static.static_file_for("there-is-no-such-file.js") is None


def test_a_symlink_that_points_out_of_the_folder_is_refused(tmp_path):
    root = tmp_path / "web"
    root.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("the secret of nobody", encoding="utf-8")
    link = root / "link.txt"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("this system does not allow symlinks")
    assert server_static.static_file_for("link.txt", root) is None


def test_the_pages_of_the_dashboard_are_files_of_the_folder():
    for path, name in server_static.STATIC_PAGES.items():
        assert server_static.static_page_for(path) == name
        assert (server_static.STATIC_DIR / name).is_file(), name
    assert server_static.static_page_for("/there-is-no-such-page") is None


def test_the_security_headers_are_the_ones_of_the_server():
    assert server_static.SECURITY_HEADERS["X-Content-Type-Options"] == "nosniff"
    assert server_static.SECURITY_HEADERS["X-Frame-Options"] == "DENY"
    assert server_static.SECURITY_HEADERS["Referrer-Policy"] == "no-referrer"
    copy = server_static.security_headers()
    copy["X-Frame-Options"] = "SAMEORIGIN"
    assert server_static.SECURITY_HEADERS["X-Frame-Options"] == "DENY"


def test_the_headers_are_written_with_the_writer_of_the_answer():
    written = dict()
    server_static.send_security_headers(lambda name, value: written.__setitem__(name, value))
    assert written == server_static.SECURITY_HEADERS


def test_the_policy_of_the_pages_is_strict_where_it_matters():
    assert "default-src 'self'" in server_static.LEGACY_PAGE_CSP
    assert "object-src 'none'" in server_static.LEGACY_PAGE_CSP
    assert "frame-ancestors 'none'" in server_static.LEGACY_PAGE_CSP
    assert "base-uri 'none'" in server_static.LEGACY_PAGE_CSP


def test_the_server_still_exports_the_rules_of_the_assets():
    """The rules moved: the callers that import them from the server keep working."""
    from ops_dashboard import server

    assert server.LEGACY_PAGE_CSP == server_static.LEGACY_PAGE_CSP
    assert server.SECURITY_HEADERS == server_static.SECURITY_HEADERS
    assert server.STATIC_DIR == server_static.STATIC_DIR
    assert server._STATIC_PAGES == server_static.STATIC_PAGES


@pytest.fixture(scope="module")
def server_port(tmp_path_factory):
    """The real handler on a real port, with a throwaway database."""
    data_dir = tmp_path_factory.mktemp("server-static")
    patch = pytest.MonkeyPatch()
    patch.setenv("CONDUCTLOOP_DB_PATH", str(data_dir / "static.db"))
    patch.setenv("OPS_DATA_DIR", str(data_dir))
    from ops_dashboard import db
    from ops_dashboard.server import DashboardHandler

    patch.setattr(db, "DB_PATH", data_dir / "static.db")
    db.init_db()

    class _Quiet(DashboardHandler):
        def log_message(self, *_args):
            pass

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _Quiet)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield port
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        patch.undo()


def _get(port: int, path: str) -> tuple:
    """(status, body, headers) of a GET with the path written as it is.

    http.client keeps the ".." of the path (a browser would clean it up
    before asking), so the test can ask for a path that climbs out.
    """
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        body = response.read().decode("utf-8", "replace")
        return response.status, body, dict(response.getheaders())
    finally:
        connection.close()


def test_the_server_serves_an_asset_with_its_type_and_its_headers(server_port):
    # "/dialog.js" is a file of the web folder with no route of its own: it
    # is served by the router of the server, with the type of its extension.
    status, _body, headers = _get(server_port, "/dialog.js")
    assert status == 200
    assert headers["Content-Type"] == "application/javascript; charset=utf-8"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Referrer-Policy"] == "no-referrer"


def test_a_path_that_climbs_out_of_the_folder_is_not_served(server_port):
    status, body, _headers = _get(server_port, "/i18n/../manifest.json")
    assert status == 404
    assert "manifest" not in body.lower()
    status, body, _headers = _get(server_port, "/../ops_dashboard/server.py")
    assert status == 404
    assert "DashboardHandler" not in body

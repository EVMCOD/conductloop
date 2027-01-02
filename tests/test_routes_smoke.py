"""End-to-end HTTP smoke test: the pages, their assets and the core API.

Boots the real ``DashboardHandler`` on an ephemeral port against a throwaway
database, then walks the surface of the product the way a browser does:

* every primary page answers 200 with a real HTML document (no traceback of
  the server in the body, no half-rendered page);
* every local file a page asks for — its scripts and its stylesheets — is
  there (a renamed file is a 404 in the browser and nothing else);
* every core read endpoint answers 200 with JSON.

The pages of the newest features are in the sweep too: the Mini-CRM
(``/leads``) and the Business Workflows (``/workflows``), with the account of
the email connector (``/api/email/config``) and the briefing of the day
(``/api/briefing/daily``) among the reads. They are the surfaces that grew
last, so they are the ones nobody opens every day — and an open error is an
error nobody sees until it happens in front of somebody.

The in-app browser (``/browser``) is in the sweep as well: its page asks
for a script and a stylesheet of its own, and a stylesheet is served by a
route of its own — a page whose CSS the server does not know opens without
a style, and nothing else says so.

The unit tests of the app cannot see this class of bug: a page is a file on
disk and the API is a chain of ``elif``, so an endpoint that is declared but
never wired (the ``/api/health`` 404 of the past) or a page that asks for a
file that was renamed stays invisible until somebody opens the app.

No network, no provider, no keys: the server only reads the throwaway
database of the fixture.

    pytest tests/test_routes_smoke.py -v
"""
from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from urllib.parse import urljoin, urlsplit

import pytest

# The pages a person opens. Every one of them must answer with a document.
PAGES = (
    "/",
    "/sessions",
    "/learning",
    "/agents",
    "/boardroom",
    "/settings",
    "/wizard",
    "/leads",
    "/workflows",
    "/browser",
    "/night",
)

# The core reads of the app: the JSON that every visit of the UI asks for.
# The Mini-CRM, the email connector, the workflow catalog and the briefing
# of the day are in here too: they are pages the person opens, and a page
# that asks for an answer the server does not give is a broken page.
API_ENDPOINTS = (
    "/api/health",
    "/api/sessions",
    "/api/agents",
    "/api/projects",
    "/api/learning/lessons",
    "/api/learning/trend",
    "/api/leads",
    "/api/email/config",
    "/api/workflows",
    "/api/briefing/daily",
    "/api/nudges",
    "/api/night-report",
)

# What a broken answer looks like in the body of a page: the traceback of the
# server, or the answer of its 500 handler.
_ERROR_MARKERS = (
    "Traceback (most recent call last)",
    "internal server error",
    "TemplateNotFound",
    "jinja2.exceptions",
)


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def base_url(tmp_path_factory):
    """The real handler on a real port, with a throwaway database.

    The pattern of the other server tests: a temporary DB path, the schema
    of that DB, and the handler of the product on an ephemeral port. The
    environment is restored when the module is done, so the rest of the
    suite never sees this database.
    """
    data_dir = tmp_path_factory.mktemp("routes-smoke")
    db_path = data_dir / "smoke.db"

    patch = pytest.MonkeyPatch()
    patch.setenv("CONDUCTLOOP_DB_PATH", str(db_path))
    patch.setenv("OPS_DATA_DIR", str(data_dir))

    from ops_dashboard import db
    from ops_dashboard.server import DashboardHandler

    patch.setattr(db, "DB_PATH", db_path)
    db.init_db()

    class _QuietHandler(DashboardHandler):
        def log_message(self, *_a):  # silence per-request stderr noise
            pass

    port = _free_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), _QuietHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        patch.undo()


def _get(base: str, path: str, timeout: float = 15.0) -> tuple[int, bytes, str]:
    """(status, body, content-type) of a GET.

    A 404 or a 500 is a status, not an exception: the test is about them.
    """
    request = urllib.request.Request(base + path)
    request.add_header("Accept-Language", "en")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read(), response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers.get("Content-Type", "")


class _Assets(HTMLParser):
    """The files a page asks for: its scripts and its stylesheets."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.urls: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict((k.lower(), v or "") for k, v in attrs)
        if tag == "script" and a.get("src"):
            self.urls.append(a["src"])
        elif tag == "link" and a.get("href") and "stylesheet" in a.get("rel", "").lower().split():
            self.urls.append(a["href"])


def _local_assets(html: str, page_url: str) -> list[str]:
    """The local assets of a page, as the paths the server is asked for.

    A relative URL is resolved against the page the way a browser does it:
    ``dialog.js`` on ``/`` is ``/dialog.js``. An outside URL (or a ``data:``
    one) is not ours to serve, so it is left out.
    """
    parser = _Assets()
    parser.feed(html)
    parser.close()
    assets: list[str] = []
    for url in parser.urls:
        if url.startswith(("http://", "https://", "//", "data:", "#", "mailto:")):
            continue
        parts = urlsplit(urljoin(page_url, url))
        if parts.netloc and parts.netloc != urlsplit(page_url).netloc:
            continue  # another host: not our file
        assets.append(parts.path + (f"?{parts.query}" if parts.query else ""))
    return assets


# ── the pages ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("page", PAGES)
def test_the_page_answers_with_a_document(base_url, page):
    """200, and a document: no error of the server in the body."""
    status, body, content_type = _get(base_url, page)
    assert status == 200, f"{page} answered {status}"
    assert "html" in content_type.lower(), f"{page} answered {content_type}"
    text = body.decode("utf-8", "replace")
    assert text.strip(), f"{page} answered an empty page"
    assert "<html" in text.lower(), f"{page} is not an HTML document"
    assert "</html>" in text.lower(), f"{page} is not a closed HTML document"
    assert "<title" in text.lower(), f"{page} is not a document with a title"
    assert "<body" in text.lower(), f"{page} is not a document with a body"
    for marker in _ERROR_MARKERS:
        assert marker not in text, f"{page} leaked the marker {marker}"


# ── the assets of the pages ───────────────────────────────────────────────

def test_every_local_asset_of_the_pages_is_served(base_url):
    """No 404: a script or a stylesheet that is not there breaks the page."""
    missing: list[str] = []
    empty: list[str] = []
    checked = 0
    for page in PAGES:
        status, body, _ = _get(base_url, page)
        assert status == 200, f"{page} answered {status}"
        html = body.decode("utf-8", "replace")
        assets = _local_assets(html, urljoin(base_url, page))
        # A page that asks for nothing would make this sweep blind.
        assert assets, f"{page} asks for no script and no stylesheet"
        for asset in assets:
            checked += 1
            astatus, abody, ctype = _get(base_url, asset)
            if astatus != 200:
                missing.append(f"{page} -> {asset}: {astatus}")
                continue
            if not abody.strip():
                empty.append(f"{page} -> {asset}")
                continue
            # The file is there, and it is the file the page asked for.
            if asset.split("?")[0].endswith(".css"):
                assert "css" in ctype.lower(), f"{asset} answered {ctype}"
            if asset.split("?")[0].endswith(".js"):
                assert "javascript" in ctype.lower(), f"{asset} answered {ctype}"
    # The check is only worth something if it looked at something.
    assert checked >= len(PAGES), f"the pages ask for {checked} assets: too few to be a sweep"
    assert not missing, "assets that are not served:\n" + "\n".join(missing)
    assert not empty, "assets that are served empty:\n" + "\n".join(empty)


def test_the_browser_page_is_served_with_its_script_and_its_style(base_url):
    """The in-app browser opens with its script and its stylesheet.

    A stylesheet is served by a route of its own (the server serves the
    scripts of the web directory by themselves, not the styles), so a
    missing one is a window without a style — and nothing else says so.
    """
    status, body, content_type = _get(base_url, "/browser")
    assert status == 200, f"/browser answered {status}"
    assert "html" in content_type.lower(), f"/browser answered {content_type}"
    html = body.decode("utf-8", "replace")
    assert "/browser.js" in html and "/browser.css" in html
    for asset, kind in (("/browser.js", "javascript"), ("/browser.css", "css")):
        astatus, abody, atype = _get(base_url, asset)
        assert astatus == 200, f"{asset} answered {astatus}"
        assert kind in atype.lower(), f"{asset} answered {atype}"
        assert abody.strip(), f"{asset} is served empty"


# ── the core API ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("endpoint", API_ENDPOINTS)
def test_the_core_endpoint_answers_json(base_url, endpoint):
    """200 and JSON: the answer the UI reads on every visit."""
    status, body, content_type = _get(base_url, endpoint)
    assert status == 200, f"{endpoint} answered {status}"
    assert "json" in content_type.lower(), f"{endpoint} answered {content_type}"
    payload = json.loads(body)  # a raise here is the failure
    assert payload is not None

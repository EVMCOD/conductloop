"""The full-surface audit of ConductLoop: every page, every asset, every
dictionary, every script, and the API of a fresh install.

What this file is
-----------------
One sweep over the whole surface of the product, over real HTTP, against a
**fresh install** (a throwaway database with the schema of the app and
nothing else in it: no demo rows, no keys, no personal paths). It answers
the questions a unit test cannot:

1. *Does every page open?*  Every ``ops_dashboard/web/*.html`` file is mapped
   to the path the browser asks for, and each of those paths must answer
   ``200`` with ``text/html``, a body that is not empty, and the security
   headers of the app (``Content-Security-Policy`` and
   ``X-Content-Type-Options: nosniff``) — and with *that* file, byte by
   byte, not with the page of another feature.
2. *Does every page load?*  Every ``<script src>``, every
   ``<link rel=stylesheet href>`` and every ``<img src>`` of every page, plus
   every dictionary of ``data-i18n-pages`` (``/api/i18n/<page>.<locale>.json``),
   must answer ``200`` with the right MIME type.  A file that was renamed is
   a 404 in the browser and nothing else: the page opens and stays blank.
   Every file of the web folder is also asked for at its own path.
3. *Does every script parse?*  Every ``ops_dashboard/web/*.js`` file must
   parse cleanly (``node --check`` when node is installed; static sanity
   checks always).  A syntax error is a page that opens with no behaviour
   and no message.
4. *Does a fresh install answer?*  Every bootstrap ``GET`` of the pages must
   answer ``200`` with JSON on a database that was created a second ago, and
   every endpoint of the sweep must be a route the registry really has.
   This is where the "works on my machine, with my rows" bugs live.
5. *Does every door open?*  Every internal link of the nav and of the pages
   must answer ``200`` (or a valid redirect), never a ``404`` and never a
   ``500``.

Why it is worth the time
------------------------
The product grew one page at a time and every page grew its own scripts.
Nothing kept the list of pages in one place, so a page that nobody routed
(a file with no path) stayed invisible: there was no test that asked for it.
This file is that list, written down, and it fails the moment a page, an
asset or an endpoint is added without being wired.

How to run it
-------------
    pytest tests/test_full_surface_smoke_audit.py -v

No network, no provider, no keys: the server only reads the throwaway
database of the fixture.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import threading
import urllib.error
import urllib.request
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import pytest

REPO = Path(__file__).resolve().parent.parent
WEB_DIR = REPO / "ops_dashboard" / "web"
PKG_DIR = REPO / "ops_dashboard"


# ── the map of every page of the product ─────────────────────────────────
# The file of the web folder -> the paths the browser asks for to get it.
# Every ``*.html`` of the folder must be here: a file that is not in this map
# is a page nobody can open, and the test below fails when one shows up.
PAGE_ROUTES: dict[str, tuple[str, ...]] = {
    "index.html": ("/",),
    "ai.html": ("/ai",),
    "agents.html": ("/agents",),
    "boardroom.html": ("/boardroom",),
    "boardroom-autonomy.html": ("/boardroom/autonomy/demo",),
    "boardroom-create.html": ("/boardroom/create",),
    "boardroom-directory.html": ("/boardroom/directory",),
    "boardroom-portfolio.html": ("/boardroom/portfolio",),
    "boardroom-recap.html": ("/boardroom/recap",),
    "boardroom-thread.html": ("/boardroom/ceo/demo",),
    "boardroom-vault.html": ("/boardroom/vault",),
    "brain.html": ("/brain",),
    "browser.html": ("/browser",),
    "channels.html": ("/channels",),
    "chat.html": ("/chat",),
    "connectors.html": ("/connectors",),
    "credentials.html": ("/credentials",),
    "jobs.html": ("/jobs",),
    "leads.html": ("/leads",),
    "learning.html": ("/learning",),
    "media.html": ("/media",),
    "mobile.html": ("/mobile",),
    "night.html": ("/night",),
    "note.html": ("/note.html", "/note/demo"),
    "pair.html": ("/pair",),
    "runs.html": ("/runs",),
    "servers.html": ("/servers",),
    "sessions.html": ("/sessions",),
    "setup.html": ("/setup", "/settings"),
    "status.html": ("/status",),
    "tour.html": ("/tour",),
    "wizard.html": ("/wizard",),
    "workflows.html": ("/workflows",),
}


# ── the bootstrap reads of the pages ─────────────────────────────────────
# The endpoints the pages ask for when they open. Every one of them is a
# registered route of ``ops_dashboard/routes_*.py`` (the test below checks
# that too: an endpoint that is only mentioned in a task description is an
# endpoint that answers 404).
BOOTSTRAP_ENDPOINTS: tuple[str, ...] = (
    "/api/health",
    "/api/mobile/overview",
    "/api/connectors",
    "/api/connectors/health",
    "/api/connectors/schedule",
    "/api/skills",
    "/api/skills/doctor",
    "/api/taskflows/templates",
    "/api/taskflows/runs",
    "/api/taskflows/schedules",
    "/api/webhooks/inbound",
    "/api/brain/memories",
    "/api/brain/documents",
    "/api/brain/cache-stats",
    "/api/brain/analytics",
    "/api/leads",
    "/api/leads/outreach-queue",
    "/api/sessions",
    "/api/safety/policy",
    "/api/safety/rules",
    "/api/search?q=welcome",
    "/api/chat/search?q=welcome",
    "/api/teams",
    "/api/members",
    "/api/orgchart",
    "/api/hierarchy",
    "/api/decisions",
    "/api/costs",
    "/api/code_todos",
    "/api/templates",
)


# ── the small helpers ────────────────────────────────────────────────────

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _get(base: str, path: str, timeout: float = 20.0):
    """(status, body, headers) of a GET.

    A 404 or a 500 is a status, not an exception: the audit is about them.
    """
    request = urllib.request.Request(base + path)
    request.add_header("Accept-Language", "en")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read(), dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


@pytest.fixture(scope="module")
def fresh_install(tmp_path_factory):
    """The real handler on a real port, over a **fresh install**.

    Nothing of the developer's machine is in it: the data folder, the
    configuration and the database are three fresh paths of a temporary
    directory, the schema of the app is created and nothing else is written
    (no demo rows, no keys, no projects of anybody). This is what a brand
    new Mac has on the day the app is installed.
    """
    data_dir = tmp_path_factory.mktemp("fresh-install")
    db_path = data_dir / "ops.db"

    patch = pytest.MonkeyPatch()
    patch.setenv("CONDUCTLOOP_DB_PATH", str(db_path))
    patch.setenv("OPS_DATA_DIR", str(data_dir))
    patch.setenv("OPS_CONFIG_PATH", str(data_dir / "config.json"))
    patch.setenv("OPS_SECRETS_DIR", str(data_dir / "secrets"))
    patch.setenv("OPS_PROJECTS_FILE", str(data_dir / "projects.local.json"))
    patch.delenv("CONDUCTLOOP_DEMO", raising=False)

    from ops_dashboard import db
    from ops_dashboard.indexers import live_urls
    from ops_dashboard.server import DashboardHandler

    patch.setattr(db, "DB_PATH", db_path)
    db.init_db()
    live_urls.ensure_schema()

    class _QuietHandler(DashboardHandler):
        def log_message(self, *_a):  # silence per-request stderr noise
            pass

    port = _free_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), _QuietHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {"base_url": f"http://127.0.0.1:{port}", "db_path": db_path,
               "data_dir": data_dir}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        patch.undo()


@pytest.fixture(scope="module")
def base_url(fresh_install):
    """The address of the fresh install."""
    return fresh_install["base_url"]


@pytest.fixture(scope="module")
def fresh_db_path(fresh_install):
    """The database of the fresh install."""
    return fresh_install["db_path"]


class _Refs(HTMLParser):
    """What a page asks the server for: its scripts, its styles, its images
    and the pages of its dictionaries."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.assets: list[str] = []
        self.pages: list[str] = []
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "script":
            if a.get("src"):
                self.assets.append(a["src"])
            for page in (a.get("data-i18n-pages") or "").split():
                self.pages.append(page)
        elif tag == "link":
            rel = (a.get("rel") or "").lower().split()
            if "stylesheet" in rel and a.get("href"):
                self.assets.append(a["href"])
        elif tag == "img" and a.get("src"):
            self.assets.append(a["src"])
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])


def _parse(html: str) -> _Refs:
    parser = _Refs()
    parser.feed(html)
    parser.close()
    return parser


def _local(path_or_url: str, page_url: str) -> str | None:
    """The path of the server a local reference asks for, or None.

    A reference to another host, to a ``data:`` URI or to a fragment is not
    ours to serve: it is left out.
    """
    if not path_or_url:
        return None
    if path_or_url.startswith(("http://", "https://", "//", "data:", "#", "mailto:", "tel:", "javascript:")):
        return None
    parts = urlsplit(urljoin(page_url, path_or_url))
    if parts.netloc and parts.netloc != urlsplit(page_url).netloc:
        return None  # another host
    if not parts.path:
        return None
    return parts.path + (f"?{parts.query}" if parts.query else "")


def _html_pages() -> list[tuple[str, str]]:
    """(file name, route) of every page of the map, in a stable order."""
    out: list[tuple[str, str]] = []
    for name in sorted(PAGE_ROUTES):
        for route in PAGE_ROUTES[name]:
            out.append((name, route))
    return out


# ── 1. every page opens ──────────────────────────────────────────────────

def test_every_page_of_the_web_folder_is_mapped():
    """The map of the pages is the whole folder: no page is left out.

    A ``*.html`` file that nobody routes is a page that cannot be opened.
    The map is written here, so a new page without a path fails this test
    instead of waiting for somebody to notice the dead door.
    """
    on_disk = {p.name for p in WEB_DIR.glob("*.html")}
    assert on_disk == set(PAGE_ROUTES), (
        "the pages of the web folder and the map of the test disagree: "
        f"only on disk {sorted(on_disk - set(PAGE_ROUTES))}, "
        f"only in the map {sorted(set(PAGE_ROUTES) - on_disk)}"
    )


def test_every_page_is_served_by_the_code():
    """Every page of the folder is named by the code of the server.

    A page that no module mentions is a page the server does not know: the
    request falls through to the 404 of the bottom of the chain.
    """
    sources = "\n".join(
        p.read_text(encoding="utf-8", errors="replace")
        for p in sorted(PKG_DIR.glob("*.py"))
    )
    orphans = [name for name in sorted(PAGE_ROUTES) if name not in sources]
    assert not orphans, f"pages that no module of the server serves: {orphans}"


@pytest.mark.parametrize("name,route", _html_pages(),
                         ids=[f"{n}->{r}" for n, r in _html_pages()])
def test_every_page_answers_with_a_secure_document(base_url, name, route):
    """200, ``text/html``, a body that is not empty, and the security headers."""
    status, body, headers = _get(base_url, route)
    assert status == 200, f"{route} ({name}) answered {status}"
    content_type = headers.get("Content-Type", "")
    assert "text/html" in content_type.lower(), f"{route} answered {content_type}"
    assert body.strip(), f"{route} answered an empty body"
    assert b"<html" in body.lower(), f"{route} is not an HTML document"
    csp = headers.get("Content-Security-Policy", "")
    assert csp, f"{route} answered without a Content-Security-Policy"
    assert "default-src" in csp, f"{route} answered a policy without default-src: {csp}"
    assert headers.get("X-Content-Type-Options", "").lower() == "nosniff", (
        f"{route} answered without nosniff"
    )


@pytest.mark.parametrize("name,route", _html_pages(),
                         ids=[f"{n}->{r}" for n, r in _html_pages()])
def test_every_route_serves_the_file_of_the_map(base_url, name, route):
    """The path answers with the file the map says it answers with.

    A path that answers with the page of another feature is worse than a
    404: the person opens a door and sees something else. The bodies are
    compared as they are, byte by byte.
    """
    status, body, _ = _get(base_url, route)
    assert status == 200, f"{route} answered {status}"
    wanted = (WEB_DIR / name).read_text(encoding="utf-8")
    got = body.decode("utf-8", "replace")
    assert got.strip() == wanted.strip(), (
        f"{route} does not serve {name}: the body of the answer is another page"
    )


def test_every_file_of_the_web_folder_is_served(base_url):
    """Every file of the folder answers 200 at its own path.

    A stylesheet or an image that no route serves is a page that opens
    without its style (or without its face): the browser asks for it and
    gets a 404, and nothing else says so.
    """
    missing: list[str] = []
    checked = 0
    for f in sorted(WEB_DIR.rglob("*")):
        if not f.is_file() or f.suffix == ".html":
            continue  # the pages are served by their own routes
        rel = "/" + str(f.relative_to(WEB_DIR)).replace(os.sep, "/")
        status, body, headers = _get(base_url, rel)
        checked += 1
        if status != 200:
            missing.append(f"{rel}: {status}")
            continue
        if not body.strip():
            missing.append(f"{rel}: served empty")
            continue
        kind = _expected_kind(rel)
        content_type = headers.get("Content-Type", "").lower()
        if kind == "javascript" and "javascript" not in content_type:
            missing.append(f"{rel}: {headers.get('Content-Type')}")
        elif kind == "css" and "css" not in content_type:
            missing.append(f"{rel}: {headers.get('Content-Type')}")
        elif kind == "json" and "json" not in content_type:
            missing.append(f"{rel}: {headers.get('Content-Type')}")
        elif kind == "image" and "image" not in content_type:
            missing.append(f"{rel}: {headers.get('Content-Type')}")
    assert checked, "the web folder holds no file to check"
    assert not missing, "files of the web folder that are not served:\n" + "\n".join(missing)


# ── 2. every asset and every dictionary is served ────────────────────────

def _expected_kind(path: str) -> str:
    """The kind of MIME the file of a path must be answered with."""
    suffix = Path(path.split("?", 1)[0]).suffix.lower()
    if suffix in (".js", ".mjs"):
        return "javascript"
    if suffix == ".css":
        return "css"
    if suffix == ".json":
        return "json"
    if suffix in (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico"):
        return "image"
    if suffix == ".webmanifest":
        return "manifest"
    if suffix in (".html", ".htm"):
        return "html"
    return ""


def test_every_asset_of_every_page_is_served(base_url):
    """No 404, no 500, the right MIME: a page that loads is a page that works.

    Every script, every stylesheet and every image of every page of the
    product is asked for over HTTP, and the answer must be the file.
    """
    missing: list[str] = []
    wrong_kind: list[str] = []
    empty: list[str] = []
    checked: set[str] = set()

    for name, route in _html_pages():
        status, body, _ = _get(base_url, route)
        assert status == 200, f"{route} answered {status}"
        refs = _parse(body.decode("utf-8", "replace"))
        page_url = urljoin(base_url, route)
        for ref in refs.assets:
            path = _local(ref, page_url)
            if not path:
                continue
            if path in checked:
                continue
            checked.add(path)
            astatus, abody, headers = _get(base_url, path)
            if astatus != 200:
                missing.append(f"{name} -> {path}: {astatus}")
                continue
            if not abody.strip():
                empty.append(f"{name} -> {path}")
                continue
            kind = _expected_kind(path)
            content_type = headers.get("Content-Type", "").lower()
            if kind == "javascript":
                if "javascript" not in content_type:
                    wrong_kind.append(f"{path}: {content_type}")
            elif kind == "css":
                if "css" not in content_type:
                    wrong_kind.append(f"{path}: {content_type}")
            elif kind == "json":
                if "json" not in content_type:
                    wrong_kind.append(f"{path}: {content_type}")
            elif kind == "image":
                if "image" not in content_type:
                    wrong_kind.append(f"{path}: {content_type}")
            elif kind == "manifest":
                if "json" not in content_type:
                    wrong_kind.append(f"{path}: {content_type}")

    assert checked, "the sweep asked for no asset at all: it would prove nothing"
    assert not missing, "assets that are not served:\n" + "\n".join(missing)
    assert not wrong_kind, "assets served with the wrong MIME:\n" + "\n".join(wrong_kind)
    assert not empty, "assets served empty:\n" + "\n".join(empty)


def test_every_dictionary_of_every_page_is_served(base_url):
    """``/api/i18n/<page>.<locale>.json`` answers 200 and is valid JSON.

    A dictionary that is not there is a page in the language of nobody: the
    keys stay in English and nobody says why.
    """
    pages: set[str] = set()
    for _name, route in _html_pages():
        status, body, _ = _get(base_url, route)
        assert status == 200, f"{route} answered {status}"
        refs = _parse(body.decode("utf-8", "replace"))
        pages.update(refs.pages)

    assert pages, "no page declares a dictionary: the sweep would prove nothing"

    broken: list[str] = []
    for page in sorted(pages):
        for locale in ("en", "es"):
            path = f"/api/i18n/{page}.{locale}.json"
            status, body, headers = _get(base_url, path)
            if status != 200:
                broken.append(f"{path}: {status}")
                continue
            if "json" not in headers.get("Content-Type", "").lower():
                broken.append(f"{path}: {headers.get('Content-Type')}")
                continue
            try:
                payload = json.loads(body)
            except Exception as exc:
                broken.append(f"{path}: not JSON ({exc})")
                continue
            if not isinstance(payload, dict):
                broken.append(f"{path}: JSON that is not an object")
    assert not broken, "dictionaries that are broken:\n" + "\n".join(broken)


def test_the_base_dictionaries_are_served(base_url):
    """``/api/i18n/en.json`` and ``/api/i18n/es.json`` answer 200 and JSON."""
    for locale in ("en", "es"):
        path = f"/api/i18n/{locale}.json"
        status, body, headers = _get(base_url, path)
        assert status == 200, f"{path} answered {status}"
        assert "json" in headers.get("Content-Type", "").lower(), (
            f"{path} answered {headers.get('Content-Type')}"
        )
        payload = json.loads(body)
        assert isinstance(payload, dict) and payload, f"{path} is not a dictionary"


# ── 3. every script parses ───────────────────────────────────────────────

def _node() -> str | None:
    """The node of the machine, if there is one."""
    found = shutil.which("node")
    if found:
        return found
    try:
        if os.path.isfile("/opt/homebrew/bin/node"):
            return "/opt/homebrew/bin/node"
    except OSError:
        pass
    return None


def test_every_script_of_the_web_folder_parses():
    """``node --check`` on every ``*.js``: a syntax error is a dead page.

    Node is not installed everywhere, so the parse is skipped when it is
    absent — but the static checks (the file is not empty, it is UTF-8, it
    has no conflict marker of a bad merge) always run.
    """
    node = _node()
    scripts = sorted(WEB_DIR.glob("*.js"))
    assert scripts, "there is no script in the web folder"

    broken: list[str] = []
    for script in scripts:
        raw = script.read_bytes()
        if not raw.strip():
            broken.append(f"{script.name}: empty")
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            broken.append(f"{script.name}: not UTF-8 ({exc})")
            continue
        for marker in ("<<<<<<<", ">>>>>>>"):
            if marker in text:
                broken.append(f"{script.name}: conflict marker {marker!r}")
        if node is None:
            continue
        result = subprocess.run([node, "--check", str(script)],
                                capture_output=True, text=True)
        if result.returncode != 0:
            broken.append(f"{script.name}: {result.stderr.strip()[:300]}")
    assert not broken, "scripts that do not parse:\n" + "\n".join(broken)


# ── 4. the bootstrap of a fresh install ──────────────────────────────────

def test_the_bootstrap_endpoints_are_registered_routes():
    """Every endpoint of the sweep is a registered route of the registry.

    An endpoint that is only written down (in a task, in a comment) answers
    404 at runtime: the registry is the list of what the server answers.
    """
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = {path for method, path in router.registered() if method == "GET"}
    missing = [ep for ep in BOOTSTRAP_ENDPOINTS
               if ep.split("?", 1)[0] not in registered]
    assert not missing, f"endpoints that no route registers: {missing}"


@pytest.mark.parametrize("endpoint", BOOTSTRAP_ENDPOINTS)
def test_the_bootstrap_endpoint_answers_json_on_a_fresh_install(base_url, endpoint):
    """200 and JSON: the answer the page reads when it opens.

    The database of the fixture was created a second ago and holds no row:
    an endpoint that needs a row has to answer with an empty list, not with
    a failure of the server.
    """
    status, body, headers = _get(base_url, endpoint)
    assert status == 200, f"{endpoint} answered {status}"
    assert "json" in headers.get("Content-Type", "").lower(), (
        f"{endpoint} answered {headers.get('Content-Type')}"
    )
    try:
        payload = json.loads(body)
    except Exception as exc:
        raise AssertionError(f"{endpoint} answered a body that is not JSON: {exc}") from exc
    assert payload is not None, f"{endpoint} answered nothing"


# ── 5. the schema of a fresh install is the whole schema ─────────────────

def test_a_fresh_install_has_the_whole_schema(fresh_db_path):
    """Every table the product counts from exists on the day one.

    The table of the vectors of the documents (``embeddings``) was created
    only by the indexer of the semantic search: on a fresh install it was
    not there, and the page of the servers counted a table that did not
    exist. The schema of the product is complete from day one now.
    """
    with sqlite3.connect(fresh_db_path) as conn:
        tables = {row[0] for row in
                  conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "embeddings" in tables, (
        f"the fresh install has no table of the vectors: {sorted(tables)}"
    )


def test_the_page_of_the_servers_answers_quietly(base_url):
    """``/api/servers`` answers 200, with the counts, and without a warning.

    A warning in the log of a fresh install is a page that opens with
    something missing: the count of the indexed documents was lost with it.
    """
    records: list[logging.LogRecord] = []

    class _Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    logger = logging.getLogger("conductloop")
    handler = _Capture()
    previous_level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.WARNING)
    try:
        status, body, headers = _get(base_url, "/api/servers")
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)

    assert status == 200, f"/api/servers answered {status}"
    assert "json" in headers.get("Content-Type", "").lower()
    payload = json.loads(body)
    rows = {row.get("key"): row for row in payload.get("capabilities", [])}
    assert "embeddings" in rows, f"/api/servers answered {sorted(rows)}"
    vectors = rows["embeddings"]
    assert isinstance(vectors.get("indexed"), int), f"the vectors count is {vectors.get('indexed')!r}"
    assert isinstance(vectors.get("total"), int), f"the documents count is {vectors.get('total')!r}"
    warnings = [r.getMessage() for r in records if r.levelno >= logging.WARNING]
    assert not warnings, "the page of the servers logged a warning on a fresh install:\n" + "\n".join(warnings)


# ── 6. the links of the pages and of the nav ─────────────────────────────

def _nav_links() -> set[str]:
    """The internal pages the nav of the app points at."""
    links: set[str] = set()
    source = (WEB_DIR / "app-nav.js").read_text(encoding="utf-8")
    for single, double in re.findall(r"'([^'\n]*)'|\"([^\"\n]*)\"", source):
        raw = single or double
        if not raw.startswith("/") or "?" in raw:
            continue
        if raw.startswith("/api/"):
            continue
        if Path(raw).suffix not in ("", "/"):
            continue  # a file, not a page
        links.add(raw)
    return links


def test_every_linked_page_answers(base_url):
    """Every door of the app opens: the nav and the pages of the product.

    A link to a page that answers 404 is a dead door in the sidebar of
    every page of the product.
    """
    targets: set[str] = set(_nav_links())

    for _name, route in _html_pages():
        status, body, _ = _get(base_url, route)
        assert status == 200, f"{route} answered {status}"
        refs = _parse(body.decode("utf-8", "replace"))
        page_url = urljoin(base_url, route)
        for href in refs.links:
            path = _local(href, page_url)
            if not path:
                continue
            targets.add(path.split("?", 1)[0])

    assert targets, "the sweep found no link at all"

    broken: list[str] = []
    for target in sorted(targets):
        status, body, headers = _get(base_url, target)
        if status in (301, 302, 303, 307, 308):
            continue  # a redirect is a valid answer
        if status != 200:
            broken.append(f"{target}: {status}")
            continue
        content_type = headers.get("Content-Type", "").lower()
        if target.startswith("/api/"):
            if "json" not in content_type:
                broken.append(f"{target}: {headers.get('Content-Type')}")
            continue
        if "text/html" not in content_type:
            broken.append(f"{target}: {headers.get('Content-Type')}")
    assert not broken, "links that do not open:\n" + "\n".join(broken)


# ── 7. every endpoint the scripts ask for is a route the server has ──────

_API_LITERAL = re.compile(r"['\"`](/api/[A-Za-z0-9_\-/\.]*)['\"`]")


def _strip_comments(text: str) -> str:
    """The code of a script, without its comments.

    A comment talks about endpoints ("/api/x" is an example of a relative
    URL) and the audit is about the endpoints the script really asks for.
    """
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in ("'", '"', "`"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                out.append(text[i])
                if text[i] == "\\" and i + 1 < n:
                    out.append(text[i + 1])
                    i += 2
                    continue
                if text[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _api_paths_of_the_scripts() -> dict[str, set[str]]:
    """The literal API paths every script of the web folder asks for."""
    found: dict[str, set[str]] = {}
    for script in sorted(WEB_DIR.glob("*.js")):
        text = _strip_comments(script.read_text(encoding="utf-8"))
        for match in _API_LITERAL.finditer(text):
            found.setdefault(match.group(1), set()).add(script.name)
    return found


def _registered_paths() -> set[str]:
    """Every path the registry of the server answers."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    return {path for _method, path in router.registered()}


def _served_by_the_legacy_chain() -> set[str]:
    """The paths the old ``if/elif`` chain of ``server.py`` answers.

    The chain is not a registry, so its paths are read from its source: a
    path that is written there with its quotes is a path the chain knows.
    """
    source = (PKG_DIR / "server.py").read_text(encoding="utf-8")
    return set(re.findall(r"[\"'](/api/[A-Za-z0-9_\-/\.]*)[\"']", source))


def _static_head(pattern: str) -> str:
    """The part of a route that is fixed (``/api/templates/`` of
    ``/api/templates/<tail...>/instantiate``)."""
    cut = pattern.find("<")
    return pattern if cut < 0 else pattern[:cut]


def test_every_endpoint_the_scripts_ask_for_is_a_route():
    """A script never asks for an endpoint the server does not have.

    A script that asks for an endpoint nobody registered gets a 404 in the
    console of the browser and an empty panel in the page: the person sees
    a button that does nothing and nobody knows why.
    """
    registered = _registered_paths()
    legacy = _served_by_the_legacy_chain()
    known = registered | legacy
    heads = [_static_head(path) for path in known]

    orphans: list[str] = []
    for path, scripts in sorted(_api_paths_of_the_scripts().items()):
        if path in known:
            continue
        # The literal is the head of the URL the script builds
        # ("/api/notes/" of "/api/notes/<id>"): a route whose fixed part
        # starts with it, or that it starts with, answers it.
        prefix = path.rstrip("/")
        if any(head.startswith(prefix) or prefix.startswith(head) for head in heads):
            continue
        orphans.append(f"{path} (asked by {', '.join(sorted(scripts))})")
    assert not orphans, "endpoints the scripts ask for and no route serves:\n" + "\n".join(orphans)


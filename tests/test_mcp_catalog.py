"""The catalogue of MCP servers (task #250).

``/connectors`` shows the apps a person can connect to. It showed nothing
about the MCP servers: the popular ones (Postgres, Playwright, Stripe…) had
to be remembered and written by hand.

The catalogue is sixty-five servers in six sections, curated in the code of
the app, and the page shows them next to the other connectors, with a pill
per section to narrow the list down. The API answers with it:

* ``GET /api/connectors/mcp-catalog`` — the whole catalogue, in JSON;
* every server says what it is for in English and in Spanish, says which
  command starts it, and says where its documentation is;
* nothing here runs a server and no secret is here: an entry says which
  key a server needs, and the person types the key.

The answers are asked over HTTP, on a real handler and an ephemeral port:
the page asks this answer on every visit, so it must be a clean 200 and
never a 500 with the traceback of the server.
"""
from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import mcp_catalog

WEB = Path(__file__).resolve().parent.parent / "ops_dashboard" / "web"
API = "/api/connectors/mcp-catalog"

# The fifty servers the catalogue promises at the very least.
MIN_SERVERS = 50

# The words of a person reads: the page must not answer with a key.
REQUIRED_FIELDS = ("id", "name", "category", "description_en", "description_es",
                   "command", "args", "docs_url")


def _req(base: str, path: str, method: str = "GET"):
    """(status, the body, the content type) of a request."""
    req = urllib.request.Request(f"{base}{path}", method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine."""
    from ops_dashboard import db as _db
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "mcp-catalog.db")
    _db.init_db()
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path))
    servers: list[ThreadingHTTPServer] = []

    def start() -> str:
        class Handler(DashboardHandler):
            def log_message(self, *args):
                pass

        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        httpd.daemon_threads = True
        servers.append(httpd)
        threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                         daemon=True).start()
        return "http://127.0.0.1:" + str(port)

    yield start
    for httpd in servers:
        httpd.shutdown()


# ── the catalogue itself ───────────────────────────────────────────────────

def test_the_catalogue_holds_fifty_servers():
    """The catalogue is what a person finds in one click: it has to be there."""
    assert len(mcp_catalog.SERVERS) >= MIN_SERVERS
    ids = [s.id for s in mcp_catalog.SERVERS]
    assert len(set(ids)) == len(ids), "two servers share an id"
    for server in mcp_catalog.SERVERS:
        assert server.name, server.id
        assert server.category in mcp_catalog.CATEGORIES, server.id
        assert server.command, server.id
        assert server.docs_url.startswith("https://"), server.id


def test_no_two_servers_are_the_same():
    """A catalogue with the same server twice is a list that lies about its
    size: the person clicks and finds the same thing again."""
    ids = [s.id.lower() for s in mcp_catalog.SERVERS]
    names = [s.name.lower() for s in mcp_catalog.SERVERS]
    assert len(set(ids)) == len(ids), "two servers share an id"
    assert len(set(names)) == len(names), "two servers share a name"
    rows = [(s.id, s.name, s.category, s.description_en, s.description_es, s.command,
             s.args, s.env, s.secret_env, s.url, s.docs_url, s.transport)
            for s in mcp_catalog.SERVERS]
    assert len(set(rows)) == len(rows), "the same server is listed twice"


def test_every_section_of_the_catalogue_has_servers():
    """The pills are the sections of the list: a section with nothing in it
    is a pill that shows an empty page."""
    used = mcp_catalog.categories_used()
    assert used == list(mcp_catalog.CATEGORIES), (
        "a section of the catalogue has no servers: " + str(used))
    for category in mcp_catalog.CATEGORIES:
        assert any(s.category == category for s in mcp_catalog.SERVERS), category


def test_the_sections_are_the_ones_the_task_asks_for():
    """The six sections the catalogue is organised in."""
    assert set(mcp_catalog.CATEGORIES) == {
        "database", "devtools", "cloud", "productivity", "sales", "web"}


def test_every_server_says_what_it_is_for_in_both_languages():
    """The page is bilingual: a server without a Spanish line is a line of
    English in a Spanish panel."""
    for server in mcp_catalog.SERVERS:
        assert server.description_en.strip(), server.id
        assert server.description_es.strip(), server.id
        assert server.description_en != server.description_es, server.id


def test_the_json_of_a_server_is_the_json_a_client_reads():
    """The JSON that is copied has to be the JSON of an MCP client."""
    for server in mcp_catalog.SERVERS:
        data = json.loads(mcp_catalog.mcp_json(server))
        assert server.id in data["mcpServers"], server.id
        entry = data["mcpServers"][server.id]
        if server.transport == "http":
            assert entry["url"].startswith("https://"), server.id
        else:
            assert entry["command"], server.id
            assert isinstance(entry["args"], list), server.id


# ── the API ────────────────────────────────────────────────────────────────

def test_the_api_answers_with_the_catalogue(server):
    """The list of the servers, with everything the page needs."""
    st, body, ctype = _req(server(), API)
    assert st == 200, body.decode("utf-8", "replace")[:300]
    assert "json" in (ctype or "")
    data = json.loads(body)
    assert data["ok"] is True
    catalog = data["catalog"]
    assert len(catalog) >= MIN_SERVERS
    assert data["count"] == len(catalog)
    for entry in catalog:
        for field in REQUIRED_FIELDS:
            assert field in entry, f"{entry.get('id')}: there is no {field}"
        assert entry["description_en"].strip(), entry["id"]
        assert entry["description_es"].strip(), entry["id"]
        assert entry["docs_url"].startswith("https://"), entry["id"]


def test_the_route_is_registered():
    """The route is on the shared registry, with the rest of the group."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    assert ("GET", API) in set(router.registered())


def test_a_catalogue_that_cannot_be_read_is_not_a_500(server, monkeypatch):
    """A list that cannot be read is an empty list: the page shows what it
    can and it is not a 500 of the server."""
    def _boom():
        raise RuntimeError("the catalogue of northwind cannot be read")

    monkeypatch.setattr(mcp_catalog, "entries", _boom)
    st, body, ctype = _req(server(), API)
    assert st == 200, body.decode("utf-8", "replace")[:300]
    assert "json" in (ctype or "")
    data = json.loads(body)
    assert data["ok"] is True and data["catalog"] == []


# ── the page ───────────────────────────────────────────────────────────────

def test_the_page_shows_the_catalogue():
    """The catalogue is drawn next to the apps, not in another page."""
    html = (WEB / "connectors.html").read_text(encoding="utf-8")
    assert 'id="mcp-catalog-card"' in html, "there is no section for the catalogue"
    assert 'id="mcp-catalog-list"' in html, "there is no place to draw it"
    js = (WEB / "connectors.js").read_text(encoding="utf-8")
    assert "renderMcpCatalog" in js, "there is no renderer"
    assert "api('/api/connectors/mcp-catalog')" in js, "the page does not ask the API"


def test_the_page_copies_the_json_with_one_click():
    """One click and the JSON of the server is on the clipboard."""
    js = (WEB / "connectors.js").read_text(encoding="utf-8")
    assert "mcp_catalog_copy" in js, "there is no copy button"
    assert "copyText" in js, "the JSON is never copied"
    assert "mcp_catalog_copied" in js, "the person is not told the copy worked"


def test_the_search_of_the_page_filters_the_catalogue_too():
    """One search box for the two catalogues."""
    js = (WEB / "connectors.js").read_text(encoding="utf-8")
    block = js.split("$('catalog-search').addEventListener")[1].split("});")[0]
    assert "renderMcpCatalog" in block, "the search does not reach the MCP catalogue"


def test_the_page_has_the_pills_of_the_sections():
    """One pill per section: one click and the catalogue shows one section."""
    html = (WEB / "connectors.html").read_text(encoding="utf-8")
    assert 'id="mcp-catalog-categories"' in html, "there are no pills for the sections"
    js = (WEB / "connectors.js").read_text(encoding="utf-8")
    assert "renderMcpCategoryPills" in js, "the pills are never drawn"
    assert "setMcpCatalogCategory" in js, "the pills do not narrow the catalogue down"
    block = js.split("function mcpCatalogMatches")[1].split("\n  }")[0]
    assert "mcpCatalogCategory" in block, "the section of the pill does not filter"


def test_the_two_languages_say_the_same_about_the_catalogue():
    """The words of the catalogue are in both languages, and the same."""
    en = json.loads((WEB / "i18n" / "connectors.en.json").read_text(encoding="utf-8"))
    es = json.loads((WEB / "i18n" / "connectors.es.json").read_text(encoding="utf-8"))
    words = ("mcp_catalog_title", "mcp_catalog_hint", "mcp_catalog_servers",
             "mcp_catalog_empty", "mcp_catalog_copy", "mcp_catalog_copied",
             "mcp_catalog_use", "mcp_catalog_used", "mcp_catalog_docs",
             "mcp_filter_all", "mcp_filter_label")
    for key in words:
        assert key in en["connectors"], f"there is no {key} in English"
        assert key in es["connectors"], f"there is no {key} in Spanish"
        assert en["connectors"][key].strip(), key
        assert es["connectors"][key].strip(), key
    for category in mcp_catalog.CATEGORIES:
        key = "mcp_category_" + category
        assert key in en["connectors"], f"there is no {key} in English"
        assert key in es["connectors"], f"there is no {key} in Spanish"


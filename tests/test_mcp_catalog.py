"""The catalogue of MCP servers (task #250), the 1-click install (#251) and
the 1-click uninstall (#252).

``/connectors`` shows the apps a person can connect to. It showed nothing
about the MCP servers: the popular ones (Postgres, Playwright, Stripe…) had
to be remembered and written by hand.

The catalogue is a hundred and twenty-six servers in six sections, curated in
the code of the app, and the page shows them next to the other connectors,
with a pill per section to narrow the list down. The API answers with it:

* ``GET /api/connectors/mcp-catalog`` — the whole catalogue, in JSON;
* every server says what it is for in English and in Spanish, says which
  command starts it, and says where its documentation is;
* nothing here runs a server and no secret is here: an entry says which
  key a server needs, and the person types the key.

And the catalogue is not a list to read but a list to use (task #251):

* ``POST /api/connectors/mcp-catalog/install`` — one click and the server
  is written in the local MCP configuration, the same store the form of the
  page writes;
* adding it twice is adding it once: the entry of the person is never
  destroyed and the server is never written twice;
* the secrets are not written: the names of the keys that are missing are
  recorded, and the person types the values (they go to the keychain).

And the life of a server is one click long in both directions (task #252):

* ``POST /api/connectors/mcp-catalog/uninstall`` — one click and the
  server is out of the local MCP configuration, with its secrets;
* removing a server that is not there is not a failure: the answer says
  it was not there;
* the page draws a "Remove" button on the tiles of the servers that are
  installed, and a pill that shows only those.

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
INSTALL = "/api/connectors/mcp-catalog/install"
UNINSTALL = "/api/connectors/mcp-catalog/uninstall"

# The hundred servers the catalogue promises at the very least.
MIN_SERVERS = 100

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


def _post(base: str, path: str, raw: bytes):
    """(status, the body) of a POST: the body goes on the wire as it is.

    The body is sent as it is written here, so a broken one is broken on
    the wire too (and the answer of the server is the one of a broken
    request).
    """
    req = urllib.request.Request(f"{base}{path}", data=raw, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _install(base: str, server_id: str):
    """(status, the body) of the install of one server of the catalogue."""
    return _post(base, INSTALL, json.dumps({"id": server_id}).encode())


def _uninstall(base: str, server_id: str):
    """(status, the body) of the uninstall of one server of the catalogue."""
    return _post(base, UNINSTALL, json.dumps({"id": server_id}).encode())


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

def test_the_catalogue_holds_a_hundred_servers():
    """The catalogue is what a person finds in one click: it has to be there."""
    assert len(mcp_catalog.SERVERS) >= MIN_SERVERS
    ids = [s.id for s in mcp_catalog.SERVERS]
    assert len(set(ids)) == len(ids), "two servers share an id"
    for server in mcp_catalog.SERVERS:
        assert server.name, server.id
        assert server.category in mcp_catalog.CATEGORIES, server.id
        assert server.command, server.id
        assert server.docs_url.startswith("https://"), server.id


def test_the_catalogue_holds_a_hundred_different_servers():
    """A hundred servers, and a hundred different ones: the person finds
    something new on every page of the list."""
    ids = [s.id for s in mcp_catalog.SERVERS]
    assert len(ids) >= MIN_SERVERS
    assert len(set(ids)) == len(ids), "two servers share an id"
    for server in mcp_catalog.SERVERS:
        assert server.id == server.id.strip().lower(), server.id
        assert "-" in server.id or server.id.isalnum(), server.id
        assert server.args or server.transport == "http", server.id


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


# ── the 1-click install (task #251) ────────────────────────────────────────

@pytest.fixture()
def memory_keychain():
    """The secrets live in memory: a test never writes to the keychain of the
    machine that runs it."""
    from ops_dashboard import connector_tokens as tokens

    prev = tokens.use_backend(tokens.MemoryBackend())
    yield tokens.backend()
    tokens.use_backend(prev)


@pytest.fixture()
def clean_registry():
    """The servers that a test installs do not stay in the registry of the
    connectors of the whole test session."""
    from ops_dashboard import connector_registry as registry

    yield
    for spec in list(registry.all_specs()):
        if spec.id.startswith("mcp-"):
            registry.unregister(spec.id)


def test_one_click_writes_the_server_in_the_local_configuration(server, clean_registry):
    """The point of the catalogue: one click and the server is there."""
    from ops_dashboard import db

    st, body = _install(server(), "postgres")
    assert st == 200, body.decode("utf-8", "replace")[:300]
    data = json.loads(body)
    assert data["ok"] is True
    assert data["id"] == "postgres"
    assert data["already_installed"] is False
    row = db.get_mcp_server("postgres")
    assert row is not None, "the server was not written in the local configuration"
    assert row["transport"] == "stdio"
    assert row["command"][0] == "npx"
    assert "@modelcontextprotocol/server-postgres" in row["command"]


def test_adding_the_same_server_twice_is_adding_it_once(server, clean_registry):
    """The button can be pressed again: the server is not written twice and
    the answer says that it was already there."""
    from ops_dashboard import db

    st, body = _install(server(), "duckdb")
    assert st == 200, body.decode("utf-8", "replace")[:300]
    st, body = _install(server(), "duckdb")
    assert st == 200, body.decode("utf-8", "replace")[:300]
    data = json.loads(body)
    assert data["ok"] is True
    assert data["id"] == "duckdb"
    assert data["already_installed"] is True
    rows = [r for r in db.list_mcp_servers() if r["name"] == "duckdb"]
    assert len(rows) == 1, "the server was written twice"


def test_adding_a_server_again_does_not_destroy_what_the_person_configured(server, clean_registry):
    """The entry of the person is theirs: the catalogue does not overwrite it."""
    from ops_dashboard import db

    st, body = _install(server(), "postgres")
    assert st == 200, body.decode("utf-8", "replace")[:300]
    with db.db() as conn:
        conn.execute("UPDATE mcp_servers SET command = ? WHERE name = ?",
                     (json.dumps(["/my/own/postgres"]), "postgres"))
    st, body = _install(server(), "postgres")
    assert st == 200, body.decode("utf-8", "replace")[:300]
    row = db.get_mcp_server("postgres")
    assert row["command"] == ["/my/own/postgres"], "the configuration of the person was overwritten"


def test_an_id_that_is_not_in_the_catalogue_is_a_404(server):
    """An id of nowhere is a 404 of its own, not a failure of the server."""
    st, body = _install(server(), "northwind")
    assert st == 404, body.decode("utf-8", "replace")[:300]
    data = json.loads(body)
    assert data["ok"] is False
    assert "error" in data


def test_a_body_that_is_not_json_is_a_400(server):
    """A body that is broken is a 400 of its own."""
    st, body = _post(server(), INSTALL, b"{not json at all")
    assert st == 400, body.decode("utf-8", "replace")[:300]
    data = json.loads(body)
    assert data["ok"] is False


def test_a_body_without_an_id_is_a_400(server):
    """A body without the id of a server says nothing: it is a 400."""
    st, body = _post(server(), INSTALL, b"{}")
    assert st == 400, body.decode("utf-8", "replace")[:300]
    data = json.loads(body)
    assert data["ok"] is False


def test_the_secrets_of_an_installed_server_are_not_written(server, memory_keychain, clean_registry):
    """The key is typed by the person: the catalogue only says which one."""
    from ops_dashboard import db

    st, body = _install(server(), "mysql")
    assert st == 200, body.decode("utf-8", "replace")[:300]
    data = json.loads(body)
    assert data["needs_secrets"] == ["MYSQL_PASS"]
    assert memory_keychain.items == {}, "the install wrote something in the keychain"
    env = db.get_mcp_server("mysql")["env"]
    assert "MYSQL_PASS" in env["secret_vars"], "the person is not told which key is missing"
    assert "MYSQL_PASS" not in env["vars"], "the secret was written as a plain variable"


def test_a_server_that_is_hosted_is_installed_with_its_address(server, clean_registry):
    """The hosted servers are reached over HTTP: that is what is written."""
    from ops_dashboard import db

    st, body = _install(server(), "notion")
    assert st == 200, body.decode("utf-8", "replace")[:300]
    row = db.get_mcp_server("notion")
    assert row["transport"] == "http"
    assert row["url"] == "https://mcp.notion.com/mcp"


def test_the_catalogue_says_which_servers_are_already_installed(server, clean_registry):
    """The page draws an "Added" badge: it has to know what is there."""
    st, body, _ = _req(server(), API)
    assert st == 200
    entries = json.loads(body)["catalog"]
    assert all(entry["installed"] is False for entry in entries)
    st, body = _install(server(), "duckdb")
    assert st == 200, body.decode("utf-8", "replace")[:300]
    st, body, _ = _req(server(), API)
    entries = {entry["id"]: entry for entry in json.loads(body)["catalog"]}
    assert entries["duckdb"]["installed"] is True
    assert entries["postgres"]["installed"] is False


def test_the_route_of_the_install_is_registered():
    """The route is on the shared registry, with the rest of the group."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    assert ("POST", INSTALL) in set(router.registered())


def test_the_page_adds_a_server_with_one_click():
    """One click and the server is in the local configuration."""
    js = (WEB / "connectors.js").read_text(encoding="utf-8")
    assert "mcp-catalog-add" in js, "there is no add button"
    assert "/api/connectors/mcp-catalog/install" in js, "the page does not ask the API"
    assert "mcp_catalog_added" in js, "the page does not say that the server is there"
    assert "mcp_catalog_installed" in js, "the person is not told that the install worked"




# ── the 1-click uninstall (task #252) ──────────────────────────────────────

def test_one_click_takes_the_server_out_of_the_local_configuration(server, memory_keychain,
                                                                   clean_registry):
    """The other half of the one click: what was added is taken away."""
    from ops_dashboard import db

    st, body = _install(server(), "postgres")
    assert st == 200, body.decode("utf-8", "replace")[:300]
    assert db.get_mcp_server("postgres") is not None, "the server was not installed"

    st, body = _uninstall(server(), "postgres")
    assert st == 200, body.decode("utf-8", "replace")[:300]
    data = json.loads(body)
    assert data["ok"] is True
    assert data["id"] == "postgres"
    assert data["was_installed"] is True
    assert db.get_mcp_server("postgres") is None, "the server is still in the local configuration"


def test_the_server_that_was_taken_away_is_not_offered_as_installed(server, memory_keychain,
                                                                    clean_registry):
    """The page draws the "Added" badge from the API: after the removal the
    badge has to be gone."""
    st, body = _install(server(), "duckdb")
    assert st == 200, body.decode("utf-8", "replace")[:300]
    st, body = _uninstall(server(), "duckdb")
    assert st == 200, body.decode("utf-8", "replace")[:300]
    st, body, _ = _req(server(), API)
    entries = dict((entry["id"], entry) for entry in json.loads(body)["catalog"])
    assert entries["duckdb"]["installed"] is False


def test_removing_a_server_that_is_not_there_is_not_a_failure(server, memory_keychain):
    """The button can be pressed twice, and the page can be out of date:
    removing what is not there is not an error."""
    st, body = _uninstall(server(), "duckdb")
    assert st == 200, body.decode("utf-8", "replace")[:300]
    data = json.loads(body)
    assert data["ok"] is True
    assert data["id"] == "duckdb"
    assert data["was_installed"] is False


def test_removing_a_server_twice_is_removing_it_once(server, memory_keychain, clean_registry):
    """The uninstall is idempotent: the second click finds nothing there."""
    st, body = _install(server(), "duckdb")
    assert st == 200, body.decode("utf-8", "replace")[:300]
    st, body = _uninstall(server(), "duckdb")
    assert st == 200, body.decode("utf-8", "replace")[:300]
    st, body = _uninstall(server(), "duckdb")
    assert st == 200, body.decode("utf-8", "replace")[:300]
    assert json.loads(body)["was_installed"] is False


def test_uninstalling_an_id_that_is_not_in_the_catalogue_is_a_404(server):
    """An id of nowhere is a 404 of its own, not a failure of the server."""
    st, body = _uninstall(server(), "northwind")
    assert st == 404, body.decode("utf-8", "replace")[:300]
    data = json.loads(body)
    assert data["ok"] is False
    assert "error" in data


def test_a_broken_body_to_the_uninstall_is_a_400(server):
    """A body that is broken is a 400 of its own."""
    st, body = _post(server(), UNINSTALL, b"not json at all")
    assert st == 400, body.decode("utf-8", "replace")[:300]
    data = json.loads(body)
    assert data["ok"] is False


def test_a_body_without_an_id_to_the_uninstall_is_a_400(server):
    """A body without the id of a server says nothing: it is a 400."""
    st, body = _post(server(), UNINSTALL, json.dumps(dict()).encode())
    assert st == 400, body.decode("utf-8", "replace")[:300]
    data = json.loads(body)
    assert data["ok"] is False


def test_the_route_of_the_uninstall_is_registered():
    """The route is on the shared registry, with the rest of the group."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    assert ("POST", UNINSTALL) in set(router.registered())


def test_the_page_removes_a_server_with_one_click():
    """One click and the server is out of the local configuration."""
    js = (WEB / "connectors.js").read_text(encoding="utf-8")
    assert "mcp-catalog-remove" in js, "there is no remove button"
    assert "/api/connectors/mcp-catalog/uninstall" in js, "the page does not ask the API"
    assert "mcp_catalog_removed" in js, "the person is not told the removal worked"


def test_the_page_has_the_pill_of_the_installed_servers():
    """One click on the pill and the catalogue shows only what the person
    added to ConductLoop."""
    js = (WEB / "connectors.js").read_text(encoding="utf-8")
    assert "mcp_filter_installed" in js, "there is no pill of the installed ones"
    assert "mcp-catalog-filter-" in js, "the pills are not testable"
    block = js.split("function mcpCatalogMatches")[1].split("\n  }")[0]
    assert "installed" in block, "the pill does not filter"
    pills = js.split("function renderMcpCategoryPills")[1].split("\n  }")[0]
    assert "installed" in pills, "the pill is never drawn"

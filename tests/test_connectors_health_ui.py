"""The /connectors page opens with the health of the connections.

The page used to open with the catalogue of apps: a grid of tiles to scroll
through. That answers "what does this app do", but not the first question
anyone asks: *how am I doing?* — how many connectors are connected, how many
MCP servers are installed, how many integrations there are in all.

So the page opens with a strip that says those three numbers, and with one
button that syncs every connected connector, one after the other, saying how
far it has got.

These checks are the same kind as the other UI checks in this repo: the page
answers, the strip is really there, the two languages say the same things,
and the page stays under a strict policy (no inline code of any kind).
"""
from __future__ import annotations

import json
import re
import socket
import threading
import urllib.request
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"
HTML = WEB / "connectors.html"
JS = WEB / "connectors.js"
CSS = WEB / "connectors.css"

# The words of the strip and of the button, in both languages.
HEALTH_WORDS = (
    "health_connected",
    "health_connected_detail",
    "health_mcp",
    "health_mcp_detail",
    "health_total",
    "health_total_detail",
    "sync_all",
    "sync_all_none",
    "sync_all_not_syncable",
    "sync_all_running",
    "sync_all_done",
    "sync_all_partial",
)

# The three numbers of the strip, and the button that syncs everything.
STRIP_IDS = (
    "health-strip",
    "health-connected-count",
    "health-mcp-count",
    "health-total-count",
    "health-connected-detail",
    "health-mcp-detail",
    "health-total-detail",
    "sync-all",
    "sync-all-status",
)


# ── the page ────────────────────────────────────────────────────────────────

@pytest.fixture
def server(tmp_path, monkeypatch):
    """The app's own server, on 127.0.0.1. No network."""
    from ops_dashboard import connector_tokens as tokens
    from ops_dashboard import db

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "health.db")
    db.init_db()
    prev_b = tokens.use_backend(tokens.MemoryBackend())

    from ops_dashboard.server import DashboardHandler

    class _Quiet(DashboardHandler):
        def log_message(self, *_a):
            pass

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    srv = ThreadingHTTPServer(("127.0.0.1", port), _Quiet)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.shutdown()
        srv.server_close()
        tokens.use_backend(prev_b)


def _get(url: str):
    """(status, headers, body). The headers keep every policy the server
    sent: a browser enforces all of them, so all of them have to be strict."""
    with urllib.request.urlopen(url, timeout=10) as r:
        return r.status, r.headers, r.read()


def _html() -> str:
    return HTML.read_text(encoding="utf-8")


def _js() -> str:
    return JS.read_text(encoding="utf-8")


def _css() -> str:
    return CSS.read_text(encoding="utf-8")


# ── the page answers ────────────────────────────────────────────────────────

def test_the_connectors_page_answers(server):
    """The page the strip lives in is served, with the strip in it."""
    status, _headers, body = _get(server + "/connectors")
    assert status == 200
    for element in STRIP_IDS:
        assert ('id="' + element + '"').encode() in body, (
            "the strip has no " + element)


def test_the_strip_comes_before_the_catalogue(server):
    """The health of the connections is the first thing on the page: the
    numbers come before the tiles."""
    html = _html()
    assert html.index('id="health-strip"') < html.index('id="catalog-card"'), (
        "the strip has to come before the catalogue, or the page still opens "
        "with the tiles")


def test_the_strip_is_drawn_and_the_button_is_wired():
    """The numbers are filled by the page, not written in the markup, and the
    button listens to the click."""
    src = _js()
    assert "renderHealth" in src, "there is no renderer for the strip"
    for element in ("health-connected-count", "health-mcp-count", "health-total-count"):
        assert element in src, "the strip never fills " + element
    assert "syncAll" in src, "the button of the strip does nothing"
    assert "'click', syncAll" in src, "the button of the strip is not listened to"


def test_the_strip_is_styled():
    """A strip that is not styled is a paragraph: the numbers have to be
    laid out as a strip."""
    css = _css()
    assert ".health-strip" in css, "the strip has no style of its own"
    assert ".health-stat" in css, "the numbers are not laid out"


# ── the numbers of the strip ────────────────────────────────────────────────

def test_the_strip_counts_the_connected_ones():
    """The first number is how many connectors are connected — the native
    ones and the ones with a token."""
    src = _js()
    block = src.split("function healthCounts")[1].split("\n  function ")[0]
    assert "connected" in block, "the strip does not count the connected ones"
    assert "c.status === 'connected'" in block, "the strip does not look at the state"
    assert "c.auth === 'token'" in block, "the strip does not tell native from token"


def test_the_strip_counts_the_installed_mcp_servers():
    """The second number is how many MCP servers are installed: the ones in
    the local configuration."""
    src = _js()
    assert "mcpInstalled" in src, "the strip does not count the MCP servers"
    assert "health.servers.length" in src, (
        "the MCP servers are not counted from the local configuration")


def test_the_strip_counts_everything_there_is():
    """The third number is everything: the native connectors, the ones with a
    token and the MCP servers."""
    src = _js()
    block = src.split("function healthCounts")[1].split("\n  function ")[0]
    assert "total: native + token + mcpAvailable" in block, (
        "the total is not the sum of the native, the token and the MCP ones")


def test_the_api_answers_what_the_strip_counts(server):
    """The numbers come from the API: it has to offer the connectors, the MCP
    servers and the ones that can be synced."""
    status, _headers, body = _get(server + "/api/connectors")
    assert status == 200
    data = json.loads(body)
    assert "connectors" in data, "the API does not offer the connectors"

    status, _headers, body = _get(server + "/api/connectors/mcp")
    assert status == 200
    assert "servers" in json.loads(body), "the API does not offer the MCP servers"

    status, _headers, body = _get(server + "/api/connectors-sync")
    assert status == 200
    assert "connectors" in json.loads(body), (
        "the API does not say which connectors can be synced")


# ── the button ──────────────────────────────────────────────────────────────

def test_the_button_syncs_every_connected_connector():
    """One click, and every connected connector that can ingest into the
    vault is synced — one after the other, not all at once."""
    src = _js()
    block = src.split("function syncAll")[1].split("\n  function load()")[0]
    assert "/api/connectors-sync/" in block, "the button does not sync anything"
    assert "status === 'connected'" in block, (
        "the button syncs connectors that are not connected")
    assert "health.syncable" in block, (
        "the button syncs connectors that cannot ingest into the vault")
    # One after the other: the next sync starts when the previous one is done.
    assert "next()" in block, "the syncs do not follow each other"


def test_the_button_says_when_there_is_nothing_to_sync():
    """With nothing connected there is nothing to sync, and the page says so
    instead of pretending to work."""
    src = _js()
    block = src.split("function syncAll")[1].split("\n  function load()")[0]
    assert "sync_all_none" in block, (
        "the button says nothing when no connector is connected")
    assert "toast(" in block, "the button does not tell the person what happened"


def test_the_button_says_how_far_it_has_got():
    """The strip says how far the sync has got, and how it ended."""
    src = _js()
    block = src.split("function syncAll")[1].split("\n  function load()")[0]
    assert "sync_all_running" in block, "there is no progress in the strip"
    assert "sync_all_done" in block, "the strip does not say how it ended"
    assert "sync_all_partial" in block, "the strip does not say what failed"
    assert "sync-all-status" in src, "the progress is not written in the strip"


# ── the two languages ───────────────────────────────────────────────────────

def _words(path: Path) -> dict:
    """Every word of a dictionary, as dotted paths."""
    data = json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for key, value in data.items():
        if isinstance(value, dict):
            for sub, text in value.items():
                out[key + "." + sub] = text
        else:
            out[key] = value
    return out


def test_the_two_languages_define_the_same_words():
    """A word in one language and not in the other is a word nobody reads."""
    en = _words(I18N / "connectors.en.json")
    es = _words(I18N / "connectors.es.json")
    only_en = sorted(set(en) - set(es))
    only_es = sorted(set(es) - set(en))
    assert not only_en and not only_es, (
        "only in English: " + str(only_en) + "; only in Spanish: " + str(only_es))


def test_the_two_languages_fill_the_same_placeholders():
    """A word that fills {0} in one language and not in the other shows the
    placeholder itself on the screen."""
    en = _words(I18N / "connectors.en.json")
    es = _words(I18N / "connectors.es.json")
    slot = re.compile(r"\{(\w+)\}")
    for key in sorted(set(en) & set(es)):
        assert set(slot.findall(en[key])) == set(slot.findall(es[key])), key


def test_the_words_of_the_strip_are_written_in_both_languages():
    """The strip and its button are words of the app, in both languages."""
    en = _words(I18N / "connectors.en.json")
    es = _words(I18N / "connectors.es.json")
    for key in HEALTH_WORDS:
        full = "connectors." + key
        assert full in en, "missing in English: " + key
        assert full in es, "missing in Spanish: " + key
        assert en[full].strip(), "empty in English: " + key
        assert es[full].strip(), "empty in Spanish: " + key


def test_the_page_carries_the_same_words_as_a_fallback():
    """The page keeps a copy of its words for when the dictionary has not
    arrived: the copy has to speak both languages too."""
    src = _js()
    for key in HEALTH_WORDS:
        assert src.count(key + ":") == 2, key + " is not written in both languages"


# ── the strict policy ───────────────────────────────────────────────────────

def test_the_page_answers_under_a_strict_policy(server):
    """The page carries no inline code, so the policy can stay strict.

    A policy with 'unsafe-inline' in it would let any injected markup run;
    the page does not need it, so it must not have it.
    """
    status, headers, _body = _get(server + "/connectors")
    assert status == 200
    policies = headers.get_all("Content-Security-Policy") if hasattr(headers, "get_all") else []
    policies = list(policies or [])
    strict = ("default-src 'self'", "script-src 'self'", "object-src 'none'",
              "frame-ancestors 'none'", "form-action 'none'", "base-uri 'none'")
    assert policies, "the page is served without a policy"
    assert any(all(d in csp for d in strict) for csp in policies), policies
    assert not any("unsafe-inline" in csp or "unsafe-eval" in csp for csp in policies), policies


def test_the_page_carries_no_inline_code():
    """No inline script block, no inline event handler, in the markup."""
    class _Scan(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.inline_scripts = 0
            self.handlers: list[str] = []

        def handle_starttag(self, tag, attrs):
            a = dict((k.lower(), v or "") for k, v in attrs)
            if tag == "script" and "src" not in a:
                kinds = ("application/json", "application/ld+json", "importmap")
                if a.get("type", "").lower() not in kinds:
                    self.inline_scripts += 1
            for name in a:
                if re.match(r"^on[a-z]+$", name, re.IGNORECASE):
                    self.handlers.append(name)

        def handle_startendtag(self, tag, attrs):
            self.handle_starttag(tag, attrs)

    scan = _Scan()
    scan.feed(HTML.read_text(encoding="utf-8"))
    assert scan.inline_scripts == 0, "the page carries an inline script block"
    assert not scan.handlers, "the page carries inline handlers: " + str(scan.handlers)


def test_the_script_builds_no_inline_handler_either():
    """The markup the page builds may not carry an inline handler: under a
    strict policy the browser would simply refuse to run it."""
    broken = []
    for script in sorted(WEB.glob("*.js")):
        code = re.sub(r"^[ \t]*//.*$", "", script.read_text(encoding="utf-8"), flags=re.M)
        for match in re.finditer(r"\son([a-z]{3,})\s*=\s*[\"']", code, re.IGNORECASE):
            broken.append(script.name + ": on" + match.group(1) + "=")
        for match in re.finditer(r"setAttribute\(\s*[\"']on[a-z]+[\"']", code, re.IGNORECASE):
            broken.append(script.name + ": " + match.group(0))
    assert not broken, broken


def test_the_policy_of_the_page_is_the_strict_one():
    """The policy of the page is written down, and it allows no inline code."""
    from ops_dashboard.routes_connectors import PAGE_CSP

    assert "script-src 'self'" in PAGE_CSP
    assert "'unsafe-inline'" not in PAGE_CSP
    assert "'unsafe-eval'" not in PAGE_CSP
    assert "object-src 'none'" in PAGE_CSP
    assert "base-uri 'none'" in PAGE_CSP

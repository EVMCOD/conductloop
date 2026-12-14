"""The catalogue of /connectors has to be findable, not readable.

There are more than twenty connectors now (native OAuth ones and token ones),
and the catalogue is a grid of tiles: one per app. Reading twenty-six tiles
to find the one you want is not how anybody works.

So the catalogue got what a catalogue needs:

* a search box that filters the tiles as you type, by name, by slug and by
  description (both languages, so "facturación" finds it in Spanish and
  "payments" finds it in English),
* pills that narrow it down to what is connected or what is available,
* a chip that says how the catalogue stands: how many connected, how many
  available.

These are the checks that keep it true: the page answers, the connectors are
really registered, the two languages say the same things, and the page stays
under a strict policy (no inline code of any kind).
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

# The token connectors that landed one after the other. Each one of them is a
# tile of the catalogue: if one is not registered, the user does not see it.
NEW_TOKEN_CONNECTORS = (
    "stripe", "hubspot", "jira", "airtable", "trello", "gitlab", "sentry",
    "posthog", "asana", "clickup", "pipedrive", "intercom", "shopify",
    "zendesk", "figma", "confluence", "vercel", "cloudflare", "supabase",
    "monday", "plausible", "calendly", "typeform", "resend", "webflow", "coda",
    "dropbox", "mailchimp", "bitbucket", "pagerduty", "netlify", "digitalocean",
    "render", "flyio", "railway", "datadog", "freshdesk", "lemonsqueezy",
    "gumroad", "kit", "beehiiv", "ghost", "raindrop", "circleci", "toggl",
    "clockify",
    "harvest",
    "shortcut",
    "buildkite",
    "calcom",
    "paddle",
    "sendgrid",
    "brevo",
    "postmark",
    "helpscout",
    "betterstack",
    "miro",
    "vimeo",
    "launchdarkly",
    "discord",
    "statuspage",
    "checkly",
    "wistia",
    "customerio",
    "honeycomb",
    "productboard",
    "front",
    "attio",
    "plane",
    "loops",
    "dub",
    "turso",
    "neon",
    "tinybird",
)

# The words the new controls need, in both languages.
CATALOG_WORDS = (
    "catalog_filters_label",
    "catalog_categories_label",
    "catalog_filter_all",
    "catalog_filter_connected",
    "catalog_filter_available",
    "catalog_count",
)


# ── the page ────────────────────────────────────────────────────────────────

@pytest.fixture
def server(tmp_path, monkeypatch):
    """The app's own server, on 127.0.0.1. No network."""
    from ops_dashboard import connector_tokens as tokens
    from ops_dashboard import db

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "catalog.db")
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


def test_the_connectors_page_answers(server):
    """The page the catalogue lives in is served, with the catalogue in it."""
    status, _headers, body = _get(server + "/connectors")
    assert status == 200
    assert b'id="catalog-list"' in body
    assert b'id="catalog-search"' in body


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


# ── the connectors are really there ─────────────────────────────────────────

def test_the_new_token_connectors_are_registered():
    """Every connector that was added is a tile of the catalogue.

    A connector that does not register is a connector the user never sees:
    the page draws the tiles from the registry, so a missing registration is
    a missing app.
    """
    from ops_dashboard import connector_registry as registry
    from ops_dashboard import connectors_token

    connectors_token.load_all()
    specs = dict((s.id, s) for s in registry.all_specs())
    missing = [c for c in NEW_TOKEN_CONNECTORS if c not in specs]
    assert not missing, "not registered: " + str(missing)
    wrong = [c for c in NEW_TOKEN_CONNECTORS if specs[c].auth != "token"]
    assert not wrong, "not token connectors: " + str(wrong)


def test_the_api_offers_every_new_connector(server):
    """The tiles are drawn from what the API answers: the API has to offer
    them all."""
    status, _headers, body = _get(server + "/api/connectors")
    assert status == 200
    data = json.loads(body)
    listed = dict((c["id"], c) for c in data.get("connectors", []))
    missing = [c for c in NEW_TOKEN_CONNECTORS if c not in listed]
    assert not missing, "not in /api/connectors: " + str(missing)
    for cid in NEW_TOKEN_CONNECTORS:
        card = listed[cid]
        assert card.get("description"), cid + " has no description to search"
        assert card.get("category"), cid + " has no category to group it"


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


def test_the_new_words_are_written_in_both_languages():
    """The pills and the chip are words of the app, in both languages."""
    en = _words(I18N / "connectors.en.json")
    es = _words(I18N / "connectors.es.json")
    for key in CATALOG_WORDS:
        full = "connectors." + key
        assert full in en, "missing in English: " + key
        assert full in es, "missing in Spanish: " + key
        assert en[full].strip(), "empty in English: " + key
        assert es[full].strip(), "empty in Spanish: " + key


def test_the_page_carries_the_same_words_as_a_fallback():
    """The page keeps a copy of its words for when the dictionary has not
    arrived: the copy has to speak both languages too."""
    src = JS.read_text(encoding="utf-8")
    for key in CATALOG_WORDS:
        assert src.count(key + ":") == 2, key + " is not written in both languages"


# ── the controls themselves ─────────────────────────────────────────────────

def test_the_search_looks_at_the_name_the_slug_and_the_description():
    """The search is over what identifies the app: its name, the slug the API
    answers with, and what it does."""
    src = JS.read_text(encoding="utf-8")
    block = src.split("function catalogText")[1].split("\n  function ")[0]
    assert "c.name" in block
    assert "c.id" in block, "the search does not look at the slug"
    assert "c.description" in block, "the search does not look at the description"
    assert "c.description_es" in block, "the search does not look at the Spanish description"


def test_the_search_filters_as_you_type():
    """Every keystroke redraws the catalogue."""
    src = JS.read_text(encoding="utf-8")
    assert "'input'" in src, "the search box is not listened to"
    assert "catalogMatchesText" in src, "the search does not filter the tiles"


def test_the_pills_are_there_and_they_filter():
    """Three pills: all, connected, available."""
    html = HTML.read_text(encoding="utf-8")
    assert 'id="catalog-filters"' in html
    for kind in ("all", "connected", "available"):
        assert 'data-filter="' + kind + '"' in html, "there is no pill for " + kind
    src = JS.read_text(encoding="utf-8")
    assert "catalogMatchesStatus" in src, "the pills do not filter anything"
    assert "catalogFilter" in src, "the pressed pill is never remembered"


def test_the_chip_counts_what_is_connected_and_what_is_available():
    """The chip says how the catalogue stands, and it says it live."""
    html = HTML.read_text(encoding="utf-8")
    assert 'id="catalog-count"' in html, "there is no chip to count with"
    src = JS.read_text(encoding="utf-8")
    assert "catalogCounts" in src, "the chip is never filled"
    block = src.split("function catalogCounts")[1].split("\n  function ")[0]
    assert "connected" in block, "the chip does not count the connected ones"
    assert "catalog_count" in block, "the chip does not use the translated word"


def test_the_catalogue_is_still_the_first_thing_on_the_page():
    """The controls are an addition, not a replacement: the catalogue still
    comes before the connection settings."""
    html = HTML.read_text(encoding="utf-8")
    assert html.index('id="catalog-card"') < html.index('id="connectors-card"')
    assert "<details" in html, "the settings are not behind a disclosure anymore"


def test_the_category_pills_are_drawn_from_the_connectors():
    """A pill for a section nobody uses is a pill that always shows nothing,
    so the sections are read from the connectors themselves."""
    html = HTML.read_text(encoding="utf-8")
    assert 'id="catalog-categories"' in html, "there is nowhere to draw the sections"
    src = JS.read_text(encoding="utf-8")
    assert "renderCategoryPills" in src, "the section pills are never drawn"
    assert "catalogMatchesCategory" in src, "the section pills do not filter"
    block = src.split("function catalogSections")[1].split("\n  function ")[0]
    assert "catalogItems" in block, "the sections are not read from the connectors"


def test_the_sections_are_the_ones_the_page_groups_by():
    """A pill that filters by a section the tiles are not grouped by would
    show nothing at all."""
    src = JS.read_text(encoding="utf-8")
    block = src.split("var CATALOG_SECTIONS = ")[1].split("\n")[0]
    for key in ("productivity", "work", "reading", "other"):
        assert key in block, "the section " + key + " is not one of the sections"

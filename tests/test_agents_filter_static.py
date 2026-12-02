"""Static checks for the quick filter of the agents page: the summary bar,
the status pills, the search box and the empty state (task #68).

The page never asks the server to filter: the agents are already loaded and
the pills and the search box only narrow what is on the page. These checks
read the files (HTML, JS, CSS and the two dictionaries), so they run in CI
without a browser; the last ones run the filtering logic itself in node
with made-up agents.

The samples use made-up names on purpose ("Weekly Brief Bot", "Nightly
Watch"): no real path and no name of anybody.
"""
from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "ops_dashboard" / "web"
HTML = (WEB / "agents.html").read_text(encoding="utf-8")
JS = (WEB / "agents.js").read_text(encoding="utf-8")
CSS = (WEB / "agents.css").read_text(encoding="utf-8")
NODE = shutil.which("node")

# The pills of the page, in the order they are shown.
PILLS = ("all", "active", "inactive")
# The counters of the summary bar.
STATS = ("total", "active", "inactive")
# The words of the filter, in both languages.
KEYS = ("stat_total", "stat_active", "stat_inactive",
        "filter_all", "filter_active", "filter_inactive", "filter_label",
        "search_ph", "search_label", "no_match", "reset_filters")


# ── helpers ────────────────────────────────────────────────────────────────

def _html_block(pattern: str) -> str:
    """A piece of the page (the block of the filters, ...)."""
    m = re.search(pattern, HTML, re.S)
    assert m, pattern
    return m.group(0)


def _js_const(name: str) -> str:
    """The source of a `const NAME = ...;` of the script."""
    m = re.search(rf"const\s+{name}\s*=\s*.*?;", JS, re.S)
    assert m, name
    return m.group(0)


def _js_function(name: str) -> str:
    """The source of one function of the script, braces balanced."""
    m = re.search(rf"function\s+{name}\s*\(", JS)
    assert m, name
    start = JS.index("{", m.end())
    depth = 0
    for i in range(start, len(JS)):
        if JS[i] == "{":
            depth += 1
        elif JS[i] == "}":
            depth -= 1
            if depth == 0:
                return JS[m.start():i + 1]
    raise AssertionError("unbalanced function: " + name)


def _js_handler(marker: str) -> str:
    """The source of the callback of an addEventListener."""
    i = JS.index(marker)
    return JS[i:JS.index("});", i)]


def _dictionary(lang: str) -> dict[str, str]:
    """The words of the page in one language (i18n/agents.<lang>.json)."""
    raw = (WEB / "i18n" / f"agents.{lang}.json").read_text(encoding="utf-8")
    return json.loads(raw)["agents"]


def _node(code: str) -> str:
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout


# Three made-up agents: one of them is paused, the other two work.
AGENTS = [
    dict(id=1, name="Weekly Brief Bot", role="agent", status="active",
         model="minimax:minimax-m2", capabilities="search the vault, summarize"),
    dict(id=2, name="Nightly Watch", role="analyst", status="paused",
         model="ollama:llama3.2", capabilities="watch the logs"),
    dict(id=3, name="Invoice Robot", role="finance", status="active",
         model="anthropic:claude-sonnet", capabilities="read the invoices"),
]


def _visible(pill: str = "all", query: str = "",
             agents_list: list[dict] | None = None) -> list[str]:
    """What the page would show: the real functions of agents.js run here.

    The page is not faked: the source of the script is what filters.
    """
    state = json.dumps(AGENTS if agents_list is None else agents_list)
    code = "\n".join([
        "var agents = " + state + ";",
        _js_const("FILTERS"),
        _js_const("FILTER"),
        "FILTER.pill = " + json.dumps(pill) + ";",
        "FILTER.query = " + json.dumps(query) + ";",
        _js_function("isActive"),
        _js_function("providerOf"),
        _js_function("agentMatches"),
        _js_function("visibleAgents"),
        "console.log(JSON.stringify(visibleAgents().map(function (a) { return a.name; })));",
    ])
    return json.loads(_node(code))


# ── the summary bar ────────────────────────────────────────────────────────

def test_the_summary_bar_is_in_the_page():
    assert 'id="agent-summary"' in HTML
    assert 'class="summary-bar"' in HTML


def test_the_summary_bar_counts_the_agents_the_active_ones_and_the_others():
    for stat in STATS:
        assert f'data-stat="{stat}"' in HTML
        assert f'id="stat-{stat}"' in HTML


def test_the_counters_have_their_words_in_both_languages():
    for key in ("stat_total", "stat_active", "stat_inactive"):
        assert f'data-i18n="agents.{key}"' in HTML


def test_the_script_writes_the_three_counters():
    body = _js_function("renderSummary")
    for stat in STATS:
        assert f"stat-{stat}" in body


def test_the_counters_describe_every_agent_and_not_only_the_visible_ones():
    body = _js_function("countAgents")
    assert "agents.length" in body
    assert "visibleAgents" not in body, "the counters are the summary of the page, not of the filter"


def test_the_counters_are_refreshed_with_the_list():
    assert "renderSummary();" in _js_function("renderList")


# ── the pills of the page ──────────────────────────────────────────────────

def test_the_three_pills_are_in_the_page():
    block = _html_block(r'<div class="filters" id="agent-filters".*?</div>')
    for pill in PILLS:
        assert f'data-filter="{pill}"' in block
    assert 'role="group"' in block
    assert 'data-i18n-label="agents.filter_label"' in block


def test_only_the_all_pill_starts_chosen():
    block = _html_block(r'<div class="filters" id="agent-filters".*?</div>')
    for pill in PILLS:
        m = re.search(rf'<button[^>]*data-filter="{pill}"[^>]*>', block)
        assert m, pill
        pressed = "true" if pill == "all" else "false"
        assert f'aria-pressed="{pressed}"' in m.group(0)


def test_the_pills_of_the_page_are_the_ones_the_script_knows():
    assert re.findall(r"'([a-z]+)'", _js_const("FILTERS")) == list(PILLS)
    assert re.findall(r'data-filter="([a-z]+)"', HTML) == list(PILLS)


def test_the_chosen_pill_says_so_for_the_screen_readers():
    assert "getAttribute('data-filter') === FILTER.pill" in JS
    assert "setAttribute('aria-pressed'" in JS


def test_clicking_a_pill_filters_the_list_that_is_already_loaded():
    handler = _js_handler("document.getElementById('agent-filters').addEventListener('click'")
    assert "FILTER.pill = pill;" in handler
    assert "renderList();" in handler
    assert "FILTERS.indexOf(pill)" in handler, "only a pill we know filters"
    assert "fetch(" not in handler, "the pills narrow the list that is already loaded"


def test_an_agent_is_active_when_its_status_says_so():
    body = _js_function("isActive")
    assert "status" in body
    assert "active" in body


# ── the quick search ───────────────────────────────────────────────────────

def test_the_search_field_is_next_to_the_pills():
    block = _html_block(r'<div class="filters" id="agent-filters".*?</div>')
    assert 'id="agent-search"' in block
    assert 'type="search"' in block
    assert 'class="agent-search"' in block


def test_the_search_field_is_discreet_and_styled_with_a_class():
    assert ".agent-search" in CSS
    assert 'class="agent-search"' in HTML
    assert not re.search(r"\sstyle\s*=", HTML, re.I), "CSP style-src 'self': no inline style"


def test_the_search_field_has_its_words_in_both_languages():
    assert 'data-i18n-ph="agents.search_ph"' in HTML
    assert 'data-i18n-label="agents.search_label"' in HTML


def test_the_search_looks_at_the_name_the_role_the_provider_the_model_and_the_description():
    body = _js_function("agentMatches")
    for field in ("a.name", "a.role", "a.model", "a.capabilities"):
        assert field in body
    assert "providerOf(a)" in body, "the provider of the agent is searched too"


def test_the_provider_is_the_first_part_of_the_model():
    body = _js_function("providerOf")
    assert "indexOf(':')" in body
    assert "slice(0, i)" in body


def test_the_search_answers_as_the_person_types():
    handler = _js_handler("document.getElementById('agent-search').addEventListener('input'")
    assert "FILTER.query = ev.target.value;" in handler
    assert "renderList();" in handler


def test_the_search_asks_the_server_for_nothing():
    handler = _js_handler("document.getElementById('agent-search').addEventListener('input'")
    assert "fetch(" not in handler and "api(" not in handler


def test_the_search_and_the_pill_are_combined_in_the_code():
    body = _js_function("visibleAgents")
    assert "FILTER.pill" in body
    assert "agentMatches(a, q)" in body


def test_escape_empties_the_search():
    handler = _js_handler("document.getElementById('agent-search').addEventListener('keydown'")
    assert "ev.key !== 'Escape'" in handler
    assert "FILTER.query = '';" in handler


# ── the empty state and the way back ───────────────────────────────────────

def test_the_page_says_when_the_filter_finds_nothing():
    assert 'id="no-match"' in HTML
    assert 'data-i18n="agents.no_match"' in HTML
    # The page writes the sentence itself (i18n.js does the translation);
    # the script only shows and hides it.
    assert "getElementById('no-match')" in JS


def test_the_empty_state_appears_only_when_there_are_agents_and_none_matches():
    body = _js_function("renderList")
    assert "empty.hidden = !(agents.length && !list.length);" in body


def test_the_empty_state_has_a_way_back():
    assert 'id="reset-filters"' in HTML
    assert 'data-i18n="agents.reset_filters"' in HTML
    handler = _js_handler("document.getElementById('reset-filters').addEventListener('click'")
    assert "FILTER.pill = 'all';" in handler
    assert "FILTER.query = '';" in handler
    assert "renderList();" in handler


def test_the_empty_state_is_styled_with_a_class():
    assert ".empty" in CSS
    assert 'class="empty"' in HTML


# ── the words of both languages ────────────────────────────────────────────

def test_the_words_of_the_filter_are_in_both_languages():
    en, es = _dictionary("en"), _dictionary("es")
    assert list(en) == list(es), "same keys, same order"
    for key in KEYS:
        assert en.get(key), key
        assert es.get(key), key


def test_the_filter_says_something_different_in_each_language():
    en, es = _dictionary("en"), _dictionary("es")
    for key in ("filter_all", "filter_active", "filter_inactive", "search_ph", "search_label"):
        assert en[key] != es[key], key


def test_every_word_of_the_page_is_in_the_dictionary():
    en, es = _dictionary("en"), _dictionary("es")
    keys = set(re.findall(r'data-i18n(?:-ph|-label)?="agents\.([a-z_]+)"', HTML))
    assert keys
    for key in keys:
        assert en.get(key), key
        assert es.get(key), key


# ── the CSP: no inline anything ────────────────────────────────────────────

def test_the_page_has_no_inline_code():
    """The strict policy of /agents (script-src 'self', style-src 'self')
    allows no inline script, no inline style and no event handler."""
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", HTML)
    assert not re.search(r"<style\b", HTML, re.I)
    assert not re.search(r"\son[a-z]+\s*=", HTML, re.I)
    assert not re.search(r"\sstyle\s*=", HTML, re.I)


def test_the_page_loads_its_script_and_its_stylesheet():
    assert 'src="/agents.js"' in HTML
    assert 'href="/agents.css"' in HTML


def test_the_script_writes_no_inline_style_and_no_handler():
    assert not re.search(r"setAttribute\(\s*['\"](?:style|on[a-z]+)['\"]", JS)


def test_the_styles_of_the_new_parts_are_in_the_stylesheet():
    for rule in (".summary-bar", ".stat-value", ".filters", ".filter", ".agent-search", ".empty"):
        assert rule in CSS


@pytest.fixture()
def server(tmp_path, monkeypatch):
    dbp = tmp_path / "s.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    from ops_dashboard import db
    monkeypatch.setattr(db, "DB_PATH", dbp)
    db.init_db()
    from ops_dashboard.server import DashboardHandler

    class Quiet(DashboardHandler):
        def log_message(self, *a):
            pass
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    srv = ThreadingHTTPServer(("127.0.0.1", port), Quiet)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    srv.shutdown()
    srv.server_close()


def _get(url: str):
    with urllib.request.urlopen(url, timeout=10) as r:
        return r.status, r.headers, r.read()


def test_the_page_is_served_with_the_strict_policy(server):
    status, headers, body = _get(server + "/agents")
    assert status == 200
    csp = headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "style-src 'self'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert b'id="agent-search"' in body
    assert b'data-filter="inactive"' in body


def test_the_script_and_the_stylesheet_are_served(server):
    status, headers, body = _get(server + "/agents.js")
    assert status == 200 and body
    status, headers, body = _get(server + "/agents.css")
    assert status == 200 and body


# ── what the filter really does ───────────────────────────────────────────

@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_without_a_filter_every_agent_is_shown():
    assert _visible() == [a["name"] for a in AGENTS]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_active_pill_leaves_the_agents_that_work():
    assert _visible("active") == ["Weekly Brief Bot", "Invoice Robot"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_inactive_pill_leaves_the_agents_that_do_not():
    assert _visible("inactive") == ["Nightly Watch"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_finds_an_agent_by_its_name():
    assert _visible("all", "nightly") == ["Nightly Watch"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_finds_an_agent_by_its_role():
    assert _visible("all", "finance") == ["Invoice Robot"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_finds_an_agent_by_its_provider():
    # The model of the agent is written "provider:model".
    assert _visible("all", "anthropic") == ["Invoice Robot"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_finds_an_agent_by_its_model():
    assert _visible("all", "claude") == ["Invoice Robot"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_finds_an_agent_by_its_description():
    assert _visible("all", "summarize") == ["Weekly Brief Bot"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_does_not_care_about_the_case():
    assert _visible("all", "Nightly") == ["Nightly Watch"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_search_that_matches_nothing_shows_nothing():
    assert _visible("all", "zzz") == []


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_and_the_pill_both_have_to_match():
    assert _visible("active", "finance") == ["Invoice Robot"]
    assert _visible("inactive", "finance") == []
    assert _visible("active", "nightly") == []
    assert _visible("inactive", "nightly") == ["Nightly Watch"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_counters_count_the_active_and_the_inactive_agents():
    counts = _js_function("countAgents")
    assert "active" in counts and "inactive" in counts
    assert "total: agents.length" in counts


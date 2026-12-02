"""Static checks for the filters of the sessions page: the counters, the
status pills and the quick search (task #61).

The page never asks the server to filter: the sessions are already loaded
and the pills and the search box only narrow that list. These checks read
the files (HTML, JS, CSS and the two dictionaries), so they run in CI
without a browser; the last ones run the filtering logic itself in node
with made-up sessions.

The samples use made-up names on purpose ("alex", "northwind"): no real
path and no name of anybody.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from test_sessions_ui_static import _get, server  # noqa: F401  (the local server fixture)

WEB = Path(__file__).resolve().parent.parent / "ops_dashboard" / "web"
HTML = (WEB / "sessions.html").read_text(encoding="utf-8")
JS = (WEB / "sessions.js").read_text(encoding="utf-8")
CSS = (WEB / "sessions.css").read_text(encoding="utf-8")
NODE = shutil.which("node")

# The pills of the page, in the order they are shown.
PILLS = ("all", "active", "waiting", "closed")
# The three groups the counters count: a session is in exactly one of them.
GROUPS = ("active", "waiting", "closed")


# ── helpers ────────────────────────────────────────────────────────────────

def _html_block(pattern: str) -> str:
    """A piece of the page (the block of the filters, ...)."""
    m = re.search(pattern, HTML, re.S)
    assert m, pattern
    return m.group(0)


def _js_var(name: str) -> str:
    """The source of a `var NAME = [...];` of the script."""
    m = re.search(rf"var\s+{name}\s*=\s*\[[^\]]*\];", JS)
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


def _js_dict(lang: str) -> dict[str, str]:
    """The copy the page keeps for itself (the words of one language)."""
    m = re.search(rf"\n    {lang}: \{{(.*?)\n    \}}", JS, re.S)
    assert m, lang
    return dict(re.findall(r"([a-z_]+):\s*'((?:[^'\\]|\\.)*)'", m.group(1)))


def _dictionary(lang: str) -> dict[str, str]:
    """The words of the page in one language (i18n/sessions.<lang>.json)."""
    raw = (WEB / "i18n" / f"sessions.{lang}.json").read_text(encoding="utf-8")
    return json.loads(raw)["sessions"]


def _node(code: str) -> str:
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout


def _session(sid: int, name: str, branch: str, model: str, status: str) -> dict:
    """One made-up session (the fields the page filters and counts on)."""
    return dict(id=sid, name=name, branch=branch, model=model, status=status)


def _visible(sessions: list[dict], filter_: str, query: str) -> list[str]:
    """The names of the sessions the page would show, newest first.

    The real functions of sessions.js run here: the page is not faked.
    """
    state = json.dumps(dict(sessions=sessions, filter=filter_, query=query))
    code = "\n".join([
        "var S = " + state + ";",
        _js_var("CLOSED_STATUSES"), _js_var("RESUMABLE"),
        _js_function("groupOf"), _js_function("matchesQuery"), _js_function("visibleSessions"),
        "console.log(JSON.stringify(visibleSessions().map(function (s) { return s.name; })));",
    ])
    return json.loads(_node(code))


def _groups(sessions: list[dict]) -> tuple[dict, list[str]]:
    """The counters of the page and the group of every session."""
    code = "\n".join([
        "var S = " + json.dumps(dict(sessions=sessions)) + ";",
        _js_var("CLOSED_STATUSES"), _js_var("RESUMABLE"),
        _js_function("groupOf"), _js_function("countGroups"),
        "console.log(JSON.stringify({counts: countGroups(), groups: S.sessions.map(groupOf)}));",
    ])
    out = json.loads(_node(code))
    return out["counts"], out["groups"]


# Three made-up sessions: one running, one waiting for the person, one closed.
SAMPLES = [
    _session(41, "alex", "feature/alex", "claude-opus", "running"),
    _session(42, "northwind", "feature/northwind", "gpt-4o", "paused"),
    _session(43, "beta", "release/1.0", "claude-opus", "closed"),
]
STATUSES = re.findall(r"'([a-z_]+)'", re.search(r"var SESSION_STATUSES = \[(.*?)\];", JS, re.S).group(1))


# ── the counters ───────────────────────────────────────────────────────────

def test_the_page_shows_the_four_counters():
    for stat in ("active", "waiting", "closed", "total"):
        assert f'id="stat-{stat}"' in HTML
        assert f'data-stat="{stat}"' in HTML
        assert f'data-i18n="sessions.stat_{stat}"' in HTML


def test_the_counters_are_written_from_the_sessions_that_are_loaded():
    for stat in ("active", "waiting", "closed", "total"):
        assert f"$('stat-{stat}').textContent" in JS
    assert "function countGroups()" in JS
    assert "renderSummary();" in JS, "the counters are refreshed with the list"


def test_every_status_lands_in_exactly_one_group():
    """Three groups cover every status: the counters always add up."""
    closed = re.findall(r"'([a-z_]+)'", _js_var("CLOSED_STATUSES"))
    waiting = re.findall(r"'([a-z_]+)'", _js_var("RESUMABLE"))
    assert set(closed) <= set(STATUSES)
    assert set(waiting) <= set(STATUSES)
    assert not set(closed) & set(waiting), "a session cannot be closed and waiting at the same time"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_three_counters_add_up_to_the_total():
    sessions = [_session(i + 1, f"s{i + 1}", f"b/{i}", "m", st) for i, st in enumerate(STATUSES)]
    counts, groups = _groups(sessions)
    assert counts["total"] == len(sessions)
    assert counts["active"] + counts["waiting"] + counts["closed"] == counts["total"]
    assert len(groups) == len(sessions)
    assert set(groups) <= set(GROUPS)


# ── the status pills ───────────────────────────────────────────────────────

def test_the_four_pills_are_in_the_page():
    block = _html_block(r'<div class="filters" id="session-filters".*?</div>')
    for pill in PILLS:
        assert f'data-filter="{pill}"' in block
    assert 'role="group"' in block
    assert 'data-i18n-label="sessions.filter_label"' in block


def test_only_the_all_pill_starts_chosen():
    block = _html_block(r'<div class="filters" id="session-filters".*?</div>')
    for pill in PILLS:
        m = re.search(rf'<button[^>]*data-filter="{pill}"[^>]*>', block)
        assert m, pill
        pressed = "true" if pill == "all" else "false"
        assert f'aria-pressed="{pressed}"' in m.group(0)


def test_the_pills_of_the_page_are_the_ones_the_script_knows():
    assert re.findall(r"'([a-z]+)'", _js_var("FILTERS")) == list(PILLS)
    assert re.findall(r'data-filter="([a-z]+)"', HTML) == list(PILLS)


def test_the_chosen_pill_says_so_for_the_screen_readers():
    assert "btn.dataset.filter === S.filter" in JS
    assert "btn.setAttribute('aria-pressed'" in JS


def test_clicking_a_pill_filters_the_list_that_is_already_loaded():
    handler = _js_handler("$('session-filters').addEventListener('click'")
    assert "S.filter = btn.dataset.filter;" in handler
    assert "renderSessions();" in handler
    assert "FILTERS.indexOf(btn.dataset.filter)" in handler, "only a pill we know filters"
    assert "api(" not in handler, "the pills narrow the list that is already loaded"


# ── the quick search ───────────────────────────────────────────────────────

def test_the_search_field_is_next_to_the_pills():
    block = _html_block(r'<div class="filters" id="session-filters".*?</div>')
    assert 'id="session-search"' in block
    assert 'type="search"' in block
    assert 'class="session-search"' in block


def test_the_search_field_is_discreet_and_styled_with_a_class():
    assert ".session-search" in CSS
    assert 'class="session-search"' in HTML
    assert not re.search(r"\sstyle\s*=", HTML, re.I), "CSP style-src 'self': no inline style"


def test_the_search_field_has_its_words_in_both_languages():
    assert 'data-i18n-ph="sessions.search_ph"' in HTML
    assert 'data-i18n-label="sessions.search_label"' in HTML


def test_the_search_looks_at_the_name_the_branch_the_model_and_the_id():
    body = _js_function("matchesQuery")
    for field in ("s.name", "s.branch", "s.model", "s.id"):
        assert field in body


def test_the_search_answers_as_the_person_types():
    handler = _js_handler("$('session-search').addEventListener('input'")
    assert "S.query = $('session-search').value;" in handler
    assert "renderSessions();" in handler


def test_the_search_asks_the_server_for_nothing():
    handler = _js_handler("$('session-search').addEventListener('input'")
    assert "api(" not in handler and "fetch(" not in handler


def test_the_search_and_the_pill_are_combined_in_the_code():
    body = _js_function("visibleSessions")
    assert "groupOf(s) === S.filter" in body
    assert "matchesQuery(s, q)" in body


def test_the_page_says_when_a_search_finds_nothing():
    assert "t('no_sessions_search')" in JS
    assert "t('no_sessions_filtered')" in JS
    assert "t('no_sessions')" in JS


# ── the words of both languages ────────────────────────────────────────────

def test_the_words_of_the_filters_are_in_both_languages():
    en, es = _dictionary("en"), _dictionary("es")
    assert list(en) == list(es), "same keys, same order"
    for key in ("stat_active", "stat_waiting", "stat_closed", "stat_total",
                "filter_all", "filter_active", "filter_waiting", "filter_closed",
                "filter_label", "no_sessions_filtered",
                "search_ph", "search_label", "no_sessions_search"):
        assert en.get(key), key
        assert es.get(key), key


def test_the_search_says_something_different_in_each_language():
    en, es = _dictionary("en"), _dictionary("es")
    for key in ("search_ph", "search_label", "no_sessions_search"):
        assert en[key] != es[key], key


def test_the_page_dictionary_and_the_copy_in_the_script_are_the_same_words():
    en, es = _js_dict("en"), _js_dict("es")
    assert set(en) == set(es)
    assert set(en) == set(_dictionary("en"))
    for key in ("search_ph", "search_label", "no_sessions_search"):
        assert en[key] and es[key]


# ── the CSP: no inline anything ────────────────────────────────────────────

def test_the_page_has_no_inline_code():
    """The strict policy of /sessions (script-src 'self', style-src 'self')
    allows no inline script, no inline style and no event handler."""
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", HTML)
    assert not re.search(r"<style\b", HTML, re.I)
    assert not re.search(r"\son[a-z]+\s*=", HTML, re.I)
    assert not re.search(r"\sstyle\s*=", HTML, re.I)


def test_the_script_writes_no_inline_style_and_no_handler():
    assert not re.search(r"setAttribute\(\s*['\"](?:style|on[a-z]+)['\"]", JS)


def test_the_page_is_served_with_the_strict_policy(server):  # noqa: F811
    status, headers, body = _get(server + "/sessions")
    assert status == 200
    csp = headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "style-src 'self'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert b'id="session-search"' in body


# ── what the filters really do ─────────────────────────────────────────────

@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_list_is_the_newest_first():
    assert _visible(SAMPLES, "all", "") == ["beta", "northwind", "alex"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_finds_a_session_by_its_name():
    assert _visible(SAMPLES, "all", "alex") == ["alex"]
    assert _visible(SAMPLES, "all", "northwind") == ["northwind"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_also_looks_at_the_branch_the_model_and_the_number():
    assert _visible(SAMPLES, "all", "feature/northwind") == ["northwind"]
    assert _visible(SAMPLES, "all", "claude-opus") == ["beta", "alex"]
    assert _visible(SAMPLES, "all", "42") == ["northwind"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_does_not_care_about_the_case():
    assert _visible(SAMPLES, "all", "Northwind") == ["northwind"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_search_that_matches_nothing_shows_nothing():
    assert _visible(SAMPLES, "all", "zzz") == []


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_and_the_pill_both_have_to_match():
    assert _visible(SAMPLES, "waiting", "") == ["northwind"]
    assert _visible(SAMPLES, "waiting", "northwind") == ["northwind"]
    assert _visible(SAMPLES, "waiting", "alex") == []
    assert _visible(SAMPLES, "closed", "claude-opus") == ["beta"]
    assert _visible(SAMPLES, "active", "northwind") == []

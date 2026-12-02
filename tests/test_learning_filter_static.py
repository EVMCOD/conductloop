"""Static checks for the quick filter of the learning page: the search box,
the status pills and the words of both languages (task #65).

The page never asks the server to filter: the lessons and the observations
are already loaded and the pills and the search box only narrow what is on
the page. These checks read the files (HTML, JS, CSS and the two
dictionaries), so they run in CI without a browser; the last ones run the
filtering logic itself in node with made-up lessons and observations.

The samples use made-up names on purpose ("alex", "northwind"): no real
path and no name of anybody.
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
HTML = (WEB / "learning.html").read_text(encoding="utf-8")
JS = (WEB / "learning.js").read_text(encoding="utf-8")
CSS = (WEB / "learning.css").read_text(encoding="utf-8")
NODE = shutil.which("node")

# The pills of the page, in the order they are shown.
PILLS = ("all", "active", "pending")
# The words of the filter, in both languages.
KEYS = ("filter_all", "filter_active", "filter_pending", "filter_label", "filter_hint",
        "search_ph", "search_label", "no_lessons_match", "no_observations_match")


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
    return dict(re.findall(r"([a-z][a-z0-9_]*):\s*'((?:[^'\\]|\\.)*)'", m.group(1)))


def _dictionary(lang: str) -> dict[str, str]:
    """The words of the page in one language (i18n/learning.<lang>.json)."""
    raw = (WEB / "i18n" / f"learning.{lang}.json").read_text(encoding="utf-8")
    return json.loads(raw)["learning"]


def _node(code: str) -> str:
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout


def _lesson(lid: int, text: str, status: str, scope: str = "global",
            source_kind: str = "manual") -> dict:
    """One made-up lesson (the fields the page filters on)."""
    return dict(id=lid, text=text, status=status, scope=scope, source_kind=source_kind)


def _observation(oid: int, kind: str, signature: str, detail: str, count: int = 1) -> dict:
    """One made-up observation of a session (what the summary card shows)."""
    return dict(id=oid, kind=kind, signature=signature, detail=detail,
                repo="repo-hash", count=count, recurring=count > 1)


# Three made-up lessons (one active, one proposed, one archived) and two
# made-up observations of sessions.
LESSONS = [
    _lesson(11, "alex: cita siempre la fuente", "active", scope="project:alpha", source_kind="feedback"),
    _lesson(12, "northwind: no uses la ruta local", "proposed", source_kind="session_review"),
    _lesson(13, "beta: comprueba los datos antes de afirmarlos", "archived"),
]
OBSERVATIONS = [
    _observation(1, "timeout", "northwind-timeout", "la sesion northwind agoto el tiempo", count=3),
    _observation(2, "tool_error", "alex-tool", "la herramienta de alex fallo"),
]
REVIEW = [dict(id=11, text="alex: cita siempre la fuente", scope="project:alpha", downvotes=2)]


def _js_words(lang: str) -> str:
    """The words of the page in one language, as the page reads them.

    The filter looks at the category of a lesson with the word the page
    shows ("corrección"), so the harness needs the real dictionary.
    """
    words = json.dumps(_dictionary(lang), ensure_ascii=False)
    return "\n".join([
        "var WORDS = " + words + ";",
        "function t(key) { return (key in WORDS) ? WORDS[key] : key; }",
    ])


def _visible(pill: str = "all", query: str = "", lessons: list[dict] | None = None,
             observations: list[dict] | None = None, review: list[dict] | None = None) -> dict:
    """What the page would show: the real functions of learning.js run here.

    The page is not faked: the source of the script is what filters.
    """
    state = json.dumps(dict(lessons=LESSONS if lessons is None else lessons,
                            review=REVIEW if review is None else review,
                            observations=OBSERVATIONS if observations is None else observations))
    code = "\n".join([
        "var VIEW = " + state + ";",
        "var FILTER = { pill: " + json.dumps(pill) + ", query: " + json.dumps(query) + " };",
        _js_var("FILTERS"),
        _js_words("es"),
        _js_function("visibleLessons"), _js_function("visibleObservations"),
        _js_function("visibleReview"), _js_function("lessonMatches"), _js_function("observationMatches"),
        "console.log(JSON.stringify({",
        "  lessons: visibleLessons().map(function (l) { return l.text; }),",
        "  observations: visibleObservations().map(function (o) { return o.detail; }),",
        "  review: visibleReview().map(function (r) { return r.id; })",
        "}));",
    ])
    return json.loads(_node(code))


# ── the filter bar of the page ─────────────────────────────────────────────

def test_the_three_pills_are_in_the_page():
    block = _html_block(r'<div class="filters" id="learning-filters".*?</div>')
    for pill in PILLS:
        assert f'data-filter="{pill}"' in block
    assert 'role="group"' in block
    assert 'data-i18n-label="learning.filter_label"' in block


def test_only_the_all_pill_starts_chosen():
    block = _html_block(r'<div class="filters" id="learning-filters".*?</div>')
    for pill in PILLS:
        m = re.search(rf'<button[^>]*data-filter="{pill}"[^>]*>', block)
        assert m, pill
        pressed = "true" if pill == "all" else "false"
        assert f'aria-pressed="{pressed}"' in m.group(0)


def test_the_pills_of_the_page_are_the_ones_the_script_knows():
    assert re.findall(r"'([a-z]+)'", _js_var("FILTERS")) == list(PILLS)
    assert re.findall(r'data-filter="([a-z]+)"', HTML) == list(PILLS)


def test_the_chosen_pill_says_so_for_the_screen_readers():
    assert "getAttribute('data-filter') === FILTER.pill" in JS
    assert "setAttribute('aria-pressed'" in JS


def test_clicking_a_pill_filters_the_list_that_is_already_loaded():
    handler = _js_handler("$('learning-filters').addEventListener('click'")
    assert "FILTER.pill = btn.getAttribute('data-filter');" in handler
    assert "renderFiltered();" in handler
    assert "FILTERS.indexOf(btn.getAttribute('data-filter'))" in handler, "only a pill we know filters"
    assert "api(" not in handler, "the pills narrow the list that is already loaded"


# ── the quick search ───────────────────────────────────────────────────────

def test_the_search_field_is_next_to_the_pills():
    block = _html_block(r'<div class="filters" id="learning-filters".*?</div>')
    assert 'id="learning-search"' in block
    assert 'type="search"' in block
    assert 'class="learning-search"' in block


def test_the_search_field_is_discreet_and_styled_with_a_class():
    assert ".learning-search" in CSS
    assert 'class="learning-search"' in HTML
    assert not re.search(r"\sstyle\s*=", HTML, re.I), "CSP style-src 'self': no inline style"


def test_the_search_field_has_its_words_in_both_languages():
    assert 'data-i18n-ph="learning.search_ph"' in HTML
    assert 'data-i18n-label="learning.search_label"' in HTML


def test_the_search_looks_at_the_text_the_scope_and_the_category():
    body = _js_function("lessonMatches")
    for field in ("l.text", "l.scope", "l.source_kind"):
        assert field in body
    assert "t('src_' + l.source_kind)" in body, "the category is searched with the words of the page"


def test_the_search_looks_at_the_detail_the_signature_and_the_kind_of_an_observation():
    body = _js_function("observationMatches")
    for field in ("it.detail", "it.signature", "it.kind"):
        assert field in body


def test_the_search_answers_as_the_person_types():
    handler = _js_handler("$('learning-search').addEventListener('input'")
    assert "FILTER.query = $('learning-search').value;" in handler
    assert "renderFiltered();" in handler


def test_the_search_asks_the_server_for_nothing():
    handler = _js_handler("$('learning-search').addEventListener('input'")
    assert "api(" not in handler and "fetch(" not in handler


def test_the_search_and_the_pill_are_combined_in_the_code():
    body = _js_function("visibleLessons")
    assert "FILTER.pill" in body
    assert "lessonMatches(l, q)" in body


def test_the_search_narrows_the_observations_too():
    body = _js_function("visibleObservations")
    assert "observationMatches(it, q)" in body
    assert "renderObservations()" in _js_function("renderFiltered")


def test_the_page_says_when_the_filter_finds_nothing():
    assert "no_lessons_match" in JS and "no_observations_match" in JS
    assert 'id="lessons-no-match"' in HTML
    assert 'id="recent-lessons-no-match"' in HTML


def test_escape_empties_the_search():
    handler = _js_handler("$('learning-search').addEventListener('keydown'")
    assert "ev.key !== 'Escape'" in handler
    assert "FILTER.query = '';" in handler


# ── the words of both languages ────────────────────────────────────────────

def test_the_words_of_the_filter_are_in_both_languages():
    en, es = _dictionary("en"), _dictionary("es")
    assert list(en) == list(es), "same keys, same order"
    for key in KEYS:
        assert en.get(key), key
        assert es.get(key), key


def test_the_filter_says_something_different_in_each_language():
    en, es = _dictionary("en"), _dictionary("es")
    for key in ("filter_all", "filter_active", "filter_pending", "search_ph", "search_label"):
        assert en[key] != es[key], key


def test_the_page_dictionary_and_the_copy_in_the_script_are_the_same_words():
    en, es = _js_dict("en"), _js_dict("es")
    assert set(en) == set(es)
    assert set(en) == set(_dictionary("en"))
    for key in KEYS:
        assert en[key] and es[key]


# ── the CSP: no inline anything ────────────────────────────────────────────

def test_the_page_has_no_inline_code():
    """The strict policy of /learning (script-src 'self', style-src 'self')
    allows no inline script, no inline style and no event handler."""
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", HTML)
    assert not re.search(r"<style\b", HTML, re.I)
    assert not re.search(r"\son[a-z]+\s*=", HTML, re.I)
    assert not re.search(r"\sstyle\s*=", HTML, re.I)


def test_the_script_writes_no_inline_style_and_no_handler():
    assert not re.search(r"setAttribute\(\s*['\"](?:style|on[a-z]+)['\"]", JS)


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


def _get(url: str):
    with urllib.request.urlopen(url, timeout=10) as r:
        return r.status, r.headers, r.read()


def test_the_page_is_served_with_the_strict_policy(server):
    status, headers, body = _get(server + "/learning")
    assert status == 200
    csp = headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "style-src 'self'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert b'id="learning-search"' in body
    assert b'data-filter="pending"' in body


# ── what the filter really does ───────────────────────────────────────────

@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_without_a_filter_everything_is_shown():
    out = _visible()
    assert out["lessons"] == [l["text"] for l in LESSONS]
    assert out["observations"] == [o["detail"] for o in OBSERVATIONS]
    assert out["review"] == [11]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_active_pill_leaves_the_active_lessons():
    out = _visible("active")
    assert out["lessons"] == [LESSONS[0]["text"]]
    assert out["observations"] == [], "the observations are not rules in force yet"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_pending_pill_leaves_the_proposals_and_the_observations():
    out = _visible("pending")
    assert out["lessons"] == [LESSONS[1]["text"]]
    assert out["observations"] == [o["detail"] for o in OBSERVATIONS]
    assert out["review"] == [], "the lessons to review are active ones"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_finds_a_lesson_by_its_text():
    assert _visible("all", "northwind")["lessons"] == [LESSONS[1]["text"]]
    assert _visible("all", "alex")["lessons"] == [LESSONS[0]["text"]]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_also_looks_at_the_scope_and_the_category():
    assert _visible("all", "project:alpha")["lessons"] == [LESSONS[0]["text"]]
    assert _visible("all", "session_review")["lessons"] == [LESSONS[1]["text"]]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_does_not_care_about_the_case():
    assert _visible("all", "Northwind")["lessons"] == [LESSONS[1]["text"]]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_finds_the_category_with_the_words_the_page_shows():
    """The page writes "revisión de sesión"; the search has to hear it."""
    word = _dictionary("es")["src_session_review"]
    assert _visible("all", word)["lessons"] == [LESSONS[1]["text"]]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_finds_an_observation_by_its_detail_or_its_signature():
    out = _visible("all", "timeout")
    assert out["observations"] == [OBSERVATIONS[0]["detail"]]
    out = _visible("all", "alex-tool")
    assert out["observations"] == [OBSERVATIONS[1]["detail"]]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_search_that_matches_nothing_shows_nothing():
    out = _visible("all", "zzz")
    assert out["lessons"] == []
    assert out["observations"] == []
    assert out["review"] == []


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_and_the_pill_both_have_to_match():
    assert _visible("active", "alex")["lessons"] == [LESSONS[0]["text"]]
    assert _visible("active", "northwind")["lessons"] == []
    assert _visible("pending", "northwind")["lessons"] == [LESSONS[1]["text"]]
    assert _visible("pending", "alex")["lessons"] == []


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_narrows_the_observations_and_the_lessons_at_the_same_time():
    out = _visible("all", "northwind")
    assert out["lessons"] == [LESSONS[1]["text"]]
    assert out["observations"] == [OBSERVATIONS[0]["detail"]]

"""The polish of the quick filter of /workflows: the pins and the search.

The catalog of the business workflows has twenty cards, and finding the one
that is wanted must not cost a scroll: the star of a card pins the workflow
that is run most (the pins live in the browser of the person, never on the
server), the pill of the favorites shows only the pinned ones, and the
search narrows the catalog while the person types.

This file is the guard that keeps it wired:

* the star, the pill and the search are in the page, and the script does
  what they say (the pins come first, the pill shows only the pins, the
  search looks at the name, the description and the family);
* the empty state says *why* there is nothing to show (the family that was
  chosen, the pins that are not there, the text that was typed) and it
  offers the way back;
* the page speaks the language of the person: the two dictionaries have
  exactly the same words, and the same placeholders in them;
* the page ships no inline code: the strict policy of the server
  (script-src 'self', style-src 'self') allows none of it;
* the route of the page answers 200 (a page that does not open is a page
  nobody sees).

The samples are made up on purpose: no real name, no real path.

    pytest tests/test_workflows_ui_polish.py -q
"""
from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import threading
import urllib.error
import urllib.request
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

HTML = (WEB / "workflows.html").read_text(encoding="utf-8")
SCRIPT = (WEB / "workflows.js").read_text(encoding="utf-8")
STYLE = (WEB / "workflows.css").read_text(encoding="utf-8")

# The key of the pins in the browser of the person: a key of its own, with
# the name of the app in it, so it never collides with the other pages.
FAVORITES_KEY = "conductloop_favorite_workflows_v1"

# The words of the quick filter, in both languages.
FILTER_WORDS = (
    "cat_all",
    "cat_sales",
    "cat_marketing",
    "cat_ops",
    "cat_product",
    "cat_favorites",
    "fav_pill",
    "fav_add",
    "fav_remove",
    "fav_none",
    "fav_none_here",
    "filter_label",
    "search_label",
    "search_ph",
    "showing",
    "no_match",
    "no_match_query",
    "reset_filters",
    "no_workflows",
)

# The sentences of the filter (the names of the families are the same in
# the two languages — "Marketing" is "Marketing" — and they are not
# sentences).
SENTENCE_WORDS = (
    "fav_pill",
    "fav_add",
    "fav_remove",
    "fav_none",
    "fav_none_here",
    "filter_label",
    "search_label",
    "search_ph",
    "showing",
    "no_match",
    "no_match_query",
    "reset_filters",
    "no_workflows",
)


# ── reading the source ──────────────────────────────────────────────────────

def _words(locale: str) -> dict:
    """The words of the page, in one language."""
    data = json.loads((I18N / f"workflows.{locale}.json").read_text(encoding="utf-8"))
    return data["workflows"]


def _dictionary(locale: str) -> dict:
    """The whole dictionary of the page, with the name of the page in it."""
    return json.loads((I18N / f"workflows.{locale}.json").read_text(encoding="utf-8"))


def _function(src: str, name: str) -> str:
    """The source of one function of the script, braces balanced.

    The strings are skipped: a brace inside a sentence is not a brace.
    """
    match = re.search(r"(?:async\s+)?function\s+" + re.escape(name) + r"\s*\(", src)
    assert match, name + ": the function is not there"
    start = src.index("{", match.end())
    depth = 0
    i = start
    quote = ""
    while i < len(src):
        char = src[i]
        if quote:
            if char == "\\":
                i += 2
                continue
            if char == quote:
                quote = ""
            i += 1
            continue
        if char in "\"'`":
            quote = char
            i += 1
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return src[match.start():i + 1]
        i += 1
    raise AssertionError(name + ": the braces are not balanced")


def _declaration(name: str) -> str:
    """The source of a declaration of the script (a const or a let)."""
    match = re.search(r"(?:const|let)\s+" + re.escape(name) + r"\s*=.*?;", SCRIPT, re.S)
    assert match, name + ": the declaration is not there"
    return match.group(0)


def _listeners(src: str, event: str) -> list[str]:
    """Every listener of an event of the script, with its body."""
    out: list[str] = []
    for match in re.finditer(r"addEventListener\(\s*['\"]" + re.escape(event) + r"['\"]", src):
        start = src.index("{", match.end())
        depth = 0
        quote = ""
        i = start
        while i < len(src):
            char = src[i]
            if quote:
                if char == "\\":
                    i += 2
                    continue
                if char == quote:
                    quote = ""
                i += 1
                continue
            if char in "\"'`":
                quote = char
                i += 1
                continue
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        line = src.rfind("\n", 0, match.start()) + 1
        out.append(src[line:i + 1])
    return out


def _listener_with(marker: str) -> str:
    """The listeners of the script that mention a marker."""
    return "\n".join(body for body in _listeners(SCRIPT, "click") if marker in body)


class _Scan(HTMLParser):
    """What a strict page may not carry: an inline script, an inline style
    or an event handler."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.inline_scripts = 0
        self.style_blocks = 0
        self.style_attrs = 0
        self.handlers: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "script" and "src" not in a:
            self.inline_scripts += 1
        if tag == "style":
            self.style_blocks += 1
        for key in a:
            if key.startswith("on"):
                self.handlers.append(key)
            elif key == "style":
                self.style_attrs += 1


# ── the star, the pill and the search are in the page ───────────────────────

def test_every_card_carries_a_star_that_pins_the_workflow():
    """The pin is a button of the card: it says if the workflow is pinned
    (aria-pressed) and it has a name a screen reader reads out."""
    card = _function(SCRIPT, "cardHtml")
    assert "data-fav" in card, "the card has no star"
    assert "aria-pressed" in card, "the star does not say if it is pressed"
    assert "aria-label" in card, "the star has no name"
    assert '<button type="button"' in card, "the star is not a button"
    assert "wf-fav" in card


def test_the_star_is_wired_to_the_click_of_the_list():
    """One click on the star pins the workflow (and it is not the button
    that runs it: that one is the other)."""
    handler = _listener_with("button[data-fav]")
    assert handler, "no listener looks for the star"
    assert "toggleFavorite" in handler
    run = _listener_with("button[data-id]")
    assert run, "no listener looks for the run button"
    assert "toggleFavorite" not in run


def test_the_pins_are_kept_in_the_browser_under_a_key_of_their_own():
    """The pins are the choice of this browser: they live in its local
    storage, under a key with the name of the app in it, and they never go
    to the server."""
    assert FAVORITES_KEY in SCRIPT, "the key of the pins is not there"
    assert FAVORITES_KEY.startswith("conductloop_"), FAVORITES_KEY
    assert "window.localStorage" in SCRIPT
    write = _function(SCRIPT, "saveFavorites")
    assert "localStorage.setItem" in write
    assert "fetch" not in write, "the pins are sent to the server"
    read = _function(SCRIPT, "loadFavorites")
    assert "localStorage.getItem" in read
    assert "try {" in read, "the storage is read outside a try"
    assert re.search(r"catch\s*\(", read), "a broken value is not caught"


def test_the_pill_of_the_favorites_is_in_the_bar_of_the_categories():
    """The pill is in the bar of the filter, it is a switch of its own
    (aria-pressed) and it carries the number of the pins."""
    bar = re.search(r'<div class="filters" id="wf-filters".*?</div>', HTML, re.S)
    assert bar, "the bar of the filter is not there"
    block = bar.group(0)
    assert 'data-filter="favorites"' in block
    assert 'id="wf-fav-pill"' in block
    assert 'id="wf-fav-count"' in block
    assert re.search(r'id="wf-fav-pill"[^>]*aria-pressed="false"', block), \
        "the pill of the favorites starts pressed"
    # It sits with the families: after the last one and before the search.
    assert block.index('data-filter="product"') < block.index('data-filter="favorites"')
    assert block.index('data-filter="favorites"') < block.index('id="wf-search"')


def test_the_search_is_a_live_search_of_the_page():
    """The search is a field of the bar, and what is typed in it narrows
    the catalog at once (nothing is asked to the server)."""
    assert re.search(r'<input[^>]*type="search"[^>]*id="wf-search"', HTML), \
        "the search is not a search field"
    assert 'id="wf-search"' in HTML
    inputs = "\n".join(_listeners(SCRIPT, "input"))
    assert inputs, "nothing watches the search"
    assert "renderList" in inputs, "the search does not narrow the catalog"


def test_the_search_looks_at_the_name_the_description_and_the_family():
    """The three things that tell one workflow from another: the name,
    the description and the family — in the language of the person too."""
    matches = _function(SCRIPT, "workflowMatches")
    for field in ("title", "description", "category"):
        assert field in matches, field
    assert "categoryWord" in matches, "the family is not looked at by its name"


def test_the_search_combines_with_the_family_and_with_the_pins():
    """The text that was typed narrows the catalog that the family (and
    the pins) left: all of them have to match."""
    visible = _function(SCRIPT, "visibleWorkflows")
    assert "FILTER.category" in visible
    assert "FILTER.favoritesOnly" in visible
    assert "FILTER.query" in visible
    assert "workflowMatches" in visible


def test_the_empty_state_says_why_and_offers_the_way_back():
    """The empty state is not a shrug: it says why the catalog is empty
    and it has the button that brings every workflow back."""
    assert 'id="wf-no-match"' in HTML
    assert 'id="wf-no-match-msg"' in HTML
    assert 'id="wf-reset"' in HTML
    message = _function(SCRIPT, "emptyMessage")
    for key in ("fav_none", "fav_none_here", "no_match_query", "no_match"):
        assert key in message, key
    reset = _listener_with("wf-reset")
    assert reset, "the way back has no listener"
    assert "renderList" in reset


def test_the_number_of_the_visible_workflows_is_shown():
    """The person sees what the filter did: how many workflows it leaves
    visible, and how many there are in all."""
    assert 'id="wf-visible-count"' in HTML
    assert 'aria-live="polite"' in HTML, "the number is not announced"
    count = _function(SCRIPT, "renderVisibleCount")
    assert "wf-visible-count" in count
    assert "workflows.showing" in count
    assert "workflows.length" in count


def test_the_styles_of_the_new_parts_live_in_the_stylesheet():
    """The strict policy of the server (style-src 'self') allows no inline
    style: the look of the bar is in workflows.css."""
    for rule in (".wf-visible-note", ".filter-fav", ".filter-count", ".wf-search", "button.wf-fav"):
        assert rule in STYLE, rule


# ── the words of the page, in both languages ────────────────────────────────

def test_the_two_languages_have_exactly_the_same_words():
    """A word in one language and not in the other is English in a page
    that was supposed to speak something else."""
    assert set(_words("en")) == set(_words("es"))


def test_the_words_of_the_filter_are_in_both_languages():
    """A word that is not in the dictionary is shown as the key itself."""
    for locale in ("en", "es"):
        words = _words(locale)
        missing = sorted(key for key in FILTER_WORDS if not words.get(key))
        assert not missing, f"{locale}: {missing}"


def test_the_words_of_the_filter_say_the_same_in_both_languages():
    """The two languages fill the same placeholders: a placeholder that is
    not filled shows itself on the screen."""
    en, es = _words("en"), _words("es")
    for key in sorted(set(en) | set(es)):
        assert set(re.findall(r"\{(\w+)\}", en.get(key, ""))) == \
            set(re.findall(r"\{(\w+)\}", es.get(key, ""))), key


def test_the_sentences_of_the_filter_change_with_the_language():
    """The page speaks the language of the person: the words of the filter
    are not the same in the two languages."""
    en, es = _words("en"), _words("es")
    same = sorted(key for key in SENTENCE_WORDS if en[key] == es[key])
    assert not same, same


def test_every_word_the_script_asks_for_is_in_the_dictionary():
    """The words the script asks for by name are in the dictionary, in
    English and in Spanish."""
    for key in sorted(set(re.findall(r"""\bt\(\s*["']([A-Za-z0-9_.-]+)["']""", SCRIPT))):
        if not key.startswith("workflows."):
            continue
        name = key.split(".", 1)[1]
        for locale in ("en", "es"):
            assert _words(locale).get(name), f"{locale}: {name}"


# ── the policy of the server ────────────────────────────────────────────────

def test_the_page_ships_no_inline_code():
    """The strict policy of the server (script-src 'self', style-src 'self')
    allows none of it: the script is workflows.js and the styles are
    workflows.css."""
    scanner = _Scan()
    scanner.feed(HTML)
    scanner.close()
    assert scanner.inline_scripts == 0, "the page has an inline script"
    assert scanner.style_blocks == 0, "the page has an inline style"
    assert scanner.style_attrs == 0, "the page has an inline style"
    assert scanner.handlers == [], scanner.handlers


def test_the_script_ships_no_inline_code():
    """The script must not write an inline style, an inline handler or a
    javascript: URL either."""
    assert not re.search(r"""\sstyle\s*=\s*["']""", SCRIPT)
    assert not re.search(r"""setAttribute\(\s*["'](?:style|on)""", SCRIPT)
    assert not re.search(r"""\bon[a-z]{3,}\s*=\s*["']""", SCRIPT)
    assert not re.search(r"javascript:", SCRIPT, re.I)
    assert not re.search(r"<script\b", SCRIPT, re.I)
    assert "eval(" not in SCRIPT


def test_the_page_asks_the_local_server_and_nobody_else():
    """The policy of the page only allows the local server: the request
    of the catalog is relative."""
    for url in re.findall(r"['\"](/[^'\"]*)['\"]", SCRIPT):
        assert not url.startswith("//"), url



# ── the quick filter, run against a browser of make-up ──────────────────────
# The checks above read the source. These run the filter in node, with the
# words of the dictionary and a page of make-up, and ask what the person
# would read on the screen.

NODE = shutil.which("node")

# The functions of the script that take care of the filter (and the ones
# they need: the words of the page, the name of a family and the storage
# of the browser).
FILTER_FUNCTIONS = (
    "t",
    "esc",
    "localized",
    "categoryWord",
    "workflowMatches",
    "loadFavorites",
    "saveFavorites",
    "isFavorite",
    "toggleFavorite",
    "favoriteCount",
    "totalFavoriteCount",
    "sortFavoritesFirst",
    "visibleWorkflows",
    "cardHtml",
    "renderCounts",
    "renderFilters",
    "renderFavoriteCount",
    "renderVisibleCount",
    "emptyMessage",
    "renderList",
)

HARNESS = """
const WORDS = __WORDS__;
const LOCALE = '__LOCALE__';
const PLACEHOLDER_RE = new RegExp('\\\\{(\\\\w+)\\\\}', 'g');
// The escape of the script, copied here: the harness paints the cards of
// the catalog and the names of the workflows have to stay text.
const esc = function (s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
};
global.window = {
  _i18n: {
    t: function (key, vars) {
      var s = key.split('.').reduce(function (o, k) { return o == null ? undefined : o[k]; }, WORDS);
      if (s === undefined) return key;
      if (vars) { s = s.replace(PLACEHOLDER_RE, function (m, k) { return vars[k] === undefined ? m : vars[k]; }); }
      return s;
    },
    getLocale: function () { return LOCALE; }
  },
  localStorage: {
    value: null,
    getItem: function () { return this.value; },
    setItem: function (key, value) { this.value = value; }
  }
};
const els = {
  'wf-list': {innerHTML: ''},
  'wf-no-match': {hidden: true},
  'wf-no-match-msg': {textContent: ''},
  'wf-visible-count': {textContent: ''},
  'wf-fav-count': {textContent: ''},
  'wf-fav-pill': {attrs: {}, setAttribute: function (k, v) { this.attrs[k] = v; }},
  'stat-total': {textContent: ''},
  'stat-sales': {textContent: ''},
  'stat-marketing': {textContent: ''},
  'stat-ops': {textContent: ''},
  'stat-product': {textContent: ''}
};
global.document = {
  getElementById: function (id) { return els[id] || null; },
  querySelectorAll: function () { return []; }
};
"""

SCENARIO = """
async function main() {
  const out = {};
  workflows = [
    {id: 'lead_prospector', category: 'sales',
     title: 'Client Prospector by ICP', title_en: 'Client Prospector by ICP',
     title_es: 'Buscador de clientes por ICP',
     description: 'Find the companies that fit your profile.',
     description_en: 'Find the companies that fit your profile.',
     description_es: 'Encuentra las empresas que encajan con tu perfil.',
     inputs: []},
    {id: 'uptime_monitor', category: 'ops',
     title: 'Uptime Monitor', title_en: 'Uptime Monitor',
     title_es: 'Monitor de disponibilidad',
     description: 'Watch the pages of the site.',
     description_en: 'Watch the pages of the site.',
     description_es: 'Vigila las paginas del sitio.',
     inputs: []},
    {id: 'email_triage', category: 'ops',
     title: 'Inbox Triage', title_en: 'Inbox Triage',
     title_es: 'Triaje del buzon',
     description: 'Read the inbox and split the mail.',
     description_en: 'Read the inbox and split the mail.',
     description_es: 'Lee el buzon y reparte el correo.',
     inputs: []}
  ];
  counts = {all: 3, sales: 1, marketing: 0, ops: 2, product: 0};
  favorites = [];
  listFailed = false;
  FILTER.category = 'all';
  FILTER.query = '';
  FILTER.favoritesOnly = false;

  // The search by the name of the workflow.
  FILTER.query = 'prospector';
  out.by_title = visibleWorkflows().map(function (w) { return w.id; });

  // The search by the description.
  FILTER.query = 'encajan';
  out.by_description = visibleWorkflows().map(function (w) { return w.id; });

  // The search by the family.
  FILTER.query = 'ops';
  out.by_family = visibleWorkflows().map(function (w) { return w.id; });

  // The search by the name of the family, in the language of the page.
  FILTER.query = 'operaciones';
  out.by_family_word = visibleWorkflows().map(function (w) { return w.id; });

  // The search that finds nothing.
  FILTER.query = 'nothing at all';
  out.by_nothing = visibleWorkflows().map(function (w) { return w.id; });

  // The pins: the pinned one comes first.
  favorites = ['uptime_monitor'];
  FILTER.query = '';
  out.order = visibleWorkflows().map(function (w) { return w.id; });

  // The pill of the favorites: only the pinned ones.
  FILTER.favoritesOnly = true;
  out.only_favorites = visibleWorkflows().map(function (w) { return w.id; });

  // The number on the pill: the pins of the family that is chosen.
  FILTER.category = 'all';
  out.count_all = favoriteCount();
  FILTER.category = 'sales';
  out.count_sales = favoriteCount();
  FILTER.category = 'all';

  // The number on the pill: the pins that match what was typed.
  FILTER.query = 'uptime';
  out.count_query = favoriteCount();
  FILTER.query = 'nothing at all';
  out.count_no_query = favoriteCount();
  FILTER.query = '';
  FILTER.favoritesOnly = false;

  // The empty state: the text that was typed finds nothing.
  FILTER.query = 'nothing at all';
  renderList();
  out.empty_query = {
    message: els['wf-no-match-msg'].textContent,
    panel: !els['wf-no-match'].hidden,
    grid: els['wf-list'].innerHTML
  };

  // The empty state: nobody has pinned a workflow yet.
  favorites = [];
  FILTER.query = '';
  FILTER.favoritesOnly = true;
  renderList();
  out.empty_no_favorites = {
    message: els['wf-no-match-msg'].textContent,
    panel: !els['wf-no-match'].hidden
  };

  // The empty state: there are pins, but not in this family.
  favorites = ['uptime_monitor'];
  FILTER.category = 'sales';
  FILTER.favoritesOnly = true;
  renderList();
  out.empty_here = {
    message: els['wf-no-match-msg'].textContent,
    panel: !els['wf-no-match'].hidden
  };

  // The number of the visible workflows.
  FILTER.category = 'all';
  FILTER.favoritesOnly = false;
  FILTER.query = 'ops';
  renderList();
  out.visible = els['wf-visible-count'].textContent;
  FILTER.query = '';
  renderList();
  out.visible_all = els['wf-visible-count'].textContent;

  // The star of a card: it says if the workflow is pinned.
  out.card_free = cardHtml(workflows[0]);
  out.card_pinned = cardHtml(workflows[1]);

  console.log(JSON.stringify(out));
}
main();
"""


def _run_filter(locale: str = "en") -> dict:
    """The quick filter of the page, run in node against a page of make-up."""
    code = "\n".join([
        _declaration("FILTER"),
        _declaration("favorites"),
        _declaration("workflows"),
        _declaration("counts"),
        _declaration("listFailed"),
        _declaration("FAVORITES_KEY"),
        HARNESS.replace("__WORDS__", json.dumps(_dictionary(locale)))
               .replace("__LOCALE__", locale),
        "\n".join(_function(SCRIPT, name) for name in FILTER_FUNCTIONS
                  if name != "esc"),
        SCENARIO,
    ])
    done = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_finds_the_workflows_by_name_and_by_description():
    """The text that was typed narrows the catalog at once."""
    out = _run_filter()
    assert out["by_title"] == ["lead_prospector"], out["by_title"]
    assert out["by_description"] == ["lead_prospector"], out["by_description"]
    assert out["by_family"] == ["uptime_monitor", "email_triage"], out["by_family"]
    assert out["by_nothing"] == [], out["by_nothing"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_search_finds_the_family_by_its_name_in_the_language_of_the_page():
    """The person searches in the language they read: "Operaciones" finds
    the workflows of the operations when the page speaks Spanish."""
    out = _run_filter("es")
    assert out["by_family_word"] == ["uptime_monitor", "email_triage"], out["by_family_word"]
    out = _run_filter("en")
    assert out["by_family_word"] == [], out["by_family_word"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_pinned_workflows_come_first_and_the_pill_shows_only_them():
    """The pinned one is at the top, and the pill of the favorites shows
    the pinned ones and nothing else."""
    out = _run_filter()
    assert out["order"][0] == "uptime_monitor", out["order"]
    assert out["only_favorites"] == ["uptime_monitor"], out["only_favorites"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_number_on_the_pill_is_the_number_of_the_pins_of_the_family():
    """The pill says how many workflows it will show: the pins of the
    family that is chosen (and the ones that match what was typed), not
    the pins of the whole catalog."""
    out = _run_filter()
    assert out["count_all"] == 1, out["count_all"]
    assert out["count_sales"] == 0, out["count_sales"]
    assert out["count_query"] == 1, out["count_query"]
    assert out["count_no_query"] == 0, out["count_no_query"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_empty_state_says_why_there_is_nothing_to_show():
    """Three different reasons, three different sentences: the text that
    was typed, nobody has pinned a workflow yet, and there is no pin in
    this family."""
    out = _run_filter()
    assert out["empty_query"]["message"] == 'No workflow matches “nothing at all”.', \
        out["empty_query"]
    assert out["empty_query"]["panel"] is True, out["empty_query"]
    assert out["empty_query"]["grid"] == "", out["empty_query"]
    assert out["empty_no_favorites"]["message"] == \
        "No workflow is pinned yet. Use the star of a card to pin one.", \
        out["empty_no_favorites"]
    assert out["empty_here"]["message"] == \
        "There is no pinned workflow in this family.", out["empty_here"]
    assert out["empty_here"]["panel"] is True, out["empty_here"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_empty_state_speaks_the_language_of_the_person():
    """The sentence of the empty state comes from the dictionary."""
    out = _run_filter("es")
    assert "«nothing at all»" in out["empty_query"]["message"], out["empty_query"]
    assert "fijado" in out["empty_no_favorites"]["message"], out["empty_no_favorites"]
    assert "fijado" in out["empty_here"]["message"], out["empty_here"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_page_says_how_many_workflows_the_filter_leaves_visible():
    """The number next to the search says what the filter did."""
    out = _run_filter()
    assert out["visible"] == "2 of 3", out["visible"]
    assert out["visible_all"] == "3 of 3", out["visible_all"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_star_of_a_card_says_if_the_workflow_is_pinned():
    """The star is pressed when the workflow is pinned, and it is not
    pressed when it is not."""
    out = _run_filter()
    assert 'data-fav="lead_prospector"' in out["card_free"], out["card_free"]
    assert 'aria-pressed="false"' in out["card_free"], out["card_free"]
    assert 'data-fav="uptime_monitor"' in out["card_pinned"], out["card_pinned"]
    assert 'aria-pressed="true"' in out["card_pinned"], out["card_pinned"]


# ── the page, served by the real server ─────────────────────────────────────
# The checks above read the files. This one asks the server for the page:
# a page that does not answer 200 is a page nobody sees.

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def base_url(tmp_path_factory):
    """The real handler on a real port, with a throwaway database."""
    data_dir = tmp_path_factory.mktemp("workflows-polish")
    db_path = data_dir / "polish.db"

    patch = pytest.MonkeyPatch()
    patch.setenv("CONDUCTLOOP_DB_PATH", str(db_path))
    patch.setenv("OPS_DATA_DIR", str(data_dir))

    from ops_dashboard import db
    from ops_dashboard.server import DashboardHandler

    patch.setattr(db, "DB_PATH", db_path)
    db.init_db()

    class _QuietHandler(DashboardHandler):
        def log_message(self, *_a):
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
    """(status, body, content-type) of a GET."""
    request = urllib.request.Request(base + path)
    request.add_header("Accept-Language", "en")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read(), response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers.get("Content-Type", "")


def test_the_workflows_page_answers_200(base_url):
    """The page of the workflows opens: 200 and a document."""
    status, body, content_type = _get(base_url, "/workflows")
    assert status == 200, f"/workflows answered {status}"
    assert "html" in content_type.lower(), content_type
    text = body.decode("utf-8", "replace")
    assert "<html" in text.lower(), "/workflows is not an HTML document"
    assert "Traceback (most recent call last)" not in text


def test_the_page_that_is_served_carries_the_filter(base_url):
    """The page the server sends is the page of the filter: the star, the
    pill and the search are in it."""
    status, body, _ = _get(base_url, "/workflows")
    assert status == 200
    text = body.decode("utf-8", "replace")
    for needle in ('id="wf-search"', 'id="wf-fav-pill"', 'id="wf-fav-count"',
                   'id="wf-visible-count"', 'id="wf-no-match-msg"'):
        assert needle in text, needle


def test_the_assets_of_the_page_are_served(base_url):
    """A script or a style that is not there is a page without a filter."""
    for asset, kind in (("/workflows.js", "javascript"), ("/workflows.css", "css")):
        status, body, ctype = _get(base_url, asset)
        assert status == 200, f"{asset} answered {status}"
        assert kind in ctype.lower(), f"{asset} answered {ctype}"
        assert body.strip(), f"{asset} is served empty"

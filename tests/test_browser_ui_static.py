"""The browser of the app (/browser): the smart omnibox, the start page and
the strict policy of the page.

The in-app browser is the one surface of the app that a person uses every
day and the one that was never polished: the bar took only an address (a
word like "conductloop" was refused with "that does not look like a URL"),
the window opened on an empty grey rectangle instead of a page to start
from, and the page itself was one big inline <script> with the style of
every element written inside it.

What is checked here:

* the omnibox understands both: an address goes where it says, and
  anything else becomes a search on the engine the person chose (the
  choice is kept in the browser, and it survives a storage that is off);
* the start page is there when there is nothing to show: a search in the
  middle, the three engines to search with, and the shortcuts that open
  at once;
* the page opened in a plain browser (no desktop app, no native tabs)
  says what is missing and still searches, instead of throwing on every
  click;
* the page ships no inline code at all — the script and the styles are
  files of their own — so the strict policy of the server has nothing to
  allow;
* the words of the page are in the dictionary, in English and in Spanish,
  with the same keys on both sides.

The logic of the omnibox is not read but run: the script of the page is
loaded in node with a page that has no browser around it, and the answers
are the ones a person would get.

    pytest tests/test_browser_ui_static.py -v
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

HTML = (WEB / "browser.html").read_text(encoding="utf-8")
SCRIPT = (WEB / "browser.js").read_text(encoding="utf-8")
STYLE = (WEB / "browser.css").read_text(encoding="utf-8")

NODE = shutil.which("node")

# The three engines of the omnibox and the address of their search.
ENGINES = {
    "google": "https://www.google.com/search?q=",
    "duckduckgo": "https://duckduckgo.com/?q=",
    "brave": "https://search.brave.com/search?q=",
}

# The words the start page and the fallback need, in both languages.
NEW_WORDS = (
    "start_title",
    "start_ph",
    "start_go",
    "engines_label",
    "quick_google",
    "quick_github",
    "quick_linkedin",
    "quick_docs",
    "quick_wikipedia",
    "quick_youtube",
    "quick_stackoverflow",
    "quick_hackernews",
    "fallback_note",
    "fallback_note_short",
    "fallback_opened",
    "fallback_blocked",
)

# The shortcuts of the start page: the name and the address it opens.
SHORTCUTS = (
    ("quick_google", "https://www.google.com"),
    ("quick_github", "https://github.com"),
    ("quick_linkedin", "https://www.linkedin.com"),
    ("quick_docs", "https://docs.google.com"),
    ("quick_wikipedia", "https://www.wikipedia.org"),
    ("quick_youtube", "https://www.youtube.com"),
    ("quick_stackoverflow", "https://stackoverflow.com"),
    ("quick_hackernews", "https://news.ycombinator.com"),
)


# ── the page, read ─────────────────────────────────────────────────────────

class _Page(HTMLParser):
    """The elements of the page, with their attributes."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict[str, str]]] = []
        self.inline_scripts = 0
        self.style_blocks = 0
        self.handlers: list[str] = []
        self.style_attrs = 0

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        self.tags.append((tag, a))
        if tag == "script" and "src" not in a:
            self.inline_scripts += 1
        if tag == "style":
            self.style_blocks += 1
        for k, _v in a.items():
            if k.startswith("on"):
                self.handlers.append(k)
            elif k == "style":
                self.style_attrs += 1

    def has(self, tag: str, **attrs: str) -> bool:
        return any(t == tag and all(a.get(k) == v for k, v in attrs.items())
                   for t, a in self.tags)

    def find(self, tag: str, **attrs: str) -> list[dict[str, str]]:
        return [a for t, a in self.tags if t == tag and all(a.get(k) == v for k, v in attrs.items())]


PAGE = _Page()
PAGE.feed(HTML)
PAGE.close()


def _dictionary(locale: str) -> dict:
    return json.loads((I18N / f"browser.{locale}.json").read_text(encoding="utf-8"))["browser"]


def _words(locale: str) -> dict:
    return _dictionary(locale)


def _marked_keys() -> list[str]:
    """The words the page asks the translator for."""
    return sorted({key for key in re.findall(r"""data-i18n(?!-pages\b)(?:-[a-z]+)?\s*=\s*["']([^"']*)["']""", HTML) if key})


# ── the script of the page, run ────────────────────────────────────────────

# A page without a browser: enough of a DOM for the script of /browser to
# run, and the pure parts of the omnibox to be asked. The script is loaded
# as it is served: if it needs a browser to survive, the run says so.
HARNESS = """
var elements = {};
function fakeElement(id) {
  return {
    id: id,
    value: "",
    textContent: "",
    hidden: false,
    disabled: false,
    title: "",
    className: "",
    classList: {
      add: function () {},
      remove: function () {},
      toggle: function () {},
      contains: function () { return false; }
    },
    addEventListener: function () {},
    removeEventListener: function () {},
    setAttribute: function () {},
    getAttribute: function () { return null; },
    querySelectorAll: function () { return []; },
    appendChild: function () {},
    contains: function () { return true; },
    closest: function () { return null; },
    focus: function () {},
    blur: function () {},
    select: function () {},
    getBoundingClientRect: function () { return { left: 0, top: 0, width: 900, height: 600 }; }
  };
}
global.window = global;
global.addEventListener = function () {};
global.document = {
  readyState: "complete",
  getElementById: function (id) {
    if (!elements[id]) elements[id] = fakeElement(id);
    return elements[id];
  },
  querySelector: function () { return null; },
  addEventListener: function () {}
};
global.localStorage = { getItem: function () { return null; }, setItem: function () {} };
global.location = { reload: function () {} };
global.fetch = function () {
  return Promise.resolve({ ok: true, json: function () { return Promise.resolve({}); } });
};
process.on("unhandledRejection", function (e) {
  process.stderr.write("unhandled rejection: " + ((e && e.stack) || String(e)) + "\\n");
  process.exit(3);
});
require(__SCRIPT__);
var api = global.clBrowser;
if (!api) {
  process.stderr.write("the script of /browser did not leave its API on the window\\n");
  process.exit(4);
}
var cases = __CASES__;
var out = [];
cases.forEach(function (c) {
  out.push({ input: c[0], engine: c[1], url: api.normalizeInputToUrl(c[0], c[1]) });
});
process.stdout.write(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def omnibox(tmp_path_factory):
    """The answers of the omnibox for a list of (input, engine) pairs."""
    if not NODE:
        if os.environ.get("CI"):
            pytest.fail("node is required in CI to run the script of the page")
        pytest.skip("node is not installed")

    def ask(cases: list[list[str]]) -> list[dict]:
        path = tmp_path_factory.mktemp("omnibox") / "harness.js"
        path.write_text(
            HARNESS.replace("__SCRIPT__", json.dumps(str(WEB / "browser.js")))
            .replace("__CASES__", json.dumps(cases)),
            encoding="utf-8",
        )
        done = subprocess.run([NODE, str(path)], capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, "the script of /browser did not run:\n" + done.stderr
        return json.loads(done.stdout)

    return ask



# ── 1. the omnibox ─────────────────────────────────────────────────────────

def test_the_omnibox_opens_an_address_when_one_was_typed(omnibox):
    """An address is an address: it goes where it says."""
    answers = omnibox([
        ["https://example.com", "google"],
        ["http://example.com/page", "google"],
        ["HTTPS://Example.com/Path", "google"],
    ])
    assert [a["url"] for a in answers] == [
        "https://example.com",
        "http://example.com/page",
        "HTTPS://Example.com/Path",
    ]


def test_the_omnibox_opens_a_domain_as_an_address(omnibox):
    """A domain without a scheme is an address with https:// in front."""
    answers = omnibox([
        ["example.com", "google"],
        ["docs.python.org/3", "google"],
        ["example.com/path?q=1", "google"],
        ["  example.com  ", "google"],
    ])
    assert [a["url"] for a in answers] == [
        "https://example.com",
        "https://docs.python.org/3",
        "https://example.com/path?q=1",
        "https://example.com",
    ]


def test_the_omnibox_searches_when_what_was_typed_is_not_an_address(omnibox):
    """Words are a search, and a single word is a search too."""
    answers = omnibox([
        ["how to bake bread", "google"],
        ["conductloop", "google"],
        ["what is 3.14", "google"],
        ["", "google"],
    ])
    assert [a["url"] for a in answers] == [
        "https://www.google.com/search?q=how%20to%20bake%20bread",
        "https://www.google.com/search?q=conductloop",
        "https://www.google.com/search?q=what%20is%203.14",
        "",
    ]


def test_the_omnibox_searches_with_the_engine_the_person_chose(omnibox):
    """The three doors: the engine of the person is the engine of the search."""
    answers = omnibox([
        ["how to bake bread", "duckduckgo"],
        ["how to bake bread", "brave"],
        ["how to bake bread", "google"],
        ["how to bake bread", "not-an-engine"],
    ])
    assert [a["url"] for a in answers] == [
        "https://duckduckgo.com/?q=how%20to%20bake%20bread",
        "https://search.brave.com/search?q=how%20to%20bake%20bread",
        "https://www.google.com/search?q=how%20to%20bake%20bread",
        "https://www.google.com/search?q=how%20to%20bake%20bread",
    ]


def test_the_three_engines_are_the_ones_the_page_offers():
    """The doors of the page and the doors of the omnibox are the same."""
    for engine, base in ENGINES.items():
        assert base in SCRIPT, engine
        assert f'data-engine="{engine}"' in HTML, engine


def test_the_engine_is_kept_in_the_browser_of_the_person():
    """The choice survives the next visit, and a storage that is off is
    never a broken page: every read and every write is inside a try."""
    assert 'var ENGINE_KEY = "cl.browser.engine";' in SCRIPT
    assert re.search(r"function storedEngine\(\)\s*\{[^}]*readStorage\(ENGINE_KEY\)", SCRIPT)
    assert re.search(r"function rememberEngine\(id\)\s*\{[^}]*writeStorage\(ENGINE_KEY, id\)", SCRIPT)
    reads = re.findall(r"try \{ return localStorage\.getItem\(key\); \} catch", SCRIPT)
    writes = re.findall(r"try \{ localStorage\.setItem\(key, value\); \} catch", SCRIPT)
    assert reads and writes, "the storage of the browser is read and written defensively"
    # The default is Google: a broken value is the default, never a crash.
    assert 'var DEFAULT_ENGINE = "google";' in SCRIPT
    assert "return (value && ENGINES[value]) ? value : DEFAULT_ENGINE;" in SCRIPT


def test_the_enter_key_goes_to_the_search():
    """The key belongs to the search: the bar does not submit a form that
    goes nowhere, and the search of the start page is a real submit."""
    assert "$(\"url\").addEventListener(\"keydown\"" in SCRIPT
    assert "e.key === \"Enter\"" in SCRIPT
    assert "e.preventDefault();" in SCRIPT
    assert "$(\"startform\").addEventListener(\"submit\"" in SCRIPT


def test_the_bar_and_the_start_page_share_the_same_search():
    """One function decides what a word means: the bar and the start page
    cannot answer two different things."""
    calls = re.findall(r"normalizeInputToUrl\(", SCRIPT)
    assert len(calls) >= 3, "the bar, the start page and the function itself"
    assert "normalizeInputToUrl(raw, state.engine)" in SCRIPT


# ── 2. the start page ──────────────────────────────────────────────────────

def test_the_start_page_is_there_when_there_is_nothing_to_show():
    """The page the person lands on: the search, the engines, the
    shortcuts."""
    assert PAGE.has("section", id="start")
    assert PAGE.has("input", id="startq")
    assert PAGE.has("form", id="startform")
    assert PAGE.has("div", id="engines")
    assert PAGE.has("div", id="quick")
    # It is inside the viewport: that is where the native webviews are
    # placed, so the start page is the one they cover.
    viewport = HTML.split('id="viewport"', 1)[1]
    assert 'id="start"' in viewport


def test_the_start_page_has_the_three_engines():
    """Google, DuckDuckGo and Brave: the pills of the page."""
    for engine in ENGINES:
        assert PAGE.has("button", **{"data-engine": engine}), engine
    assert len(PAGE.find("button", **{"class": "pill"})) == 3
    # The pills are pressed: the one in use says so.
    assert "aria-pressed" in SCRIPT
    assert "pickEngine" in SCRIPT


def test_the_shortcuts_of_the_start_page_open_at_once():
    """One click and the page is open in the tab."""
    for key, url in SHORTCUTS:
        assert f'data-url="{url}"' in HTML, key
        assert f'data-i18n="browser.{key}"' in HTML, key
    assert "$(\"quick\").addEventListener(\"click\"" in SCRIPT
    assert "openAddress(item.getAttribute(\"data-url\"))" in SCRIPT


def test_the_start_page_takes_the_keyboard_when_it_appears():
    """The person writes straight away: the search of the start page is
    focused when the page comes up."""
    assert "$(\"startq\").focus()" in SCRIPT
    assert "function startVisible()" in SCRIPT
    assert "isBlank(cur) && !cur.agent" in SCRIPT


# ── 3. the page outside the desktop app ────────────────────────────────────

def test_the_page_outside_the_desktop_app_says_what_is_missing():
    """The tabs are native webviews of the desktop app. Without it there
    are none, and the page says so instead of failing on every click."""
    assert "window.__TAURI_INTERNALS__" in SCRIPT
    assert 'typeof T.invoke === "function"' in SCRIPT
    assert "showFallback" in SCRIPT
    assert "fallback_note" in HTML
    for locale in ("en", "es"):
        assert _words(locale).get("fallback_note", "").strip(), locale


def test_the_page_outside_the_desktop_app_still_searches(omnibox):
    """A search opens in a new tab of the browser that is reading the
    page: no exception, no dead button."""
    assert 'window.open(url, "_blank", "noopener")' in SCRIPT
    assert "function openOutside(url)" in SCRIPT
    # The script itself runs without a browser around it (the harness loads
    # it with no Tauri at all): if it threw, the run would have said so.
    assert omnibox([]) == []


def test_no_call_to_the_desktop_app_is_left_uncaught():
    """Every call to the app goes through one door that always answers
    with a promise, so a dead call never leaves a button stuck."""
    assert "function inv(cmd, args)" in SCRIPT
    assert "if (!hasTauri) return Promise.reject" in SCRIPT
    assert "function quietly(promise)" in SCRIPT
    assert 'window.addEventListener("unhandledrejection"' in SCRIPT


def test_a_stuck_loading_state_does_not_last_forever():
    """A page that was refused never finishes loading: the tab must not
    wait for it forever."""
    assert "function busy(tab)" in SCRIPT
    assert "tab.blocked" in SCRIPT
    assert "loadingSince" in SCRIPT


# ── 4. the words ───────────────────────────────────────────────────────────

def test_the_words_of_the_page_are_in_both_languages():
    """The same keys on both sides, the same placeholders, and no empty
    word: a key that is missing is a key on the screen."""
    en = _words("en")
    es = _words("es")
    assert set(en) == set(es), "the two dictionaries do not have the same keys"
    for key in sorted(set(en) & set(es)):
        assert en[key].strip(), key + " is empty in English"
        assert es[key].strip(), key + " is empty in Spanish"
        assert set(re.findall(r"\{(\w+)\}", en[key])) == set(re.findall(r"\{(\w+)\}", es[key])), key


def test_the_new_words_of_the_start_page_are_written_in_both_languages():
    """The start page and the fallback say something in the language of
    the person."""
    en = _words("en")
    es = _words("es")
    for key in NEW_WORDS:
        assert key in en, key + " is missing in English"
        assert key in es, key + " is missing in Spanish"
        assert en[key].strip() and es[key].strip(), key


def test_every_word_the_page_asks_for_is_written():
    """Every key the page marks with data-i18n is in the dictionary of
    both languages: a key on the screen is a page that is not translated."""
    en = _words("en")
    es = _words("es")
    for key in _marked_keys():
        name = key.split(".", 1)[1] if key.startswith("browser.") else key
        assert name in en, key + " is not in the English dictionary"
        assert name in es, key + " is not in the Spanish dictionary"


# ── 5. the strict policy ───────────────────────────────────────────────────

def test_the_page_ships_no_inline_code():
    """No inline <script>, no style= and no onclick=: the script and the
    styles are files of their own, so the strict policy of the server has
    nothing to allow."""
    assert PAGE.inline_scripts == 0
    assert PAGE.style_blocks == 0
    assert PAGE.style_attrs == 0
    assert PAGE.handlers == []
    assert PAGE.has("script", src="/browser.js")
    assert PAGE.has("link", href="/browser.css")
    # The script itself has no inline handler and no inline style either.
    assert not re.search(r"""\bon[a-z]{3,}\s*=\s*(?:\\?["']|\\?&quot;)""", SCRIPT, re.I)
    assert not re.search(r"""\sstyle\s*=\s*\\?["']""", SCRIPT)
    assert not re.search(r"""setAttribute\(\s*['"](?:style|on[a-z]+)['"]""", SCRIPT, re.I)
    # And the stylesheet asks for nothing outside the local server.
    assert not re.search(r"""(?:url\(\s*['"]?|@import\s+['"]?)\s*(?:https?:|wss?:)?//""", STYLE, re.I)


def test_the_page_asks_for_files_that_are_there():
    """A script or a style that is not there is a page that does nothing."""
    for tag, value in PAGE.tags:
        if tag == "script" and value.get("src"):
            assert (WEB / value["src"].lstrip("/")).is_file(), value["src"]
        if tag == "link" and value.get("href", "").endswith(".css"):
            assert (WEB / value["href"].lstrip("/")).is_file(), value["href"]
    assert (WEB / "browser.js").is_file()
    assert (WEB / "browser.css").is_file()

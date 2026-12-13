"""The quick bookmarks and the last searches of the bar of /browser.

The research of a person is a trail: the page that is worth keeping, the
query that was worth repeating, the address that took five minutes to
find. Until now that trail was only in the head of the person (and in the
twelve entries of the history of the start page, which is a page that is
not on screen when a page is open).

What is checked here:

* the star next to the address bar saves the page that is open and takes
  it away again, and the bookmarks live in the browser of the person
  under a key of their own (never on the server);
* the strip under the bar shows the bookmarks and the last searches (eight
  at the most), one click opens them and one click clears them;
* the page speaks the language of the person: the two dictionaries have
  exactly the same words, and none of them is empty;
* the page ships no inline code: the strict policy of the server
  (script-src 'self', style-src 'self') allows none of it;
* the route of the page answers 200 (a page that does not open is a page
  nobody sees).

The samples are made up on purpose: no real name, no real path.

    pytest tests/test_browser_bookmarks_ui.py -q
"""
from __future__ import annotations

import json
import os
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

HTML = (WEB / "browser.html").read_text(encoding="utf-8")
SCRIPT = (WEB / "browser.js").read_text(encoding="utf-8")
STYLE = (WEB / "browser.css").read_text(encoding="utf-8")

NODE = shutil.which("node")

# The keys of the browser of the person: two keys of their own, with the
# name of the app in them, so they never collide with the other pages.
BOOKMARKS_KEY = "cl.browser.quickbookmarks.v1"
RECENT_KEY = "cl.browser.quickrecent.v1"

# How many of them are kept: the strip is a memory of the window, not an
# archive.
BOOKMARKS_MAX = 12
RECENT_MAX = 8

# The words of the quick bar, in both languages.
QUICK_WORDS = (
    "qbm_title",
    "qbm_title_saved",
    "qbm_label",
    "qbm_remove",
    "qbm_added",
    "qbm_removed",
    "qbm_no_page",
    "qbm_full",
    "qrecent_label",
    "qrecent_clear",
    "qrecent_cleared",
)


# ── reading the source ──────────────────────────────────────────────────────

class _Page(HTMLParser):
    """The elements of the page, with their attributes."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags = []
        self.inline_scripts = 0
        self.style_blocks = 0
        self.handlers = []
        self.style_attrs = 0

    def handle_starttag(self, tag, attrs):
        a = {}
        for k, v in attrs:
            a[k.lower()] = v or ""
        self.tags.append((tag, a))
        if tag == "script" and "src" not in a:
            self.inline_scripts += 1
        if tag == "style":
            self.style_blocks += 1
        for k in a:
            if k.startswith("on"):
                self.handlers.append(k)
            elif k == "style":
                self.style_attrs += 1

    def has(self, tag: str, **attrs: str) -> bool:
        return any(t == tag and all(a.get(k) == v for k, v in attrs.items())
                   for t, a in self.tags)

    def find(self, tag: str, **attrs: str) -> list:
        return [a for t, a in self.tags if t == tag and all(a.get(k) == v for k, v in attrs.items())]


PAGE = _Page()
PAGE.feed(HTML)
PAGE.close()


def _words(locale: str) -> dict:
    """The words of the page of the browser, in one language."""
    data = json.loads((I18N / ("browser." + locale + ".json")).read_text(encoding="utf-8"))
    return data["browser"]


# ── the star and the strip are in the page ──────────────────────────────────

def test_the_star_is_next_to_the_address_bar():
    """The star that saves the page is in the bar, next to the address."""
    assert PAGE.has("button", id="qbm"), "the star of the bookmarks is not in the page"
    bar = HTML.split('id="bar"', 1)[1].split("</div>", 1)[0]
    assert 'id="url"' in bar and 'id="qbm"' in bar, "the star is not next to the address bar"
    assert bar.index('id="url"') < bar.index('id="qbm"'), "the star is not next to the address bar"


def test_the_quick_bar_is_under_the_address_bar():
    """The strip of the bookmarks and of the last searches is in the page."""
    assert PAGE.has("div", id="quickbar")
    assert PAGE.has("div", id="qbmlist")
    assert PAGE.has("div", id="qbrecentlist")
    assert PAGE.has("button", id="qrecentclear")
    assert HTML.index('id="bar"') < HTML.index('id="quickbar"'), "the strip is not under the bar"


def test_the_words_of_the_quick_bar_are_asked_to_the_translator():
    """A word that is not asked for is a word the page does not show."""
    for key in ("browser.qbm_label", "browser.qrecent_label", "browser.qrecent_clear"):
        assert ('data-i18n="' + key + '"') in HTML, key


# ── the bookmarks and the last searches live in the browser ────────────────

def test_the_bookmarks_and_the_last_searches_have_a_key_of_their_own():
    """Two keys with the name of the app in them, and nothing of the other
    pages: the bookmarks of the person are theirs."""
    assert ('var QUICK_BOOKMARKS_KEY = "' + BOOKMARKS_KEY + '";') in SCRIPT
    assert ('var QUICK_RECENT_KEY = "' + RECENT_KEY + '";') in SCRIPT
    for key in (BOOKMARKS_KEY, RECENT_KEY):
        assert key.startswith("cl.browser."), key
        assert re.fullmatch(r"[a-z0-9.]+", key), key


def test_the_strip_keeps_eight_searches_and_twelve_bookmarks():
    """The strip is a memory of the window: it stops before it fills the
    window."""
    assert ("var QUICK_BOOKMARKS_MAX = " + str(BOOKMARKS_MAX) + ";") in SCRIPT
    assert ("var QUICK_RECENT_MAX = " + str(RECENT_MAX) + ";") in SCRIPT


def test_the_bookmarks_are_kept_in_the_browser_and_never_on_the_server():
    """The bookmarks of the person live in the browser of the person."""
    assert re.search(r"function writeQuickBookmarks\(list\) \{[^}]*localStorage\.setItem\(QUICK_BOOKMARKS_KEY",
                     SCRIPT)
    assert re.search(r"function writeQuickRecent\(list\) \{[^}]*localStorage\.setItem\(QUICK_RECENT_KEY",
                     SCRIPT)
    for forbidden in ("/api/bookmarks", "/api/browser/bookmarks"):
        assert forbidden not in SCRIPT, forbidden


def test_the_bookmark_opens_the_page_with_one_click():
    """One click and the page is open again."""
    assert '$("qbmlist").addEventListener("click"' in SCRIPT
    assert '$("qbrecentlist").addEventListener("click"' in SCRIPT
    assert 'openAddress(item.getAttribute("data-url"))' in SCRIPT


def test_the_last_searches_are_cleared_with_one_click_in_the_page():
    """One click and the trail of the research is gone."""
    assert '$("qrecentclear").addEventListener("click"' in SCRIPT
    assert "clearQuickRecent();" in SCRIPT


def test_the_star_says_if_the_page_that_is_open_is_a_bookmark():
    """The star says what it is going to do, and the screen reader hears
    it too."""
    assert 'btn.setAttribute("aria-pressed"' in SCRIPT
    assert "paintQuickBookmarkButton" in SCRIPT
    assert '$("qbm").addEventListener("click"' in SCRIPT


def test_the_styles_of_the_quick_bar_live_in_the_stylesheet():
    """The look of the strip is in browser.css, never in the page."""
    for selector in ("#quickbar", ".qb-list", ".qb-item", ".qb-open", ".qb-clear", "#bar button.qbm"):
        assert selector in STYLE, selector


# ── the two languages say the same ──────────────────────────────────────────

def test_the_two_languages_have_exactly_the_same_words():
    """A word in one language and not in the other is a word nobody reads."""
    en = _words("en")
    es = _words("es")
    assert set(en) == set(es), "the two dictionaries do not have the same keys"


def test_the_words_of_the_quick_bar_are_written_in_both_languages():
    """Every word of the quick bar is in the two dictionaries."""
    en = _words("en")
    es = _words("es")
    for key in QUICK_WORDS:
        assert key in en, key + " is missing in English"
        assert key in es, key + " is missing in Spanish"
        assert en[key].strip(), key + " is empty in English"
        assert es[key].strip(), key + " is empty in Spanish"


def test_the_words_of_the_quick_bar_say_the_same_in_both_languages():
    """The same placeholders in the two languages: a sentence that fills
    a name in one and not in the other shows the placeholder itself."""
    en = _words("en")
    es = _words("es")
    for key in QUICK_WORDS:
        assert set(re.findall(r"\{(\w+)\}", en[key])) == set(re.findall(r"\{(\w+)\}", es[key])), key


def test_the_words_of_the_quick_bar_are_not_the_key_itself():
    """A word that is the key itself is a word nobody reads."""
    for locale in ("en", "es"):
        words = _words(locale)
        for key in QUICK_WORDS:
            assert words[key] != "browser." + key, key


# ── the script of the page, run ────────────────────────────────────────────

# A page without a browser: enough of a DOM for the script of /browser to
# run, and the storage of the browser to be broken on purpose.
DOM = """
var elements = {};
function fakeElement(id) {
  var attrs = {};
  var el = {
    id: id,
    value: "",
    hidden: false,
    disabled: false,
    title: "",
    className: "",
    tagName: "",
    children: [],
    classList: {
      add: function () {},
      remove: function () {},
      toggle: function () {},
      contains: function () { return false; }
    },
    addEventListener: function () {},
    removeEventListener: function () {},
    setAttribute: function (k, v) { attrs[k] = String(v); },
    getAttribute: function (k) {
      return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null;
    },
    querySelectorAll: function () { return []; },
    appendChild: function (child) { el.children.push(child); return child; },
    removeChild: function (child) {
      var i = el.children.indexOf(child);
      if (i >= 0) el.children.splice(i, 1);
      return child;
    },
    contains: function () { return true; },
    closest: function () { return null; },
    focus: function () {},
    blur: function () {},
    select: function () {},
    getBoundingClientRect: function () { return { left: 0, top: 0, width: 900, height: 600 }; }
  };
  var text = "";
  Object.defineProperty(el, "textContent", {
    get: function () { return text; },
    set: function (v) {
      text = v == null ? "" : String(v);
      if (text === "") el.children.length = 0;
    }
  });
  return el;
}
global.window = global;
global.addEventListener = function () {};
global.document = {
  readyState: "complete",
  activeElement: null,
  getElementById: function (id) {
    if (!elements[id]) elements[id] = fakeElement(id);
    return elements[id];
  },
  createElement: function (tag) {
    var el = fakeElement("");
    el.tagName = tag;
    return el;
  },
  querySelector: function () { return null; },
  addEventListener: function () {}
};
global.localStorage = (function () {
  var store = {};
  var broken = false;
  return {
    getItem: function (k) {
      if (broken) throw new Error("storage off");
      return Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null;
    },
    setItem: function (k, v) {
      if (broken) throw new Error("storage off");
      store[k] = String(v);
    },
    removeItem: function (k) {
      if (broken) throw new Error("storage off");
      delete store[k];
    },
    breakIt: function () { broken = true; },
    dump: function () { return store; }
  };
})();
global.location = { reload: function () {} };
global.fetch = function () {
  return Promise.resolve({ ok: true, json: function () { return Promise.resolve({}); } });
};
process.on("unhandledRejection", function (e) {
  process.stderr.write("unhandled rejection: " + ((e && e.stack) || String(e)) + "\\n");
  process.exit(3);
});
"""

HARNESS = DOM + """
require(__SCRIPT__);
var api = global.clBrowser;
if (!api) {
  process.stderr.write("the script of /browser did not run\\n");
  process.exit(4);
}
var steps = __STEPS__;
var out = [];
steps.forEach(function (step) {
  var action = step[0];
  if (action === "toggle") out.push(api.toggleQuickBookmark(step[1], step[2]));
  else if (action === "read") out.push(api.readQuickBookmarks());
  else if (action === "remove") out.push(api.removeQuickBookmark(step[1]));
  else if (action === "recent") { api.rememberQuickRecent(step[1], step[2]); out.push("remembered"); }
  else if (action === "readrecent") out.push(api.readQuickRecent());
  else if (action === "clearrecent") { api.clearQuickRecent(); out.push("cleared"); }
  else if (action === "dump") out.push(global.localStorage.dump());
  else if (action === "break") { global.localStorage.breakIt(); out.push("broken"); }
  else if (action === "keys") out.push([api.quickBookmarksKey, api.quickRecentKey,
                                     api.quickBookmarksLimit, api.quickRecentLimit]);
});
process.stdout.write(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def quick(tmp_path_factory):
    """The quick bar of the person, after a list of steps."""
    if not NODE:
        if os.environ.get("CI"):
            pytest.fail("node is required in CI to run the script of the page")
        pytest.skip("node is not installed")

    def ask(steps: list) -> list:
        path = tmp_path_factory.mktemp("quick") / "harness.js"
        path.write_text(
            HARNESS.replace("__SCRIPT__", json.dumps(str(WEB / "browser.js")))
            .replace("__STEPS__", json.dumps(steps)),
            encoding="utf-8",
        )
        done = subprocess.run([NODE, str(path)], capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, "the script of /browser did not run:\n" + done.stderr
        return json.loads(done.stdout)

    return ask


def _titles(items: list) -> list:
    """The names of the items of a list of the quick bar."""
    return [str(item.get("title") or item.get("text") or "") for item in items]


def _urls(items: list) -> list:
    """The addresses of the items of a list of the quick bar."""
    return [str(item.get("url") or "") for item in items]


def test_the_star_saves_the_page_and_takes_it_away(quick):
    """One click saves the page, one click more takes it out."""
    out = quick([
        ["toggle", "https://example.com/research", "Research"],
        ["read"],
        ["toggle", "https://example.com/research", "Research"],
        ["read"],
    ])
    assert out[0]["ok"] and out[0]["added"] is True, out[0]
    assert _titles(out[1]) == ["Research"], out[1]
    assert _urls(out[1]) == ["https://example.com/research"], out[1]
    assert out[2]["ok"] and out[2]["added"] is False, out[2]
    assert out[3] == [], out[3]


def test_the_bookmarks_are_kept_in_the_browser_of_the_person(quick):
    """The bookmarks live in the browser, under a key of their own."""
    out = quick([
        ["toggle", "https://example.com/research", "Research"],
        ["dump"],
    ])
    stored = out[1]
    assert BOOKMARKS_KEY in stored, stored
    kept = json.loads(stored[BOOKMARKS_KEY])
    assert _titles(kept) == ["Research"], kept
    assert _urls(kept) == ["https://example.com/research"], kept


def test_a_bookmark_without_a_name_takes_the_name_of_its_host(quick):
    """A page without a title of its own is named after its host."""
    out = quick([
        ["toggle", "https://example.com/research", ""],
        ["read"],
    ])
    assert _titles(out[1]) == ["example.com"], out[1]


def test_the_bookmarks_stop_at_twelve(quick):
    """The strip of the bookmarks is short: it stops before it fills the
    window."""
    steps = [["toggle", "https://example.com/" + str(i), "Page " + str(i)]
             for i in range(BOOKMARKS_MAX + 2)]
    out = quick(steps + [["read"]])
    assert out[BOOKMARKS_MAX]["ok"] is False, out[BOOKMARKS_MAX]
    assert out[BOOKMARKS_MAX]["error"] == "full", out[BOOKMARKS_MAX]
    assert len(out[-1]) == BOOKMARKS_MAX, len(out[-1])


def test_the_last_searches_are_the_last_eight(quick):
    """The strip of the last searches keeps eight, the newest first."""
    steps = [["recent", "query " + str(i), "https://example.com/" + str(i)]
             for i in range(RECENT_MAX + 3)]
    out = quick(steps + [["readrecent"]])
    kept = out[-1]
    assert len(kept) == RECENT_MAX, len(kept)
    newest = "https://example.com/" + str(RECENT_MAX + 2)
    assert _urls(kept)[0] == newest, kept[0]


def test_the_last_searches_are_cleared_with_one_click(quick):
    """One click and the trail of the research is gone."""
    out = quick([
        ["recent", "a query", "https://example.com/a"],
        ["clearrecent"],
        ["readrecent"],
        ["dump"],
    ])
    assert out[2] == [], out[2]
    assert RECENT_KEY not in out[3], out[3]


def test_a_broken_storage_is_an_empty_bar_and_not_a_broken_page(quick):
    """A private window (a storage that is off) is an empty strip, never a
    page that breaks."""
    out = quick([
        ["break"],
        ["toggle", "https://example.com/research", "Research"],
        ["read"],
        ["recent", "a query", "https://example.com/a"],
        ["readrecent"],
        ["clearrecent"],
    ])
    assert out[1]["ok"] is False and out[1]["error"] == "storage", out[1]
    assert out[2] == [], out[2]
    assert out[4] == [], out[4]


def test_the_keys_and_the_limits_are_the_ones_of_the_page(quick):
    """The keys and the limits are the ones the page says they are."""
    out = quick([["keys"]])
    keys, limits = out[0][:2], out[0][2:]
    assert keys == [BOOKMARKS_KEY, RECENT_KEY], keys
    assert limits == [BOOKMARKS_MAX, RECENT_MAX], limits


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
    data_dir = tmp_path_factory.mktemp("browser-quick")
    db_path = data_dir / "quick.db"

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
        yield "http://127.0.0.1:" + str(port)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        patch.undo()


def _get(base: str, path: str, timeout: float = 15.0):
    """(status, body, content-type) of a GET."""
    request = urllib.request.Request(base + path)
    request.add_header("Accept-Language", "en")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read(), response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers.get("Content-Type", "")


def test_the_browser_page_answers_200(base_url):
    """The page of the browser opens: 200 and a document."""
    status, body, content_type = _get(base_url, "/browser")
    assert status == 200, "/browser answered " + str(status)
    assert "html" in content_type.lower(), content_type
    text = body.decode("utf-8", "replace")
    assert "<html" in text.lower(), "/browser is not an HTML document"
    assert "Traceback (most recent call last)" not in text


def test_the_page_that_is_served_carries_the_quick_bar(base_url):
    """The page the server sends is the page with the star and the strip."""
    status, body, _ = _get(base_url, "/browser")
    assert status == 200
    text = body.decode("utf-8", "replace")
    for needle in ('id="qbm"', 'id="quickbar"', 'id="qbmlist"',
                   'id="qbrecentlist"', 'id="qrecentclear"'):
        assert needle in text, needle


def test_the_assets_of_the_page_are_served(base_url):
    """A script or a style that is not there is a page without a bar."""
    for asset, kind in (("/browser.js", "javascript"), ("/browser.css", "css")):
        status, body, ctype = _get(base_url, asset)
        assert status == 200, asset + " answered " + str(status)
        assert kind in ctype.lower(), asset + " answered " + ctype
        assert body.strip(), asset + " is served empty"


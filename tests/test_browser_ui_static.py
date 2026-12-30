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
* the window takes the keys everybody already knows: ⌘L takes the
  address bar, ⌘T opens a tab with the cursor in the search of the start
  page and ⌘R reloads the tab that is open;
* the recent searches of the person are kept in the browser (twelve at
  most), offered again on the start page as chips that open the page at
  once, and taken away with one click — and a storage that is off is an
  empty list, never a broken page;
* the shortcuts of the person (their own quick doors on the start page)
  can be added and taken away, only http(s) addresses are kept, the list
  stops at sixteen, and the form that adds one is a real dialog for the
  screen reader and for the keyboard (Escape closes it);
* the page that is open becomes a lead of the Mini-CRM with one click: the
  door is in the bar, it is grey when there is no page of the web to save,
  the request goes to /api/leads with the name of the page, its address and
  the place it came from, and a server that says no is not a silent page;
* the address of the page that is open goes to the clipboard of the person
  with one click (and a browser that has no clipboard of its own is not a
  broken page: the old way of copying is the fallback);
* the window of the browser gets smaller instead of breaking: in a narrow
  pane the bar wraps, the start page adapts and the sheets fit the window;
* the window takes ⌘W too: the tab that is open goes away, and with no
  tab at all the key is left to the browser that is reading the page;
* the page opened in a plain browser (no desktop app, no native tabs)
  says what is missing and still searches, instead of throwing on every
  click;
* the page ships no inline code at all — the script and the styles are
  files of their own — so the strict policy of the server has nothing to
  allow;
* the words of the page are in the dictionary, in English and in Spanish,
  with the same keys on both sides.

The logic of the omnibox and of the recent searches is not read but run:
the script of the page is loaded in node with a page that has no browser
around it, and the answers are the ones a person would get.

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

# The words of the recent searches and of the line of keys, in both
# languages.
HISTORY_WORDS = (
    "history_title",
    "history_clear",
    "history_cleared",
    "shortcuts_label",
    "shortcuts_address",
    "shortcuts_new_tab",
    "shortcuts_reload",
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


def _full_dictionary(locale: str) -> dict:
    """The whole dictionary of the page, with the name of the page in it
    (the translator looks the words up by their full name)."""
    return json.loads((I18N / f"browser.{locale}.json").read_text(encoding="utf-8"))


def _marked_keys() -> list[str]:
    """The words the page asks the translator for."""
    return sorted({key for key in re.findall(r"""data-i18n(?!-pages\b)(?:-[a-z]+)?\s*=\s*["']([^"']*)["']""", HTML) if key})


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


# ── the script of the page, run ────────────────────────────────────────────

# A page without a browser: enough of a DOM for the script of /browser to
# run, and the pure parts of the omnibox to be asked. The script is loaded
# as it is served: if it needs a browser to survive, the run says so.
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
// A storage of the browser that works: the recent searches of the person
// are kept in it. It can be broken on purpose (a private window, a locked
// profile) to see that the page survives it.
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

# The same page, asked about the recent searches: the steps are read one
# after the other and every answer is written down.
HISTORY_HARNESS = DOM + """
require(__SCRIPT__);
var api = global.clBrowser;
if (!api) {
  process.stderr.write("the script of /browser did not leave its API on the window\\n");
  process.exit(4);
}
var steps = __STEPS__;
var out = [];
steps.forEach(function (step) {
  var action = step[0];
  if (action === "remember") api.rememberVisit(step[1], step[2]);
  else if (action === "clear") api.clearHistory();
  else if (action === "read") out.push(api.readHistory());
  else if (action === "dump") out.push(global.localStorage.dump());
  else if (action === "break") global.localStorage.breakIt();
  else if (action === "limit") out.push(api.historyLimit);
  else if (action === "key") out.push(api.historyKey);
});
process.stdout.write(JSON.stringify(out));
"""

# The same page, asked about the shortcuts of the person: the steps are
# read one after the other and every answer is written down.
BOOKMARKS_HARNESS = DOM + """
require(__SCRIPT__);
var api = global.clBrowser;
if (!api) {
  process.stderr.write("the script of /browser did not leave its API on the window\\n");
  process.exit(4);
}
var steps = __STEPS__;
var out = [];
steps.forEach(function (step) {
  var action = step[0];
  if (action === "add") out.push(api.addBookmark(step[1], step[2]));
  else if (action === "read") out.push(api.readBookmarks());
  else if (action === "remove") out.push(api.removeBookmark(step[1]));
  else if (action === "normalize") out.push(api.normalizeBookmarkUrl(step[1]));
  else if (action === "dump") out.push(global.localStorage.dump());
  else if (action === "break") global.localStorage.breakIt();
  else if (action === "limit") out.push(api.bookmarksLimit);
  else if (action === "key") out.push(api.bookmarksKey);
});
process.stdout.write(JSON.stringify(out));
"""

# The same page, asked about the keys: the desktop app is faked (the tabs
# are native webviews of the app) and the key is pressed. The calls the
# page makes to the app are written down.
KEYS_HARNESS = DOM + """
global.calls = [];
global.__TAURI_INTERNALS__ = {
  invoke: function (cmd, args) {
    global.calls.push({ cmd: cmd, args: args || {} });
    if (cmd === "browser_list") {
      return Promise.resolve({ tabs: __TABS__, active: __ACTIVE__ });
    }
    return Promise.resolve({});
  }
};
// The tabs of the app are experimental: the person turns them on once.
global.localStorage.setItem("cl.browser.experimental", "1");
require(__SCRIPT__);
var api = global.clBrowser;
if (!api) {
  process.stderr.write("the script of /browser did not leave its API on the window\\n");
  process.exit(4);
}
setTimeout(function () {
  var prevented = 0;
  if (__DIALOG__) api.openBookmarkDialog();
  api.onKeyDown({
    key: "w", metaKey: true, ctrlKey: false, altKey: false, shiftKey: false,
    preventDefault: function () { prevented++; }
  });
  setTimeout(function () {
    var closed = global.calls.filter(function (c) { return c.cmd === "browser_close"; });
    process.stdout.write(JSON.stringify({ closed: closed, prevented: prevented }));
    process.exit(0);
  }, 40);
}, 120);
"""

# The same page, asked about the lead the page that is open would become:
# the guard of the address (which pages are prospects) and the request the
# button sends to the Mini-CRM. The server of the app is faked and every
# call it receives is written down.
LEAD_HARNESS = DOM + """
// The words of the page: the key and what it was given, so the test can
// see which word the page wrote.
global._i18n = {
  t: function (key, vars) {
    return vars ? key + " " + JSON.stringify(vars) : key;
  },
  ready: function () { return Promise.resolve(); },
  onLocaleChange: function () { }
};
global.calls = [];
global.fetch = function (url, opts) {
  var path = String(url);
  global.calls.push({
    url: path,
    method: (opts && opts.method) || "GET",
    body: (opts && opts.body) || null
  });
  if (path === "/api/leads" && __MODE__ === "offline") {
    return Promise.reject(new Error("the server is not there"));
  }
  if (path === "/api/leads" && __MODE__ === "error") {
    return Promise.resolve({
      ok: false,
      status: 400,
      json: function () { return Promise.resolve({ ok: false, error: "name_required" }); }
    });
  }
  return Promise.resolve({
    ok: true,
    json: function () { return Promise.resolve({ ok: true, lead: { id: 1 } }); }
  });
};
// The desktop app is faked when there is a tab: the page that is open is
// the tab that is active. Without a tab there is no desktop app at all
// and the page that is open is the one in the bar.
var TAB = __TAB__;
if (TAB) {
  global.__TAURI_INTERNALS__ = {
    invoke: function (cmd, args) {
      if (cmd === "browser_list") {
        return Promise.resolve({ tabs: [TAB], active: TAB.id });
      }
      return Promise.resolve({});
    }
  };
  global.localStorage.setItem("cl.browser.experimental", "1");
}
require(__SCRIPT__);
var api = global.clBrowser;
if (!api) {
  process.stderr.write("the script of /browser did not leave its API on the window\\n");
  process.exit(4);
}
// The guard: what each address would become (null when it is not a
// prospect at all).
var targets = __TARGETS__.map(function (t) { return api.leadFor(t[0], t[1]); });
setTimeout(function () {
  // The person writes an address in the bar (outside the desktop app
  // there are no tabs, so the bar is the page that is open).
  if (!TAB) global.document.getElementById("url").value = __ADDRESS__;
  api.saveActivePageAsLead().then(function (saved) {
    var lead = global.calls.filter(function (c) { return c.url === "/api/leads"; });
    process.stdout.write(JSON.stringify({
      targets: targets,
      saved: saved,
      lead: lead,
      message: global.document.getElementById("msg").textContent,
      grey: global.document.getElementById("savelead").disabled
    }));
    process.exit(0);
  }).catch(function (e) {
    process.stderr.write("the click on the button failed: " + ((e && e.stack) || String(e)) + "\\n");
    process.exit(5);
  });
}, 60);
"""


# The same page, asked about the QA check of the page that is open: the
# request it sends and the report it paints. The page of make-up keeps the
# listeners of every element, so the click on the door of the QA check can
# be delivered as the browser delivers it.
QA_DOM = """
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
    listeners: {},
    classList: {
      add: function () {},
      remove: function () {},
      toggle: function () {},
      contains: function () { return false; }
    },
    addEventListener: function (type, fn) {
      el.listeners[type] = el.listeners[type] || [];
      el.listeners[type].push(fn);
    },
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
    focus: function () { global.focused = id; },
    blur: function () {},
    select: function () {},
    getBoundingClientRect: function () { return { left: 0, top: 0, width: 900, height: 600 }; }
  };
  var text = "";
  Object.defineProperty(el, "textContent", {
    get: function () {
      if (text) return text;
      return el.children.map(function (child) { return child.textContent; }).join(" ");
    },
    set: function (v) {
      text = v == null ? "" : String(v);
      if (text === "") el.children.length = 0;
    }
  });
  return el;
}
global.window = global;
global.addEventListener = function () {};
global.documentListeners = {};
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
  addEventListener: function (type, fn) {
    global.documentListeners[type] = global.documentListeners[type] || [];
    global.documentListeners[type].push(fn);
  }
};
// The storage of the browser: the recent searches and the shortcuts of the
// person live in it.
global.localStorage = (function () {
  var store = {};
  return {
    getItem: function (k) {
      return Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null;
    },
    setItem: function (k, v) { store[k] = String(v); },
    removeItem: function (k) { delete store[k]; }
  };
})();
global.location = { reload: function () {} };
global.calls = [];
// The server of the app: it answers what the test tells it to, and it
// remembers what it was asked.
global.fetch = function (url, opts) {
  var path = String(url);
  global.calls.push({
    url: path,
    method: (opts && opts.method) || "GET",
    body: (opts && opts.body) || null
  });
  if (path === "/api/workflows/check-url") {
    if (__MODE__ === "offline") return Promise.reject(new Error("the server is not there"));
    if (__MODE__ === "refused") {
      return Promise.resolve({
        ok: false,
        status: 400,
        json: function () { return Promise.resolve(__REPORT__); }
      });
    }
    return Promise.resolve({
      ok: true,
      status: 200,
      json: function () { return Promise.resolve(__REPORT__); }
    });
  }
  return Promise.resolve({
    ok: true,
    status: 200,
    json: function () { return Promise.resolve({}); }
  });
};
// The words of the page: the dictionary of the page, looked up by the full
// name of the key.
global._i18n = {
  t: function (key, vars) {
    var word = key.split(".").reduce(function (o, k) {
      return o == null ? undefined : o[k];
    }, __WORDS__);
    if (word === undefined) return key;
    if (vars) {
      word = word.replace(/\\{(\\w+)\\}/g, function (m, k) { return vars[k]; });
    }
    return word;
  },
  ready: function () { return Promise.resolve(); },
  onLocaleChange: function () { }
};
process.on("unhandledRejection", function (e) {
  process.stderr.write("unhandled rejection: " + ((e && e.stack) || String(e)) + "\\n");
  process.exit(3);
});
"""

# The same page, asked about the QA check: the person writes an address in
# the bar, clicks the door of the check, and the report is read.
QA_HARNESS = QA_DOM + """
require(__SCRIPT__);
var api = global.clBrowser;
if (!api) {
  process.stderr.write("the script of /browser did not leave its API on the window\\n");
  process.exit(4);
}
// The person writes an address in the bar: the doors of the bar light up.
var bar = global.document.getElementById("url");
bar.value = __ADDRESS__;
if (bar.listeners["input"]) bar.listeners["input"][0]();
var button = global.document.getElementById("qa");
var grey = button.disabled;
// The click on the door of the QA check.
if (button.listeners["click"]) button.listeners["click"][0]();
setTimeout(function () {
  var modal = global.document.getElementById("qa-modal");
  var result = global.document.getElementById("qa-result");
  var opened = !modal.hidden;
  // The Escape key closes the sheet of the report.
  var prevented = 0;
  var escape = { key: "Escape", preventDefault: function () { prevented++; } };
  (global.documentListeners["keydown"] || []).forEach(function (fn) { fn(escape); });
  process.stdout.write(JSON.stringify({
    calls: global.calls.filter(function (c) { return c.url === "/api/workflows/check-url"; }),
    grey: grey,
    disabled: button.disabled,
    open: opened,
    closed: modal.hidden,
    prevented: prevented,
    status: global.document.getElementById("qa-status").textContent,
    latency: global.document.getElementById("qa-latency").textContent,
    title: global.document.getElementById("qa-title").textContent,
    result: result.textContent,
    message: global.document.getElementById("msg").textContent
  }));
  process.exit(0);
}, 80);
"""


# The same page, asked about the clipboard: the address of the page that is
# open goes to the clipboard with one click. The clipboard of the browser is
# faked (it can work, refuse, or not exist at all) and everything that is
# copied is written down.
COPY_DOM = QA_DOM + """
// The clipboard of the browser: it works, it refuses, or there is none at
// all. Everything that is copied is written down.
global.copied = [];
var clipboard = {
  writeText: function (text) {
    if (__CLIPBOARD__ === "refuses" || __CLIPBOARD__ === "closed") {
      return Promise.reject(new Error("the clipboard is off"));
    }
    global.copied.push(String(text));
    return Promise.resolve();
  }
};
Object.defineProperty(global, "navigator", {
  value: __CLIPBOARD__ === "missing" ? {} : { clipboard: clipboard },
  configurable: true,
  writable: true
});
// The body of the page: the old way of copying needs a box to put the
// address in.
global.document.body = {
  children: [],
  appendChild: function (el) { this.children.push(el); return el; },
  removeChild: function (el) {
    var i = this.children.indexOf(el);
    if (i >= 0) this.children.splice(i, 1);
    return el;
  }
};
// The old way of copying: the browser copies what is selected.
global.document.execCommand = function (cmd) {
  if (cmd !== "copy") return false;
  if (__CLIPBOARD__ === "closed") return false;
  var box = global.document.body.children[global.document.body.children.length - 1];
  if (!box) return false;
  global.copied.push(String(box.value));
  return true;
};
"""

# The same page, asked about the clipboard: the person writes an address in
# the bar, clicks the door of the clipboard, and what was copied is read.
COPY_HARNESS = COPY_DOM + """
require(__SCRIPT__);
var api = global.clBrowser;
if (!api) {
  process.stderr.write("the script of /browser did not run\\n");
  process.exit(4);
}
// The person writes an address in the bar: the door of the clipboard
// lights up.
var bar = global.document.getElementById("url");
bar.value = __ADDRESS__;
if (bar.listeners["input"]) bar.listeners["input"][0]();
var button = global.document.getElementById("copyurl");
var grey = button.disabled;
// The click on the door of the clipboard.
if (button.listeners["click"]) button.listeners["click"][0]();
setTimeout(function () {
  process.stdout.write(JSON.stringify({
    copied: global.copied,
    grey: grey,
    label: button.textContent,
    disabled: button.disabled,
    message: global.document.getElementById("msg").textContent
  }));
  process.exit(0);
}, 120);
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


@pytest.fixture(scope="module")
def history(tmp_path_factory):
    """The recent searches of the person, after a list of steps.

    The steps are what the page does: "remember" a search, "clear" the
    list, "read" what is kept, "dump" the storage of the browser and
    "break" the storage (a private window, a locked profile).
    """
    if not NODE:
        if os.environ.get("CI"):
            pytest.fail("node is required in CI to run the script of the page")
        pytest.skip("node is not installed")

    def ask(steps: list[list[str]]) -> list:
        path = tmp_path_factory.mktemp("history") / "harness.js"
        path.write_text(
            HISTORY_HARNESS.replace("__SCRIPT__", json.dumps(str(WEB / "browser.js")))
            .replace("__STEPS__", json.dumps(steps)),
            encoding="utf-8",
        )
        done = subprocess.run([NODE, str(path)], capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, "the script of /browser did not run:\n" + done.stderr
        return json.loads(done.stdout)

    return ask


@pytest.fixture(scope="module")
def bookmarks(tmp_path_factory):
    """The shortcuts of the person, after a list of steps.

    The steps are what the page does: "add" a shortcut, "read" what is
    kept, "remove" one, "normalize" an address, "dump" the storage of
    the browser and "break" the storage (a private window, a locked
    profile).
    """
    if not NODE:
        if os.environ.get("CI"):
            pytest.fail("node is required in CI to run the script of the page")
        pytest.skip("node is not installed")

    def ask(steps: list[list[str]]) -> list:
        path = tmp_path_factory.mktemp("bookmarks") / "harness.js"
        path.write_text(
            BOOKMARKS_HARNESS.replace("__SCRIPT__", json.dumps(str(WEB / "browser.js")))
            .replace("__STEPS__", json.dumps(steps)),
            encoding="utf-8",
        )
        done = subprocess.run([NODE, str(path)], capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, "the script of /browser did not run:\n" + done.stderr
        return json.loads(done.stdout)

    return ask


@pytest.fixture(scope="module")
def keys(tmp_path_factory):
    """What the page does when the key that closes the tab is pressed.

    The desktop app is faked: it answers with the tabs it was given and
    writes down the calls the page makes to it.
    """
    if not NODE:
        if os.environ.get("CI"):
            pytest.fail("node is required in CI to run the script of the page")
        pytest.skip("node is not installed")

    def ask(tabs: list[dict], active, dialog: bool = False) -> dict:
        path = tmp_path_factory.mktemp("keys") / "harness.js"
        path.write_text(
            KEYS_HARNESS.replace("__SCRIPT__", json.dumps(str(WEB / "browser.js")))
            .replace("__TABS__", json.dumps(tabs))
            .replace("__ACTIVE__", json.dumps(active))
            .replace("__DIALOG__", "true" if dialog else "false"),
            encoding="utf-8",
        )
        done = subprocess.run([NODE, str(path)], capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, "the script of /browser did not run:\n" + done.stderr
        return json.loads(done.stdout)

    return ask


@pytest.fixture(scope="module")
def lead(tmp_path_factory):
    """The lead the page that is open would become, and the request the
    button sends to the Mini-CRM.

    The server of the app is faked and every call it receives is written
    down. The mode says how the server answers: "ok" (it takes the lead),
    "error" (it says no) or "offline" (it is not there at all). With a
    tab the desktop app is faked too and the page that is open is that
    tab; without one the page that is open is the address in the bar.
    """
    if not NODE:
        if os.environ.get("CI"):
            pytest.fail("node is required in CI to run the script of the page")
        pytest.skip("node is not installed")

    def ask(address: str = "", title: str = "", targets: list[list[str]] | None = None,
            mode: str = "ok", tab: dict | None = None) -> dict:
        path = tmp_path_factory.mktemp("lead") / "harness.js"
        path.write_text(
            LEAD_HARNESS.replace("__SCRIPT__", json.dumps(str(WEB / "browser.js")))
            .replace("__TARGETS__", json.dumps(targets or []))
            .replace("__ADDRESS__", json.dumps(address))
            .replace("__TAB__", json.dumps(tab))
            .replace("__MODE__", json.dumps(mode)),
            encoding="utf-8",
        )
        done = subprocess.run([NODE, str(path)], capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, "the script of /browser did not run:\n" + done.stderr
        return json.loads(done.stdout)

    return ask


@pytest.fixture(scope="module")
def qa(tmp_path_factory):
    """The QA check of the page that is open: the request it sends and the
    report it paints.

    The server of the app is faked and every call it receives is written
    down. The mode says how the server answers: "ok" (the site answered),
    "refused" (the server says no) or "offline" (it is not there at all).
    """
    if not NODE:
        if os.environ.get("CI"):
            pytest.fail("node is required in CI to run the script of the page")
        pytest.skip("node is not installed")

    def ask(address: str = "https://northwind.example", report: dict | None = None,
            mode: str = "ok") -> dict:
        path = tmp_path_factory.mktemp("qa") / "harness.js"
        path.write_text(
            QA_HARNESS.replace("__SCRIPT__", json.dumps(str(WEB / "browser.js")))
            .replace("__WORDS__", json.dumps(_full_dictionary("en")))
            .replace("__ADDRESS__", json.dumps(address))
            .replace("__REPORT__", json.dumps(report if report is not None else QA_REPORT))
            .replace("__MODE__", json.dumps(mode)),
            encoding="utf-8",
        )
        done = subprocess.run([NODE, str(path)], capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, "the script of /browser did not run:\n" + done.stderr
        return json.loads(done.stdout)

    return ask


@pytest.fixture(scope="module")
def copy(tmp_path_factory):
    """The clipboard of the browser: the address of the page that is open
    goes to it with one click.

    The clipboard is faked: it can work ("works"), refuse ("refuses"),
    refuse with no other way to copy ("closed") or not exist at all
    ("missing"). Everything that was copied is written down.
    """
    if not NODE:
        if os.environ.get("CI"):
            pytest.fail("node is required in CI to run the script of the page")
        pytest.skip("node is not installed")

    def ask(address: str = "https://northwind.example", mode: str = "works") -> dict:
        path = tmp_path_factory.mktemp("copy") / "harness.js"
        path.write_text(
            COPY_HARNESS.replace("__SCRIPT__", json.dumps(str(WEB / "browser.js")))
            .replace("__WORDS__", json.dumps(_full_dictionary("en")))
            .replace("__ADDRESS__", json.dumps(address))
            .replace("__CLIPBOARD__", json.dumps(mode)),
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


def test_the_words_of_the_history_and_the_keys_are_written_in_both_languages():
    """The recent searches and the line of keys say something in the
    language of the person, and the two dictionaries keep the same keys."""
    en = _words("en")
    es = _words("es")
    for key in HISTORY_WORDS:
        assert key in en, key + " is missing in English"
        assert key in es, key + " is missing in Spanish"
        assert en[key].strip() and es[key].strip(), key
    # The same keys on both sides: the page asks for one of them and the
    # other language has to answer.
    assert set(HISTORY_WORDS) <= set(en)
    assert set(HISTORY_WORDS) <= set(es)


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


# ── 6. the keys of the browser ─────────────────────────────────────────────

def test_the_browser_takes_the_keys_everybody_already_knows():
    """⌘L takes the address bar, ⌘T opens a tab and ⌘R reloads it: the
    window behaves like the one the person knows."""
    assert 'document.addEventListener("keydown", onKeyDown)' in SCRIPT
    # The key of the platform: the command on the Mac, the control
    # everywhere else.
    assert "ev.metaKey || ev.ctrlKey" in SCRIPT
    assert re.search(r'key === "l"[\s\S]{0,200}focusUrlBar\(\)', SCRIPT)
    assert re.search(r'key === "t"[\s\S]{0,200}openNewTab\(', SCRIPT)
    assert re.search(r'key === "r"[\s\S]{0,200}reloadActive\(\)', SCRIPT)
    # The page takes the key before the browser that is reading it does.
    assert "ev.preventDefault();" in SCRIPT


def test_the_key_of_the_address_bar_selects_what_was_there():
    """The address bar takes the keyboard and its text is selected: the
    person writes over what was there."""
    assert "function focusUrlBar()" in SCRIPT
    assert '$("url").focus(); $("url").select();' in SCRIPT


def test_the_key_of_the_new_tab_leaves_the_cursor_in_the_search():
    """A new tab opens with the cursor in the search of the start page."""
    assert "function focusStartSearch()" in SCRIPT
    assert '$("startq").focus()' in SCRIPT
    assert "openNewTab(focusStartSearch)" in SCRIPT


def test_the_key_of_the_reload_reloads_the_tab_that_is_open():
    """⌘R reloads the tab that is active, and the page itself when there
    is no tab at all (a plain browser)."""
    assert "function reloadActive()" in SCRIPT
    assert 'inv("browser_reload", { id: state.active })' in SCRIPT
    assert "location.reload()" in SCRIPT


def test_the_keys_are_written_the_way_the_platform_writes_them():
    """⌘ on the Mac, Ctrl everywhere else: the line of keys is written by
    the script of the page, never inside the page."""
    assert "function isApple()" in SCRIPT
    assert "function shortcutMod()" in SCRIPT
    assert 'id="startkeys"' in HTML
    assert "paintShortcuts" in SCRIPT


# ── 7. the recent searches ─────────────────────────────────────────────────

def test_the_recent_searches_are_kept_in_the_browser():
    """The last searches live in the browser of the person and never on
    the server, and the storage is read and written defensively."""
    assert 'var HISTORY_KEY = "cl.browser.history";' in SCRIPT
    assert "var HISTORY_MAX = 12;" in SCRIPT
    assert "function readHistory()" in SCRIPT
    assert "function rememberVisit(text, url)" in SCRIPT
    # A storage that is off is an empty history, never a broken page.
    assert re.search(r"try \{ list = JSON\.parse\(raw\); \} catch", SCRIPT)
    assert "try { localStorage.removeItem(key); } catch" in SCRIPT


def test_the_recent_searches_are_shown_on_the_start_page():
    """The start page shows them as chips, and one click opens the page
    again."""
    assert PAGE.has("section", id="history")
    assert PAGE.has("div", id="historylist")
    assert PAGE.has("button", id="historyclear")
    assert 'data-i18n="browser.history_title"' in HTML
    assert 'data-i18n="browser.history_clear"' in HTML
    assert "function paintHistory()" in SCRIPT
    assert '$("historylist").addEventListener("click"' in SCRIPT
    assert "openAddress(url)" in SCRIPT
    # The look of the chips is in the stylesheet of the page.
    assert ".history-item" in STYLE


def test_the_recent_searches_can_be_cleared_with_one_click():
    """One click and the list of the person is gone."""
    assert '$("historyclear").addEventListener("click"' in SCRIPT
    assert "clearHistory();" in SCRIPT
    assert "removeStorage(HISTORY_KEY)" in SCRIPT


def test_a_search_is_remembered_and_read_back(history):
    """What the person looked for is kept and given back: the newest
    first, and the words of the person with it."""
    answers = history([
        ["remember", "how to bake bread", "https://www.google.com/search?q=how+to+bake+bread"],
        ["read"],
    ])
    items = answers[0]
    assert len(items) == 1
    assert items[0]["text"] == "how to bake bread"
    assert items[0]["url"] == "https://www.google.com/search?q=how+to+bake+bread"


def test_the_recent_searches_are_kept_in_the_storage_of_the_browser(history):
    """The list lives in the browser of the person, under a key of its
    own, and nowhere else."""
    answers = history([
        ["key"],
        ["remember", "a search", "https://example.com/a"],
        ["dump"],
    ])
    assert answers[0] == "cl.browser.history"
    store = answers[1]
    assert "cl.browser.history" in store
    assert "a search" in store["cl.browser.history"]


def test_only_twelve_recent_searches_are_kept(history):
    """The list is short on purpose: the newest twelve, and no more."""
    answers = history([["limit"]])
    assert answers[0] == 12
    steps = [["remember", f"search {i}", f"https://example.com/{i}"] for i in range(15)]
    steps.append(["read"])
    answers = history(steps)
    items = answers[0]
    assert len(items) == 12
    assert items[0]["url"] == "https://example.com/14"     # the newest first
    assert items[-1]["url"] == "https://example.com/3"


def test_the_same_search_is_not_written_twice(history):
    """A search that is repeated goes to the top of the list instead of
    filling it with the same line."""
    answers = history([
        ["remember", "first", "https://example.com/a"],
        ["remember", "second", "https://example.com/b"],
        ["remember", "first again", "https://example.com/a"],
        ["read"],
    ])
    items = answers[0]
    assert [item["url"] for item in items] == ["https://example.com/a", "https://example.com/b"]
    assert items[0]["text"] == "first again"


def test_the_recent_searches_are_cleared_with_one_click(history):
    """One click and the list is gone: the storage of the browser too."""
    answers = history([
        ["remember", "a search", "https://example.com/a"],
        ["clear"],
        ["read"],
        ["dump"],
    ])
    assert answers[0] == []
    assert "cl.browser.history" not in answers[1]


def test_a_storage_that_is_off_never_breaks_the_page(history):
    """A private window, a locked profile: the page says nothing and
    breaks nothing."""
    answers = history([
        ["break"],
        ["remember", "a search", "https://example.com/a"],
        ["read"],
    ])
    assert answers[0] == []


# ── 8. the strict policy, again ────────────────────────────────────────────

def test_the_history_and_the_keys_ship_no_inline_code():
    """The list of the person and the line of keys are written by the
    script of the page: no handler, no style inside the markup."""
    assert PAGE.inline_scripts == 0
    assert PAGE.style_blocks == 0
    assert PAGE.style_attrs == 0
    assert PAGE.handlers == []
    assert not re.search(r"""\bon[a-z]{3,}\s*=\s*(?:\\?["']|\\?&quot;)""", SCRIPT, re.I)
    assert not re.search(r"""setAttribute\(\s*['"](?:style|on[a-z]+)['"]""", SCRIPT, re.I)
    assert not re.search(r"""(?:url\(\s*['"]?|@import\s+['"]?)\s*(?:https?:|wss?:)?//""", STYLE, re.I)


# ── 9. the shortcuts of the person ─────────────────────────────────────────

# The words of the shortcuts of the person and of their form, in both
# languages.
BOOKMARK_WORDS = (
    "bookmark_add",
    "bookmark_section",
    "bookmark_modal_title",
    "bookmark_close",
    "bookmark_title_label",
    "bookmark_title_ph",
    "bookmark_url_label",
    "bookmark_url_ph",
    "bookmark_modal_hint",
    "bookmark_save",
    "bookmark_cancel",
    "bookmark_remove",
    "bookmark_saved",
    "bookmark_removed",
    "bookmark_error_title",
    "bookmark_error_url",
    "bookmark_error_full",
    "bookmark_error_storage",
    "shortcuts_close_tab",
)


def test_the_start_page_has_a_door_to_the_shortcuts_of_the_person():
    """A clean button next to the shortcuts that come with the page: it
    opens the form of a shortcut."""
    assert PAGE.has("button", id="addshortcut")
    assert 'data-i18n="browser.bookmark_add"' in HTML
    # It sits with the shortcuts of the page, not somewhere else.
    quick = HTML.split('id="quick"', 1)[1].split("</div>", 1)[0]
    assert 'id="addshortcut"' in quick
    assert '$("addshortcut").addEventListener("click"' in SCRIPT
    assert "openBookmarkDialog()" in SCRIPT


def test_the_form_of_a_shortcut_is_a_dialog_for_the_screen_reader():
    """A sheet a screen reader does not know is a sheet read as a part of
    the page behind it: it says what it is and it starts closed."""
    assert PAGE.has("div", id="bm-modal", role="dialog", **{"aria-modal": "true"})
    assert PAGE.has("h2", id="bm-modal-title")
    assert PAGE.has("input", id="bm-title-input")
    assert PAGE.has("input", id="bm-url-input")
    assert PAGE.has("button", id="bm-save")
    assert PAGE.has("button", id="bm-cancel")
    # The name of the dialog points at something that is really there.
    assert 'aria-labelledby="bm-modal-title"' in HTML
    # It starts closed: nothing is announced before it opens.
    assert re.search(r'id="bm-modal"[^>]*\bhidden\b', HTML, re.S)
    # The words of the form are in the dictionary, not in the markup.
    assert 'data-i18n="browser.bookmark_modal_title"' in HTML
    assert 'data-i18n="browser.bookmark_title_label"' in HTML
    assert 'data-i18n="browser.bookmark_url_label"' in HTML


def test_the_form_of_a_shortcut_is_opened_and_closed_with_the_keyboard():
    """Escape closes the form and the focus comes back to the button
    that opened it: the way out for the people who type."""
    assert "function openBookmarkDialog()" in SCRIPT
    assert "function closeBookmarkDialog()" in SCRIPT
    assert '$("bm-modal-close").addEventListener("click"' in SCRIPT
    assert '$("bm-cancel").addEventListener("click"' in SCRIPT
    assert '$("bm-form").addEventListener("submit"' in SCRIPT
    # Escape: the key of the browser needs the command key, so the two
    # never fight.
    assert 'ev.key !== "Escape"' in SCRIPT
    assert "closeBookmarkDialog();" in SCRIPT
    assert "bookmarkReturnFocus" in SCRIPT


def test_the_shortcuts_of_the_person_are_kept_in_the_browser():
    """The shortcuts of the person live in the browser of the person and
    never on the server, and the list is short on purpose."""
    assert 'var BOOKMARKS_KEY = "cl.browser.bookmarks";' in SCRIPT
    assert "var BOOKMARKS_MAX = 16;" in SCRIPT
    assert "function readBookmarks()" in SCRIPT
    assert "function addBookmark(title, url)" in SCRIPT
    assert "function removeBookmark(url)" in SCRIPT
    # A storage that is off is an empty list, never a broken page.
    assert re.search(r"try \{ list = JSON\.parse\(raw\); \} catch", SCRIPT)
    assert re.search(r"try \{\s*localStorage\.setItem\(BOOKMARKS_KEY", SCRIPT)


def test_the_shortcuts_of_the_person_are_shown_on_the_start_page():
    """The start page shows them, and each one has a discreet button to
    take it away."""
    assert PAGE.has("section", id="custom")
    assert PAGE.has("div", id="customlist")
    assert 'data-i18n-label="browser.bookmark_section"' in HTML
    assert "function paintBookmarks()" in SCRIPT
    assert '$("customlist").addEventListener("click"' in SCRIPT
    assert 'setAttribute("data-remove", item.url)' in SCRIPT
    assert 'removeBookmark(drop.getAttribute("data-remove"))' in SCRIPT
    # The look of the chips and of the cross is in the stylesheet.
    assert ".custom-item" in STYLE
    assert ".custom-remove" in STYLE
    assert ".bm-modal" in STYLE


def test_a_shortcut_is_added_and_read_back(bookmarks):
    """What the person wrote is kept and given back: a name and an
    address that opens a page."""
    answers = bookmarks([
        ["add", "Northwind", "https://northwind.example"],
        ["read"],
    ])
    assert answers[0]["ok"] is True
    assert answers[0]["url"] == "https://northwind.example"
    items = answers[1]
    assert items == [{"title": "Northwind", "url": "https://northwind.example"}]


def test_a_domain_without_a_scheme_gets_https_in_front(bookmarks):
    """The person types "example.com": the address is an address, like in
    the omnibox."""
    answers = bookmarks([
        ["normalize", "example.com"],
        ["normalize", "docs.example.com/3"],
        ["normalize", "https://example.com"],
        ["normalize", "http://example.com/page"],
    ])
    assert [a["url"] for a in answers] == [
        "https://example.com",
        "https://docs.example.com/3",
        "https://example.com",
        "http://example.com/page",
    ]
    assert all(a["ok"] for a in answers)


def test_an_address_that_is_not_http_is_refused(bookmarks):
    """A shortcut opens a page, it does not run anything: only http and
    https are kept."""
    answers = bookmarks([
        ["normalize", "ftp://example.com"],
        ["normalize", "javascript:alert(1)"],
        ["normalize", "mailto:someone@example.com"],
        ["normalize", "about:blank"],
        ["normalize", "not a url"],
        ["normalize", ""],
    ])
    assert all(a["ok"] is False for a in answers), answers
    assert all(a["url"] == "" for a in answers)
    # And nothing of that reaches the storage of the browser.
    answers = bookmarks([
        ["add", "Bad", "javascript:alert(1)"],
        ["read"],
    ])
    assert answers[0]["ok"] is False
    assert answers[1] == []


def test_a_shortcut_without_a_name_is_refused(bookmarks):
    """A door with no name on it is a door nobody finds."""
    answers = bookmarks([
        ["add", "   ", "https://example.com"],
        ["add", "", "https://example.com"],
        ["read"],
    ])
    assert answers[0]["ok"] is False
    assert answers[0]["error"] == "title"
    assert answers[1]["ok"] is False
    assert answers[2] == []


def test_only_sixteen_shortcuts_are_kept(bookmarks):
    """The list is short on purpose: sixteen at the most."""
    answers = bookmarks([["limit"]])
    assert answers[0] == 16
    steps = [["add", f"Shortcut {i}", f"https://example.com/{i}"] for i in range(17)]
    steps.append(["read"])
    answers = bookmarks(steps)
    assert answers[16]["ok"] is False
    assert answers[16]["error"] == "full"
    assert len(answers[17]) == 16


def test_a_shortcut_is_taken_away_with_one_click(bookmarks):
    """One click and the shortcut of the person is gone: the storage of
    the browser too."""
    answers = bookmarks([
        ["add", "Northwind", "https://northwind.example"],
        ["add", "Southwind", "https://southwind.example"],
        ["remove", "https://northwind.example"],
        ["read"],
        ["dump"],
    ])
    assert answers[2] is True
    assert answers[3] == [{"title": "Southwind", "url": "https://southwind.example"}]
    assert "northwind.example" not in answers[4]["cl.browser.bookmarks"]
    # A shortcut that is not there is not removed twice.
    answers = bookmarks([["remove", "https://example.com"]])
    assert answers[0] is False


def test_a_storage_that_is_off_never_breaks_the_shortcuts(bookmarks):
    """A private window, a locked profile: the page says nothing and
    breaks nothing."""
    answers = bookmarks([
        ["break"],
        ["read"],
        ["add", "Northwind", "https://northwind.example"],
    ])
    assert answers[0] == []
    # The shortcut is not kept, and the page says so instead of losing it
    # in silence.
    assert answers[1]["ok"] is False
    assert answers[1]["error"] == "storage"


def test_the_words_of_the_shortcuts_are_written_in_both_languages():
    """The shortcuts of the person and their form say something in the
    language of the person, and the two dictionaries keep the same keys."""
    en = _words("en")
    es = _words("es")
    for key in BOOKMARK_WORDS:
        assert key in en, key + " is missing in English"
        assert key in es, key + " is missing in Spanish"
        assert en[key].strip() and es[key].strip(), key
    assert set(BOOKMARK_WORDS) <= set(en)
    assert set(BOOKMARK_WORDS) <= set(es)


# ── 10. the key that closes the tab ────────────────────────────────────────

def test_the_key_that_closes_the_tab_is_in_the_page():
    """⌘W / Ctrl+W closes the tab that is open: the page takes the key
    before the browser that is reading it does."""
    assert re.search(r'key === "w"[\s\S]{0,400}closeActiveTab\(\)', SCRIPT)
    assert "function closeActiveTab()" in SCRIPT
    assert 'inv("browser_close", { id: tab.id })' in SCRIPT
    # The key needs the command key of the platform, like the others.
    assert "ev.metaKey || ev.ctrlKey" in SCRIPT
    assert "ev.preventDefault();" in SCRIPT
    # The line of keys of the start page says it.
    assert 'mod + "W " + t("browser.shortcuts_close_tab")' in SCRIPT


def test_the_key_that_closes_the_tab_closes_the_tab_that_is_open(keys):
    """The tab that is open goes away, and the page takes the key before
    the browser that is reading it does."""
    answer = keys([{"id": 7, "url": "https://example.com", "title": "Example"}], 7)
    assert answer["closed"], "the tab was not closed"
    assert answer["closed"][0]["args"] == {"id": 7}
    assert answer["prevented"] == 1


def test_the_key_that_closes_the_tab_leaves_the_browser_alone_without_tabs(keys):
    """With no tab at all (a plain browser) the key belongs to the
    browser that is reading the page: the page does not take it."""
    answer = keys([], None)
    assert answer["closed"] == []
    assert answer["prevented"] == 0


def test_the_key_that_closes_the_tab_does_nothing_behind_the_form(keys):
    """The form of a shortcut is a dialog over the page: nothing happens
    behind it while it is open."""
    answer = keys([{"id": 7, "url": "https://example.com", "title": "Example"}], 7, dialog=True)
    assert answer["closed"] == []
    assert answer["prevented"] == 0


# ── 11. the strict policy, once more ───────────────────────────────────────

def test_the_shortcuts_and_their_form_ship_no_inline_code():
    """The shortcuts of the person and their form are written by the
    script of the page: no handler, no style inside the markup."""
    assert PAGE.inline_scripts == 0
    assert PAGE.style_blocks == 0
    assert PAGE.style_attrs == 0
    assert PAGE.handlers == []
    assert not re.search(r"""\bon[a-z]{3,}\s*=\s*(?:\\?["']|\\?&quot;)""", SCRIPT, re.I)
    assert not re.search(r"""\sstyle\s*=\s*\\?["']""", SCRIPT)
    assert not re.search(r"""setAttribute\(\s*['"](?:style|on[a-z]+)['"]""", SCRIPT, re.I)
    assert not re.search(r"""(?:url\(\s*['"]?|@import\s+['"]?)\s*(?:https?:|wss?:)?//""", STYLE, re.I)


# ── 12. the page becomes a lead of the Mini-CRM ───────────────────────────

# The door of the Mini-CRM that captures a lead.
LEAD_ENDPOINT = "/api/leads"

# The words of the door, in both languages.
LEAD_WORDS = (
    "lead_button",
    "lead_button_title",
    "lead_saving",
    "lead_saved",
    "lead_failed",
    "lead_no_page",
)

# The pages that are not prospects: a blank tab, a local file, an address
# that is not http(s) and the local network of the person (the server of
# the app itself included).
NOT_A_PROSPECT = (
    ("about:blank", ""),
    ("file:///etc/hosts", ""),
    ("data:text/html,hello", ""),
    ("javascript:alert(1)", ""),
    ("mailto:someone@example.com", ""),
    ("http://localhost:7777/leads", ""),
    ("http://127.0.0.1:7777/leads", ""),
    ("http://192.168.1.10/leads", ""),
    ("http://intranet.local/leads", ""),
    ("http://intranet/leads", ""),
    ("", ""),
)


def test_the_bar_has_a_door_to_the_mini_crm():
    """A discreet button in the bar of the window: the page that is open
    becomes a lead of /leads with one click."""
    assert PAGE.has("button", id="savelead")
    assert 'data-i18n="browser.lead_button"' in HTML
    assert 'data-i18n-title="browser.lead_button_title"' in HTML
    # It is in the bar of the window, with the other doors.
    bar = HTML.split('id="bar"', 1)[1].split("</div>", 1)[0]
    assert 'id="savelead"' in bar
    # The look of the button is in the stylesheet of the page (the strict
    # policy of the server allows no inline style).
    assert "#bar button.lead" in STYLE


def test_the_door_is_grey_when_there_is_no_page_to_save():
    """The button is disabled until there is a page of the web to save."""
    assert re.search(r'id="savelead"[^>]*\bdisabled\b', HTML, re.S)
    assert "function leadTarget()" in SCRIPT
    assert "function paintLeadButton()" in SCRIPT
    assert "btn.disabled = !leadTarget();" in SCRIPT
    # The page asks the question every time it is painted.
    assert re.search(r"paintStart\(\);\s*paintLeadButton\(\);", SCRIPT)
    # And every time the person writes in the bar.
    assert re.search(r'\$\("url"\)\.addEventListener\("input"[^\n]*paintLeadButton\(\)', SCRIPT)


def test_the_click_sends_the_page_to_the_mini_crm(lead):
    """The request goes to the door of the Mini-CRM with the name of the
    page, its address, the company of its domain and the place it came
    from."""
    answer = lead("https://northwind.example", "")
    assert answer["saved"] is True
    assert len(answer["lead"]) == 1
    call = answer["lead"][0]
    assert call["method"] == "POST"
    assert json.loads(call["body"]) == {
        "name": "northwind.example",
        "company": "northwind.example",
        "website": "https://northwind.example",
        "notes": "northwind.example",
        "source": "browser",
    }
    # The person is told what happened, in the language of the person.
    assert answer["message"].startswith("browser.lead_saved")
    # And the button is there for the next page.
    assert answer["grey"] is False


def test_the_name_of_the_lead_is_the_title_of_the_page(lead):
    """The title of the page that is open is the name of the lead."""
    answer = lead(tab={"id": 1, "url": "https://northwind.example/case-studies",
                       "title": "Northwind — Case studies"})
    assert answer["saved"] is True
    body = json.loads(answer["lead"][0]["body"])
    assert body["name"] == "Northwind — Case studies"
    assert body["website"] == "https://northwind.example/case-studies"
    assert body["source"] == "browser"


def test_the_lead_of_a_page_without_a_title_is_its_host(lead):
    """A page with no title: the host is the name of the lead."""
    answer = lead(tab={"id": 1, "url": "https://northwind.example/pricing", "title": ""})
    body = json.loads(answer["lead"][0]["body"])
    assert body["name"] == "northwind.example"
    assert body["website"] == "https://northwind.example/pricing"


def test_only_a_page_of_the_web_can_be_saved_as_a_lead(lead):
    """A blank tab, a local file, an address that is not http(s) and the
    local network of the person are not prospects."""
    answer = lead("https://northwind.example", "Northwind",
                  targets=[("https://northwind.example", "Northwind"),
                           ("http://northwind.example/pricing", "")] + list(NOT_A_PROSPECT))
    targets = answer["targets"]
    assert targets[0] == {
        "name": "Northwind",
        "company": "northwind.example",
        "website": "https://northwind.example",
        "notes": "Northwind (northwind.example)",
        "source": "browser",
    }
    # An address of the web without a title: the host is the name.
    assert targets[1] == {
        "name": "northwind.example",
        "company": "northwind.example",
        "website": "http://northwind.example/pricing",
        "notes": "northwind.example",
        "source": "browser",
    }
    for refused in targets[2:]:
        assert refused is None, refused


def test_a_lead_that_the_server_refuses_says_what_happened(lead):
    """A server that says no is not a silent page: the person is told
    and the button comes back, so the click can be tried again."""
    answer = lead("https://northwind.example", "Northwind", mode="error")
    assert answer["saved"] is False
    assert answer["message"].startswith("browser.lead_failed")
    assert "name_required" in answer["message"]
    assert answer["grey"] is False


def test_a_server_that_is_not_there_says_what_happened(lead):
    """A server that is not there at all: the person is told and the
    button comes back."""
    answer = lead("https://northwind.example", "Northwind", mode="offline")
    assert answer["saved"] is False
    assert answer["message"].startswith("browser.lead_failed")
    assert answer["grey"] is False


def test_the_request_of_the_lead_is_safe_and_relative():
    """The request is caught (whatever the server says) and the button
    comes back in every case; and it only asks the local server."""
    save = _function(SCRIPT, "postLead")
    assert "LEAD_ENDPOINT" in save
    assert 'var LEAD_ENDPOINT = "' + LEAD_ENDPOINT + '";' in SCRIPT
    assert 'method: "POST"' in save
    assert "JSON.stringify(body)" in save
    assert "try {" in save and "catch (e)" in save and "finally {" in save
    assert "paintLeadButton();" in save          # the button comes back
    # The door of the Mini-CRM is relative: the page never leaves the
    # local server.
    assert not re.search(r"""fetch\(\s*['"](?:https?:)?//""", save)
    # And the click of the bar goes through that door.
    click = _function(SCRIPT, "saveActivePageAsLead")
    assert "postLead(target)" in click


def test_the_lead_the_page_builds_is_the_one_the_server_wants():
    """The lead has the three fields the Mini-CRM knows: the name, the
    address and the place it came from."""
    build = _function(SCRIPT, "leadFor")
    for field in ("name", "website", "source"):
        assert field in build, field
    assert "source: LEAD_SOURCE" in build
    assert 'var LEAD_SOURCE = "browser";' in SCRIPT


def test_the_words_of_the_lead_are_written_in_both_languages():
    """The door to the Mini-CRM says something in the language of the
    person, and the two dictionaries keep the same keys."""
    en = _words("en")
    es = _words("es")
    for key in LEAD_WORDS:
        assert key in en, key + " is missing in English"
        assert key in es, key + " is missing in Spanish"
        assert en[key].strip() and es[key].strip(), key
    assert set(LEAD_WORDS) <= set(en)
    assert set(LEAD_WORDS) <= set(es)
    # The same placeholders on both sides.
    for key in LEAD_WORDS:
        assert set(re.findall(r"\{(\w+)\}", en[key])) == set(re.findall(r"\{(\w+)\}", es[key])), key
    # The person is told where the lead went.
    assert "/leads" in en["lead_saved"] and "/leads" in es["lead_saved"]


def test_the_lead_button_ships_no_inline_code():
    """The door to the Mini-CRM is written by the script of the page: no
    handler, no style inside the markup."""
    assert PAGE.inline_scripts == 0
    assert PAGE.style_blocks == 0
    assert PAGE.style_attrs == 0
    assert PAGE.handlers == []
    assert not re.search(r"""\bon[a-z]{3,}\s*=\s*(?:\\?["']|\\?&quot;)""", SCRIPT, re.I)
    assert not re.search(r"""\sstyle\s*=\s*\\?["']""", SCRIPT)
    assert not re.search(r"""setAttribute\(\s*['"](?:style|on[a-z]+)['"]""", SCRIPT, re.I)
    assert not re.search(r"""(?:url\(\s*['"]?|@import\s+['"]?)\s*(?:https?:|wss?:)?//""", STYLE, re.I)


# ── 13. the QA check of the page that is open ──────────────────────────────

# The door of the local server that looks at a page of the web and says how
# it answers and what is wrong with it (the health and the SEO of the page).
QA_ENDPOINT = "/api/workflows/check-url"

# The words of the QA check, in both languages.
QA_WORDS = (
    "qa_button",
    "qa_button_title",
    "qa_title",
    "qa_close",
    "qa_checking",
    "qa_no_page",
    "qa_failed",
    "qa_done",
    "qa_status",
    "qa_latency",
    "qa_page_title",
    "qa_warnings",
    "qa_no_warnings",
    "qa_warn_missing_title",
    "qa_warn_missing_meta_description",
    "qa_warn_slow_response",
    "qa_warn_http_error",
)

# The reasons why a check does not finish, in both languages.
QA_ERROR_WORDS = (
    "qa_err_bad_url",
    "qa_err_bad_scheme",
    "qa_err_credentials_refused",
    "qa_err_dns_failed",
    "qa_err_host_not_public",
    "qa_err_url_too_long",
    "qa_err_timeout",
    "qa_err_tls_error",
    "qa_err_network_error",
    "qa_err_bad_response",
    "qa_err_fetch_failed",
    "qa_err_redirect_blocked",
)

# The report of a page that answered: the status, the time it took, the
# title of the page and what is wrong with it.
QA_REPORT = {
    "ok": True,
    "url": "https://northwind.example",
    "status_code": 200,
    "latency_ms": 143,
    "title": "Northwind — the catalog of the products",
    "warnings": [
        {"code": "missing_title", "message": "the page has no title"},
        {"code": "slow_response", "message": "the page took 143 ms"},
    ],
}

# A page of the web that answers well: nothing is wrong with it.
QA_REPORT_CLEAN = {
    "ok": True,
    "url": "https://northwind.example",
    "status_code": 200,
    "latency_ms": 91,
    "title": "Northwind — the catalog of the products",
    "warnings": [],
}

# The pages that are not pages of the web: a blank tab, a local file, an
# address that is not http(s) and the local network of the person.
QA_NOT_A_PAGE = (
    "about:blank",
    "file:///etc/hosts",
    "javascript:alert(1)",
    "mailto:someone@example.com",
    "http://localhost:7777/leads",
    "http://127.0.0.1:7777/leads",
    "http://192.168.1.10/leads",
    "",
)


def test_the_bar_has_a_door_to_the_qa_check():
    """A discreet button in the bar of the window, next to the door of the
    Mini-CRM: one click and the page that is open is looked at."""
    assert PAGE.has("button", id="qa")
    assert 'data-i18n="browser.qa_button"' in HTML
    assert 'data-i18n-title="browser.qa_button_title"' in HTML
    # It is in the bar of the window, with the other doors.
    bar = HTML.split('id="bar"', 1)[1].split("</div>", 1)[0]
    assert 'id="qa"' in bar
    assert bar.index('id="savelead"') < bar.index('id="qa"')
    # The look of the button is in the stylesheet of the page (the strict
    # policy of the server allows no inline style).
    assert "#bar button.qa" in STYLE


def test_the_door_is_grey_when_there_is_no_page_to_check():
    """The button is disabled until there is a page of the web to look at."""
    assert re.search(r'id="qa"[^>]*\bdisabled\b', HTML, re.S)
    assert "function qaUrl()" in SCRIPT
    assert "function paintQaButton()" in SCRIPT
    assert "btn.disabled = !qaUrl();" in SCRIPT
    # The page asks the question every time it is painted.
    assert re.search(r"paintStart\(\);\s*paintLeadButton\(\);\s*paintCaptureButton\(\);\s*paintQaButton\(\);", SCRIPT)
    # And every time the person writes in the bar.
    assert re.search(r'\$\("url"\)\.addEventListener\("input"[^\n]*paintQaButton\(\)', SCRIPT)


def test_only_a_page_of_the_web_can_be_checked():
    """A blank tab, a local file, an address that is not http(s) and the
    local network of the person are not pages the server can look at."""
    guard = _function(SCRIPT, "qaUrl")
    assert 'parsed.protocol !== "http:"' in guard
    assert 'parsed.protocol !== "https:"' in guard
    assert "isLocalAddress(parsed.hostname)" in guard
    # The address of the page that is open: the tab that is active, or the
    # address the person wrote in the bar.
    assert "function openPageUrl()" in SCRIPT
    assert "activeTab()" in SCRIPT
    assert '$("url")' in _function(SCRIPT, "openPageUrl")


def test_the_click_sends_the_page_to_the_qa_check(qa):
    """The request goes to the door of the local server with the address
    of the page that is open."""
    answer = qa("https://northwind.example")
    assert answer["calls"], "the server was not asked"
    call = answer["calls"][0]
    assert call["url"] == QA_ENDPOINT
    assert call["method"] == "POST"
    assert json.loads(call["body"]) == {"url": "https://northwind.example"}


def test_the_report_shows_the_status_the_latency_the_title_and_the_warnings(qa):
    """The four things of the report that the person came for."""
    answer = qa("https://northwind.example")
    assert answer["status"] == "200"
    assert answer["latency"] == "143 ms"
    assert answer["title"] == "Northwind — the catalog of the products"
    assert "The page has no title." in answer["result"]
    assert "The page took 143 ms to answer." in answer["result"]
    # The report is on screen: the sheet is open.
    assert answer["open"], "the report did not open"
    # And the person is told that it is done.
    assert answer["message"] == "The QA check is done: the report is on screen."


def test_a_page_without_problems_says_so(qa):
    """A page that answers well: the report says that nothing is wrong."""
    answer = qa("https://northwind.example", report=QA_REPORT_CLEAN)
    assert "No problem was found in the page." in answer["result"]
    assert answer["status"] == "200"


def test_a_site_that_does_not_answer_says_what_happened(qa):
    """A server that is not there at all: the person is told and the
    button comes back."""
    answer = qa("https://northwind.example", mode="offline")
    assert "The check could not be finished" in answer["result"]
    assert answer["disabled"] is False, "the button stayed disabled"
    assert answer["open"], "the person was told nothing"
    assert "The check could not be finished" in answer["message"]


def test_a_server_that_refuses_the_check_says_why(qa):
    """A server that says no is not a silent sheet: the reason of the
    server is said in the language of the person."""
    answer = qa("https://northwind.example", mode="refused",
                report={"ok": False, "error": "host_not_public",
                        "message": "the address points inside"})
    assert "That address points inside the local network" in answer["result"]
    assert answer["disabled"] is False, "the button stayed disabled"


def test_a_page_that_is_not_a_page_of_the_web_is_not_checked(qa):
    """Nothing is asked of the server when there is no page to look at."""
    for address in QA_NOT_A_PAGE:
        answer = qa(address)
        assert answer["calls"] == [], address
        assert answer["grey"], address


def test_the_request_of_the_qa_check_is_safe_and_relative():
    """The request is caught (whatever the server says) and the button
    comes back in every case; and it only asks the local server."""
    assert f'var QA_ENDPOINT = "{QA_ENDPOINT}";' in SCRIPT
    check = _function(SCRIPT, "runQaCheck")
    assert "QA_ENDPOINT" in check
    assert 'method: "POST"' in check
    assert "JSON.stringify({ url: url })" in check
    assert "try {" in check and "catch (e)" in check and "finally {" in check
    assert "paintQaButton();" in check          # the button comes back
    # The door of the QA check is relative: the page never leaves the
    # local server.
    assert not re.search(r"""fetch\(\s*['"](?:https?:)?//""", check)


def test_the_report_of_the_qa_check_is_a_dialog_for_the_screen_reader():
    """A sheet a screen reader does not know is a sheet read as a part of
    the page behind it: it says what it is and it starts closed."""
    assert PAGE.has("div", id="qa-modal", role="dialog", **{"aria-modal": "true"})
    assert PAGE.has("h2", id="qa-modal-title")
    assert PAGE.has("button", id="qa-close")
    assert PAGE.has("button", id="qa-done")
    # The name of the dialog points at something that is really there.
    assert 'aria-labelledby="qa-modal-title"' in HTML
    # It starts closed: nothing is announced before it opens.
    assert re.search(r'id="qa-modal"[^>]*\bhidden\b', HTML, re.S)
    # The words of the sheet are in the dictionary, not in the markup.
    assert 'data-i18n="browser.qa_title"' in HTML
    assert 'data-i18n="browser.qa_status"' in HTML
    assert 'data-i18n="browser.qa_latency"' in HTML


def test_the_escape_key_closes_the_report_of_the_qa_check():
    """Escape closes the sheet and the focus comes back to the button that
    opened it: the way out for the people who type."""
    assert "function openQaDialog()" in SCRIPT
    assert "function closeQaDialog()" in SCRIPT
    assert '$("qa-close").addEventListener("click"' in SCRIPT
    assert '$("qa-done").addEventListener("click"' in SCRIPT
    assert 'ev.key !== "Escape"' in SCRIPT
    assert "closeQaDialog();" in SCRIPT
    assert "qaReturnFocus" in SCRIPT


def test_the_escape_key_closes_the_report_that_is_on_screen(qa):
    """The key of the browser closes the sheet of the report: it is really
    a dialog over the page."""
    answer = qa("https://northwind.example")
    assert answer["open"], "the report did not open"
    assert answer["closed"], "the Escape key did not close the report"
    assert answer["prevented"] == 1, "the key was not taken by the page"


def test_the_words_of_the_qa_check_are_written_in_both_languages():
    """The QA check says something in the language of the person, and the
    two dictionaries keep the same keys."""
    en = _words("en")
    es = _words("es")
    for key in QA_WORDS + QA_ERROR_WORDS:
        assert key in en, key + " is missing in English"
        assert key in es, key + " is missing in Spanish"
        assert en[key].strip() and es[key].strip(), key
        # The same placeholders on both sides.
        assert set(re.findall(r"\{(\w+)\}", en[key])) == \
            set(re.findall(r"\{(\w+)\}", es[key])), key
    assert set(QA_WORDS + QA_ERROR_WORDS) <= set(en)
    assert set(QA_WORDS + QA_ERROR_WORDS) <= set(es)
    # The sentences are not the same in the two languages.
    same = sorted(key for key in QA_WORDS + QA_ERROR_WORDS if en[key] == es[key])
    assert not same, same


def test_the_qa_check_ships_no_inline_code():
    """The door of the QA check is written by the script of the page: no
    handler, no style inside the markup."""
    assert PAGE.inline_scripts == 0
    assert PAGE.style_blocks == 0
    assert PAGE.style_attrs == 0
    assert PAGE.handlers == []
    assert not re.search(r"""\bon[a-z]{3,}\s*=\s*(?:\\?["']|\\?&quot;)""", SCRIPT, re.I)
    assert not re.search(r"""\sstyle\s*=\s*\\?["']""", SCRIPT)
    assert not re.search(r"""setAttribute\(\s*['"](?:style|on[a-z]+)['"]""", SCRIPT, re.I)
    assert not re.search(r"""(?:url\(\s*['"]?|@import\s+['"]?)\s*(?:https?:|wss?:)?//""", STYLE, re.I)


# ── 14. the address of the page, on the clipboard ─────────────────────────

# The words of the door of the clipboard, in both languages.
COPY_WORDS = (
    "copy_url",
    "copy_url_title",
    "copy_copied",
    "copy_failed",
    "copy_no_page",
)


def test_the_bar_has_a_door_to_the_clipboard():
    """A discreet button in the bar of the window: one click and the
    address of the page that is open is on the clipboard of the person."""
    assert PAGE.has("button", id="copyurl")
    assert 'data-i18n="browser.copy_url"' in HTML
    assert 'data-i18n-title="browser.copy_url_title"' in HTML
    # It is in the bar of the window, with the other doors.
    bar = HTML.split('id="bar"', 1)[1].split("</div>", 1)[0]
    assert 'id="copyurl"' in bar
    # The look of the button is in the stylesheet of the page (the strict
    # policy of the server allows no inline style).
    assert "#bar button.copy" in STYLE


def test_the_door_is_grey_when_there_is_no_page_to_copy():
    """The button is disabled until there is a page of the web to copy."""
    assert re.search(r'id="copyurl"[^>]*\bdisabled\b', HTML, re.S)
    assert "function copyUrl()" in SCRIPT
    assert "function paintCopyButton()" in SCRIPT
    assert "btn.disabled = !copyUrl();" in SCRIPT
    # The page asks the question every time it is painted.
    assert re.search(r"paintQaButton\(\);\s*paintCopyButton\(\);", SCRIPT)
    # And every time the person writes in the bar.
    assert re.search(r'\$\("url"\)\.addEventListener\("input"[^\n]*paintCopyButton\(\)', SCRIPT)


def test_only_a_page_of_the_web_can_be_copied():
    """A blank tab, a local file, an address that is not http(s) and the
    local network of the person are not addresses to paste somewhere."""
    guard = _function(SCRIPT, "copyUrl")
    assert 'parsed.protocol !== "http:"' in guard
    assert 'parsed.protocol !== "https:"' in guard
    assert "isLocalAddress(parsed.hostname)" in guard
    # The address of the page that is open: the tab that is active, or the
    # address the person wrote in the bar.
    assert "function openPageUrl()" in SCRIPT
    assert '$("url")' in _function(SCRIPT, "openPageUrl")


def test_the_click_copies_the_address_of_the_page(copy):
    """One click and the address of the page that is open is on the
    clipboard of the person."""
    answer = copy("https://northwind.example")
    assert answer["copied"] == ["https://northwind.example"]
    # The door was lit: there was a page of the web to copy.
    assert answer["grey"] is False
    # The person is told, in the language of the person.
    assert answer["message"] == "Copied"
    # And the button says it for a moment.
    assert answer["label"] == "Copied"


def test_a_clipboard_that_refuses_falls_back_to_the_old_way(copy):
    """A browser that refuses the clipboard of its own accord: the page
    tries the old way of copying before giving up."""
    answer = copy("https://northwind.example", mode="refuses")
    assert answer["copied"] == ["https://northwind.example"]
    assert answer["message"] == "Copied"


def test_a_browser_without_a_clipboard_copies_the_address_anyway(copy):
    """A browser that has no clipboard of its own: the old way of copying
    is the one that works."""
    answer = copy("https://northwind.example", mode="missing")
    assert answer["copied"] == ["https://northwind.example"]
    assert answer["message"] == "Copied"


def test_a_clipboard_that_is_closed_says_what_happened(copy):
    """No way to copy at all: the person is told, and nothing is copied in
    silence."""
    answer = copy("https://northwind.example", mode="closed")
    assert answer["copied"] == []
    assert "could not be copied" in answer["message"]


def test_nothing_is_copied_when_there_is_no_page(copy):
    """With no page of the web open the door is grey and nothing is
    copied."""
    answer = copy("", mode="works")
    assert answer["copied"] == []
    assert answer["grey"] is True
    assert "Open a page of the web first." in answer["message"]


def test_the_clipboard_is_used_the_way_the_browser_writes_it():
    """The clipboard of the browser is asked first, inside a try, and the
    old way of copying is the fallback."""
    assert "navigator.clipboard" in SCRIPT
    assert "function writeToClipboard(text)" in SCRIPT
    write = _function(SCRIPT, "writeToClipboard")
    assert "clipboard.writeText" in write
    assert "try {" in write and "catch (e)" in write
    assert "reject(" in write
    # The fallback: a box with the address in it, selected and copied.
    old = _function(SCRIPT, "copyWithSelection")
    assert "document.execCommand" in old
    assert "try {" in old and "catch (e)" in old
    # And the two of them are inside the click of the door.
    click = _function(SCRIPT, "copyActiveUrl")
    assert "await writeToClipboard(url);" in click
    assert "catch (e)" in click
    assert "copyWithSelection(url)" in click
    # The click of the door is bound to the button of the bar.
    assert '$("copyurl").addEventListener("click"' in SCRIPT


def test_the_words_of_the_clipboard_are_written_in_both_languages():
    """The door of the clipboard says something in the language of the
    person, and the two dictionaries keep the same keys."""
    en = _words("en")
    es = _words("es")
    for key in COPY_WORDS:
        assert key in en, key + " is missing in English"
        assert key in es, key + " is missing in Spanish"
        assert en[key].strip() and es[key].strip(), key
    assert set(COPY_WORDS) <= set(en)
    assert set(COPY_WORDS) <= set(es)
    # The two languages do not say the same thing with the same words.
    same = sorted(key for key in COPY_WORDS if en[key] == es[key])
    assert not same, same


def test_the_clipboard_ships_no_inline_code():
    """The door of the clipboard is written by the script of the page: no
    handler, no style inside the markup."""
    assert PAGE.inline_scripts == 0
    assert PAGE.style_blocks == 0
    assert PAGE.style_attrs == 0
    assert PAGE.handlers == []
    assert not re.search(r"""\bon[a-z]{3,}\s*=\s*(?:\\?["']|\\?&quot;)""", SCRIPT, re.I)
    assert not re.search(r"""\sstyle\s*=\s*\\?["']""", SCRIPT)
    assert not re.search(r"""setAttribute\(\s*['"](?:style|on[a-z]+)['"]""", SCRIPT, re.I)
    assert not re.search(r"""(?:url\(\s*['"]?|@import\s+['"]?)\s*(?:https?:|wss?:)?//""", STYLE, re.I)


# ── 15. a narrow window ────────────────────────────────────────────────────

def _media_block(query: str) -> str:
    """The rules of one @media block of the stylesheet of the page."""
    match = re.search(r"@media\s*\(" + re.escape(query) + r"\)\s*\{", STYLE)
    assert match, query + ": the block is not there"
    start = match.end() - 1
    depth = 0
    for i in range(start, len(STYLE)):
        if STYLE[i] == "{":
            depth += 1
        elif STYLE[i] == "}":
            depth -= 1
            if depth == 0:
                return STYLE[start:i + 1]
    raise AssertionError(query + ": the braces are not balanced")


def test_the_window_adapts_to_a_narrow_viewport():
    """A split pane and a phone: the window of the browser gets smaller
    instead of breaking."""
    block = _media_block("max-width: 768px")
    # The bar wraps: the doors go to the next line instead of the window
    # scrolling sideways.
    assert "#bar" in block
    assert "flex-wrap: wrap" in block
    # The address keeps a line of its own.
    assert "#url" in block
    # The start page: the search and the shortcuts get smaller.
    assert ".start-form" in block
    assert ".quick" in block
    # The sheets fit the window.
    assert "max-width: calc(100vw - 24px)" in block


def test_the_bar_does_not_overflow_on_a_narrow_window():
    """Nothing of the bar sticks out of a narrow window."""
    block = _media_block("max-width: 768px")
    assert re.search(r"#bar\s*\{[^}]*flex-wrap:\s*wrap", block)
    assert re.search(r"#url\s*\{[^}]*flex:\s*1 1 100%", block)
    assert re.search(r"#url\s*\{[^}]*min-width:\s*0", block)


def test_the_start_page_adapts_to_a_narrow_window():
    """The search goes over the door that goes with it and the shortcuts
    wrap without sticking out of the window."""
    block = _media_block("max-width: 768px")
    assert re.search(r"\.start-form\s*\{[^}]*flex-direction:\s*column", block)
    assert ".start-go" in block
    assert ".quick" in block
    assert ".history-item" in block
    assert ".custom-open" in block


def test_the_sheets_fit_a_narrow_window():
    """The sheets of the page never stick out of the window."""
    block = _media_block("max-width: 768px")
    assert re.search(r"\.bm-box,\s*\.qa-box\s*\{[^}]*max-width:\s*calc\(100vw - 24px\)", block)
    assert ".bm-modal" in block
    assert ".qa-modal" in block


def test_the_panels_of_the_page_go_under_it_on_a_narrow_window():
    """The panel of the Brain and the one of the agent have no room
    beside the page in a narrow window: they go under it."""
    block = _media_block("max-width: 768px")
    assert re.search(r"#main\s*\{[^}]*flex-direction:\s*column", block)
    assert "#ask" in block
    assert "#agent" in block


def test_the_narrow_window_rules_are_in_the_stylesheet_of_the_page():
    """The look of a narrow window is in the stylesheet of the page: no
    inline style and nothing from outside the local server."""
    assert PAGE.style_attrs == 0
    assert not re.search(r"""(?:url\(\s*['"]?|@import\s+['"]?)\s*(?:https?:|wss?:)?//""", STYLE, re.I)
    # The rules of the narrowest windows are still there (a phone).
    assert "@media (max-width: 560px)" in STYLE

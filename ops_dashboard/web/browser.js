// The page of the in-app browser (/browser): the tab strip, the smart
// omnibox, the start page and the panels of the agent.
//
// The page ships no inline code (the strict policy of the server:
// script-src 'self', style-src 'self'): everything it does lives here and
// every style lives in browser.css.

(function () {
  "use strict";

  // ── The words of the page ───────────────────────────────────────────────
  // The language is the person's choice: every word the page writes comes
  // from the dictionary, and the page repaints itself when it changes.
  // A function declaration, not a const: i18n.js declares a global t() as
  // well, and two function declarations may share a name (a const t here
  // would be a SyntaxError).
  function t(key, vars) {
    if (window._i18n && window._i18n.t) return window._i18n.t(key, vars);
    return key;
  }
  // The words arrive over the network: wait for them, or the page would
  // paint keys instead of sentences. i18n.js is deferred, so it runs right
  // before DOMContentLoaded — that is when the dictionary can be asked for.
  var wordsReady = false;
  function whenWords(fn) {
    function go() {
      function done() { wordsReady = true; fn(); }
      if (window._i18n && window._i18n.ready) window._i18n.ready().then(done, done);
      else done();
    }
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", go);
    else go();
  }

  // ── The search engines ──────────────────────────────────────────────────
  // The three doors of the omnibox. The person picks one and it is kept in
  // this browser, so the next visit starts with the same engine.
  var ENGINES = {
    google: { label: "Google", base: "https://www.google.com/search?q=" },
    duckduckgo: { label: "DuckDuckGo", base: "https://duckduckgo.com/?q=" },
    brave: { label: "Brave", base: "https://search.brave.com/search?q=" }
  };
  var DEFAULT_ENGINE = "google";
  var ENGINE_KEY = "cl.browser.engine";        // the engine the person chose
  var EXPERIMENTAL_KEY = "cl.browser.experimental";
  var HISTORY_KEY = "cl.browser.history";      // the recent searches of the person
  var HISTORY_MAX = 12;                       // how many of them are kept

  // A domain: two labels or more, the last one of letters ("example.com",
  // "docs.python.org/3"), with an optional port and path. A single word
  // ("conductloop") is not a domain: it is a search.
  var DOMAIN_RE = /^(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}(?::\d{1,5})?(?:[/?#]\S*)?$/i;

  // "example.com:8080/x" is a host with a port, not a scheme; "mailto:x@y"
  // and "about:blank" are schemes.
  function hasScheme(text) {
    var m = /^([a-z][a-z0-9+.-]*):(.*)$/i.exec(text);
    if (!m) return false;
    if (m[1].indexOf(".") >= 0) return false;
    return !/^[0-9]/.test(m[2]);
  }

  function looksLikeDomain(text) {
    return DOMAIN_RE.test(String(text == null ? "" : text).trim());
  }

  // The address of a search on the chosen engine.
  function searchUrl(query, engine) {
    var chosen = ENGINES[engine] || ENGINES[DEFAULT_ENGINE];
    return chosen.base + encodeURIComponent(String(query == null ? "" : query).trim());
  }

  // What the person typed, ready to be opened:
  //   "https://example.com"  -> the address itself
  //   "example.com"           -> "https://example.com"
  //   "docs.python.org/3"     -> "https://docs.python.org/3"
  //   "how to bake bread"     -> a search on the chosen engine
  //   "conductloop"           -> a search too (one word is not a domain)
  // A scheme that is not http(s) ("about:blank", "mailto:…") is passed
  // through untouched: the desktop app judges it and says why it refuses.
  function normalizeInputToUrl(input, engine) {
    var raw = String(input == null ? "" : input).trim();
    // The quotes of a paste are not part of what was written: a page
    // that copies an address brings them along ("https://example.com"),
    // and a search in quotes is the search itself.
    raw = raw.replace(/^["'“”‘’]+/, "").replace(/["'“”‘’]+$/, "").trim();
    if (!raw) return "";
    if (/^https?:\/\//i.test(raw)) return raw;
    if (looksLikeDomain(raw)) return "https://" + raw;
    if (hasScheme(raw)) return raw;
    return searchUrl(raw, engine);
  }

  // ── The storage of the browser ──────────────────────────────────────────
  // It can be off (a private window, a locked profile): every read is
  // inside a try, and a value that is not there is the default.
  function readStorage(key) {
    try { return localStorage.getItem(key); } catch (e) { return null; }
  }
  function writeStorage(key, value) {
    try { localStorage.setItem(key, value); } catch (e) { /* storage off */ }
  }
  function removeStorage(key) {
    try { localStorage.removeItem(key); } catch (e) { /* storage off */ }
  }
  function storedEngine() {
    var value = readStorage(ENGINE_KEY);
    return (value && ENGINES[value]) ? value : DEFAULT_ENGINE;
  }
  function rememberEngine(id) {
    if (!ENGINES[id]) return;
    writeStorage(ENGINE_KEY, id);
  }
  function experimentalOn() {
    return readStorage(EXPERIMENTAL_KEY) === "1";
  }

  // ── The recent searches ────────────────────────────────────────────────
  // What the person looked for lately: the last queries and addresses, in
  // the browser of the person and never on the server. The start page
  // offers them again, one click away, and one click takes them away.
  // Every read and every write is inside a try: a storage that is off (a
  // private window, a locked profile) is an empty history, never a broken
  // page.
  function readHistory() {
    var raw = readStorage(HISTORY_KEY);
    if (!raw) return [];
    var list = null;
    try { list = JSON.parse(raw); } catch (e) { return []; }
    if (!list || typeof list.length !== "number") return [];
    var out = [];
    for (var i = 0; i < list.length && out.length < HISTORY_MAX; i++) {
      var item = list[i];
      if (!item || typeof item !== "object") continue;
      var url = String(item.url || "").trim();
      if (!url) continue;
      out.push({ text: String(item.text || url), url: url, at: Number(item.at) || 0 });
    }
    return out;
  }
  function writeHistory(list) {
    writeStorage(HISTORY_KEY, JSON.stringify(list || []));
  }
  // One search is one line of the history: the same one goes to the top
  // instead of being written twice.
  function rememberVisit(text, url) {
    var target = String(url || "").trim();
    if (!target) return;
    var list = readHistory().filter(function (item) { return item.url !== target; });
    list.unshift({ text: String(text || target), url: target, at: Date.now() });
    writeHistory(list.slice(0, HISTORY_MAX));
  }
  function clearHistory() {
    removeStorage(HISTORY_KEY);
  }

  // ── The shortcuts of the person ────────────────────────────────────────
  // The quick doors of the start page that the person writes for
  // themselves: a name and an address. They live in the browser of the
  // person and never on the server, like the recent searches.
  var BOOKMARKS_KEY = "cl.browser.bookmarks";   // the shortcuts the person wrote
  var BOOKMARKS_MAX = 16;                       // how many of them are kept

  // Where a lead saved from the browser comes from: the Mini-CRM (/leads)
  // shows it, so a person knows where the prospect was found.
  var LEAD_SOURCE = "browser";
  var LEAD_NAME_MAX = 120;                      // how long the name of a lead is
  var LEAD_NOTES_MAX = 2000;                    // how long the note of a lead is

  // The door of the Mini-CRM (/leads): the page that is open becomes a
  // prospect of the pipeline with one click.
  var LEAD_ENDPOINT = "/api/leads";

  // The door of the inbox of the Brain (/api/capture): the page that is
  // open (its address, its title and a line about it) is thrown into the
  // inbox with one click, to be triaged later.
  var CAPTURE_ENDPOINT = "/api/capture";
  var CAPTURE_SOURCE = "browser";
  var CAPTURE_TEXT_MAX = 2000;                  // how long the note of a capture is

  // The door of the local server that looks at a page of the web and says
  // how it answers and what is wrong with it (the health and the SEO of
  // the page). The same door the workflows of /workflows use.
  var QA_ENDPOINT = "/api/workflows/check-url";

  // The address of a shortcut: only http(s), and a domain without a
  // scheme gets "https://" in front, like the omnibox does. Anything else
  // (a "mailto:", a "javascript:", a sentence) is refused: a shortcut
  // opens a page, it does not run anything.
  function normalizeBookmarkUrl(raw) {
    var text = String(raw == null ? "" : raw).trim();
    if (!text) return { ok: false, url: "", error: "empty" };
    var url = text;
    if (!/^https?:\/\//i.test(url)) {
      if (hasScheme(url)) return { ok: false, url: "", error: "scheme" };
      if (!looksLikeDomain(url)) return { ok: false, url: "", error: "invalid" };
      url = "https://" + url;
    }
    var parsed = null;
    try { parsed = new URL(url); } catch (e) { return { ok: false, url: "", error: "invalid" }; }
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return { ok: false, url: "", error: "scheme" };
    }
    if (!/^[a-z0-9.-]+$/i.test(parsed.hostname)) {
      return { ok: false, url: "", error: "invalid" };
    }
    return { ok: true, url: url, error: "" };
  }
  // The shortcuts of the person, read from the browser of the person.
  // A storage that is off is an empty list, never a broken page.
  function readBookmarks() {
    var raw = readStorage(BOOKMARKS_KEY);
    if (!raw) return [];
    var list = null;
    try { list = JSON.parse(raw); } catch (e) { return []; }
    if (!list || typeof list.length !== "number") return [];
    var out = [];
    for (var i = 0; i < list.length && out.length < BOOKMARKS_MAX; i++) {
      var item = list[i];
      if (!item || typeof item !== "object") continue;
      var title = String(item.title || "").trim();
      var url = String(item.url || "").trim();
      if (!title || !url) continue;
      if (!/^https?:\/\//i.test(url)) continue;
      out.push({ title: title.slice(0, 60), url: url });
    }
    return out;
  }
  function writeBookmarks(list) {
    try {
      localStorage.setItem(BOOKMARKS_KEY, JSON.stringify((list || []).slice(0, BOOKMARKS_MAX)));
      return true;
    } catch (e) {
      return false;   // the storage is off (a private window, a locked profile)
    }
  }
  // A shortcut of the person: a name and an address that opens a page.
  // The list is short on purpose (sixteen at the most) and a storage that
  // is off is an empty list, never a broken page.
  function addBookmark(title, url) {
    var name = String(title == null ? "" : title).trim().slice(0, 60);
    if (!name) return { ok: false, title: "", url: "", error: "title" };
    var clean = normalizeBookmarkUrl(url);
    if (!clean.ok) return { ok: false, title: "", url: "", error: clean.error };
    var list = readBookmarks();
    if (list.length >= BOOKMARKS_MAX) return { ok: false, title: "", url: "", error: "full" };
    list.push({ title: name, url: clean.url });
    if (!writeBookmarks(list)) return { ok: false, title: "", url: "", error: "storage" };
    return { ok: true, title: name, url: clean.url, error: "" };
  }
  // One shortcut goes away: the person takes it away with one click.
  function removeBookmark(url) {
    var target = String(url == null ? "" : url).trim();
    if (!target) return false;
    var list = readBookmarks();
    var kept = list.filter(function (item) { return item.url !== target; });
    if (kept.length === list.length) return false;
    return writeBookmarks(kept);
  }

  // ── The quick bar of the research ───────────────────────────────────────
  // The star next to the address bar saves the page that is open, and the
  // strip under the bar shows the bookmarks and the last searches: one
  // click and the research of a minute ago is open again.
  //
  // They live in the browser of the person, under two keys of their own
  // (never on the server), and every read and every write is inside a
  // try: a storage that is off (a private window, a locked profile) is an
  // empty bar, never a broken page.
  var QUICK_BOOKMARKS_KEY = "cl.browser.quickbookmarks.v1";
  var QUICK_RECENT_KEY = "cl.browser.quickrecent.v1";
  var QUICK_BOOKMARKS_MAX = 12;   // how many bookmarks are kept
  var QUICK_RECENT_MAX = 8;       // how many searches are kept

  // The host of an address: the name of a bookmark when the page has no
  // title of its own.
  function quickHost(url) {
    try { return new URL(url).hostname; } catch (e) { return String(url || ""); }
  }

  // The bookmarks of the star, read from the browser of the person.
  function readQuickBookmarks() {
    var raw = readStorage(QUICK_BOOKMARKS_KEY);
    if (!raw) return [];
    var list = null;
    try { list = JSON.parse(raw); } catch (e) { return []; }
    if (!list || typeof list.length !== "number") return [];
    var out = [];
    for (var i = 0; i < list.length && out.length < QUICK_BOOKMARKS_MAX; i++) {
      var item = list[i];
      if (!item || typeof item !== "object") continue;
      var url = String(item.url || "").trim();
      if (!/^https?:\/\//i.test(url)) continue;
      var title = String(item.title || "").trim().slice(0, 60);
      if (!title) title = quickHost(url);
      out.push({ title: title, url: url });
    }
    return out;
  }
  function writeQuickBookmarks(list) {
    try {
      localStorage.setItem(QUICK_BOOKMARKS_KEY, JSON.stringify((list || []).slice(0, QUICK_BOOKMARKS_MAX)));
      return true;
    } catch (e) {
      return false;   // the storage is off (a private window, a locked profile)
    }
  }
  // One click on the star: the page goes into the bookmarks, and one click
  // more takes it out of them.
  function toggleQuickBookmark(url, title) {
    var target = String(url == null ? "" : url).trim();
    if (!/^https?:\/\//i.test(target)) return { ok: false, added: false, url: "", error: "url" };
    var list = readQuickBookmarks();
    var kept = list.filter(function (item) { return item.url !== target; });
    if (kept.length !== list.length) {
      if (!writeQuickBookmarks(kept)) return { ok: false, added: false, url: target, error: "storage" };
      return { ok: true, added: false, url: target, error: "" };
    }
    if (list.length >= QUICK_BOOKMARKS_MAX) return { ok: false, added: false, url: target, error: "full" };
    var name = String(title == null ? "" : title).trim().slice(0, 60);
    if (!name) name = quickHost(target);
    list.push({ title: name, url: target });
    if (!writeQuickBookmarks(list)) return { ok: false, added: false, url: target, error: "storage" };
    return { ok: true, added: true, url: target, error: "" };
  }
  // One bookmark goes away: the person takes it away with one click.
  function removeQuickBookmark(url) {
    var target = String(url == null ? "" : url).trim();
    if (!target) return false;
    var list = readQuickBookmarks();
    var kept = list.filter(function (item) { return item.url !== target; });
    if (kept.length === list.length) return false;
    return writeQuickBookmarks(kept);
  }

  // The last searches of the person: the queries and the addresses of the
  // research, the newest first. The list is short on purpose (eight at
  // the most): it is a memory of the window, not an archive.
  function readQuickRecent() {
    var raw = readStorage(QUICK_RECENT_KEY);
    if (!raw) return [];
    var list = null;
    try { list = JSON.parse(raw); } catch (e) { return []; }
    if (!list || typeof list.length !== "number") return [];
    var out = [];
    for (var i = 0; i < list.length && out.length < QUICK_RECENT_MAX; i++) {
      var item = list[i];
      if (!item || typeof item !== "object") continue;
      var url = String(item.url || "").trim();
      if (!url) continue;
      out.push({ text: String(item.text || url).slice(0, 80), url: url });
    }
    return out;
  }
  function writeQuickRecent(list) {
    try {
      localStorage.setItem(QUICK_RECENT_KEY, JSON.stringify((list || []).slice(0, QUICK_RECENT_MAX)));
      return true;
    } catch (e) {
      return false;
    }
  }
  // One search is one line of the strip: the same one goes to the top
  // instead of being written twice.
  function rememberQuickRecent(text, url) {
    var target = String(url == null ? "" : url).trim();
    if (!target) return;
    var list = readQuickRecent().filter(function (item) { return item.url !== target; });
    list.unshift({ text: String(text == null ? "" : text).trim().slice(0, 80) || target, url: target });
    writeQuickRecent(list);
  }
  function clearQuickRecent() {
    removeStorage(QUICK_RECENT_KEY);
  }

  // The page the star works on: the tab that is open, or the address that
  // was written in the bar (outside the desktop app there are no tabs at
  // all, and the bar is the only page there is). A blank tab and an
  // address that is not http(s) are not pages to save.
  function quickBookmarkTarget() {
    var tab = activeTab();
    if (tab && !isBlank(tab)) {
      var address = String(tab.url || "").trim();
      if (!/^https?:\/\//i.test(address)) return null;
      return { url: address, title: String(tab.title || "").trim() };
    }
    var bar = $("url");
    var raw = String(bar ? bar.value : "").trim();
    if (!raw) return null;
    var url = normalizeInputToUrl(raw, state.engine);
    if (!/^https?:\/\//i.test(url)) return null;
    return { url: url, title: "" };
  }

  // ── The page as a lead ──────────────────────────────────────────────────
  // A prospect the person is looking at is one click away from the
  // Mini-CRM (/leads): the name of the page (its host when the page has no
  // title), its address and the place it came from.
  //
  // Only a page of the web counts. A blank tab, a local file, an address
  // that is not http(s) and the local network of the person (the server of
  // the app itself included) are not prospects: the tabs of the desktop app
  // cannot reach them anyway.

  // A local address: the server of the app, a page of the LAN, a name of
  // the local network.
  function isLocalAddress(host) {
    var h = String(host == null ? "" : host).toLowerCase();
    if (h.charAt(0) === "[") h = h.replace(/^\[|\]$/g, "");   // an IPv6 host
    if (!h) return true;
    if (h === "localhost" || h === "::1" || h === "0.0.0.0") return true;
    if (h.endsWith(".localhost") || h.endsWith(".local")) return true;
    if (/^127\./.test(h)) return true;
    if (h.indexOf(".") < 0) return true;      // a name of the local network
    var m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(h);
    if (!m) return false;
    var a = Number(m[1]), b = Number(m[2]);
    if (a === 10) return true;
    if (a === 192 && b === 168) return true;
    if (a === 172 && b >= 16 && b <= 31) return true;
    if (a === 169 && b === 254) return true;
    return false;
  }

  // The lead a page would become, or null when the page is not one. The
  // name is the title of the page and its host when the page has no title;
  // the address is the one that is open; the company is the domain of
  // the page and the note says what the person was looking at.
  function leadFor(url, title) {
    var target = pageTargetOf(url, title);
    if (!target) return null;
    var name = target.title || target.host;
    if (!name) return null;
    return {
      name: name.slice(0, LEAD_NAME_MAX),
      company: target.company,
      website: target.url,
      notes: target.notes,
      source: LEAD_SOURCE
    };
  }

  // What the page that is open is: its address, its title and its host.
  // Only a page of the web counts. A blank tab, a local file, an address
  // that is not http(s) ("javascript:", "file:", "ftp:") and the local
  // network of the person (the server of the app itself included) are
  // not pages: the tabs of the desktop app cannot reach them anyway.
  function pageTargetOf(url, title) {
    var address = String(url == null ? "" : url).trim();
    if (!address) return null;
    var parsed = null;
    try { parsed = new URL(address); } catch (e) { return null; }
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
    if (isLocalAddress(parsed.hostname)) return null;
    var host = String(parsed.hostname || "").replace(/^www\./i, "");
    if (!host) return null;
    var name = String(title == null ? "" : title).trim();
    return {
      url: address,
      title: name,
      host: host,
      company: host,
      notes: name ? name + " (" + host + ")" : host
    };
  }

  // The page that is open right now: the tab that is active, or the
  // address the person wrote in the bar (outside the desktop app there
  // are no tabs at all, and the bar is the only page there is).
  function pageTarget() {
    var tab = activeTab();
    if (tab && !isBlank(tab)) {
      return pageTargetOf(tab.url, tab.title);
    }
    var bar = $("url");
    var raw = String(bar ? bar.value : "").trim();
    if (!raw) return null;
    return pageTargetOf(normalizeInputToUrl(raw, state.engine), "");
  }

  // The pure parts of the omnibox are on the window: the tests drive them
  // without a browser, and any other script of the page can ask them.
  window.clBrowser = {
    normalizeInputToUrl: normalizeInputToUrl,
    searchUrl: searchUrl,
    looksLikeDomain: looksLikeDomain,
    engines: ENGINES,
    historyKey: HISTORY_KEY,
    historyLimit: HISTORY_MAX,
    readHistory: readHistory,
    rememberVisit: rememberVisit,
    clearHistory: clearHistory,
    bookmarksKey: BOOKMARKS_KEY,
    bookmarksLimit: BOOKMARKS_MAX,
    readBookmarks: readBookmarks,
    addBookmark: addBookmark,
    removeBookmark: removeBookmark,
    normalizeBookmarkUrl: normalizeBookmarkUrl,
    quickBookmarksKey: QUICK_BOOKMARKS_KEY,
    quickBookmarksLimit: QUICK_BOOKMARKS_MAX,
    quickRecentKey: QUICK_RECENT_KEY,
    quickRecentLimit: QUICK_RECENT_MAX,
    readQuickBookmarks: readQuickBookmarks,
    toggleQuickBookmark: toggleQuickBookmark,
    removeQuickBookmark: removeQuickBookmark,
    readQuickRecent: readQuickRecent,
    rememberQuickRecent: rememberQuickRecent,
    clearQuickRecent: clearQuickRecent,
    quickBookmarkTarget: quickBookmarkTarget,
    toggleQuickBookmarkButton: toggleQuickBookmarkButton,
    leadSource: LEAD_SOURCE,
    leadFor: leadFor,
    leadEndpoint: LEAD_ENDPOINT,
    isLocalAddress: isLocalAddress,
    saveActivePageAsLead: saveActivePageAsLead,
    openLeadForm: openLeadForm,
    closeLeadForm: closeLeadForm,
    saveLeadFromForm: saveLeadFromForm,
    leadFromForm: leadFromForm,
    pageTarget: pageTarget,
    pageTargetOf: pageTargetOf,
    captureEndpoint: CAPTURE_ENDPOINT,
    captureSource: CAPTURE_SOURCE,
    captureText: captureText,
    captureToBrain: captureToBrain,
    paintCaptureButton: paintCaptureButton,
    toast: toast,
    qaEndpoint: QA_ENDPOINT,
    qaUrl: qaUrl,
    runQaCheck: runQaCheck,
    openQaDialog: openQaDialog,
    closeQaDialog: closeQaDialog,
    copyUrl: copyUrl,
    copyActiveUrl: copyActiveUrl,
    onKeyDown: onKeyDown,
    closeActiveTab: closeActiveTab,
    openBookmarkDialog: openBookmarkDialog,
    closeBookmarkDialog: closeBookmarkDialog
  };


  // ── The page ────────────────────────────────────────────────────────────
  var $ = function (id) { return document.getElementById(id); };
  var T = window.__TAURI_INTERNALS__;
  // The tabs are native webviews of the desktop app. Without it there are
  // none, and the page says so instead of failing on every click.
  var hasTauri = !!(T && typeof T.invoke === "function");
  var state = { tabs: [], active: null, engine: storedEngine() };
  // "tauri": the tabs of the desktop app. "web": a plain browser, no tabs.
  // "gate": the tabs are experimental and the person has not turned them on.
  var mode = hasTauri ? "tauri" : "web";
  var editing = false;      // the person is writing in the omnibox
  var lastBlocked = "";
  var pending = null;       // {host, at}: an address the filter may refuse
  var tabsSig = "";
  var loadingSince = {};    // tab id -> when it started loading
  var startShown = false;   // the start page was on screen: it takes the focus
  var sayTimer = null;

  // The headers of a request that sends JSON.
  var JSON_HEADERS = { "Content-Type": "application/json" };

  // The reasons the browser sends back: each one has a word in the
  // dictionary, in the language the person chose.
  var REASON_KEYS = {
    "blocked:loopback": "browser.reason_blocked_loopback",
    "blocked:local_name": "browser.reason_blocked_local_name",
    "blocked:private": "browser.reason_blocked_private",
    "blocked:reserved": "browser.reason_blocked_reserved",
    "blocked:scheme": "browser.reason_blocked_scheme",
    "blocked:userinfo": "browser.reason_blocked_userinfo",
    "invalid_url": "browser.reason_invalid_url",
    "too_many_tabs": "browser.reason_too_many_tabs",
    "macos_14_required": "browser.reason_macos_14_required",
    "platform_unsupported": "browser.reason_platform_unsupported",
    "proxy_unavailable": "browser.reason_proxy_unavailable",
    "extract_timeout": "browser.reason_extract_timeout",
    "extract_too_large": "browser.reason_extract_too_large",
    "extract_bad_result": "browser.reason_extract_bad_result",
    "empty": "browser.reason_empty",
    "bad_url": "browser.reason_bad_url",
    "question_required": "browser.reason_question_required",
    "provider: required": "browser.reason_provider_required"
  };

  // Messages clear themselves after a while; they used to stay until the next
  // one ("Too many tabs" after closing tabs, an old error on a new page…).
  function say(text) {
    var box = $("msg");
    if (!box) return;
    box.textContent = text || "";
    clearTimeout(sayTimer);
    if (text) sayTimer = setTimeout(function () { box.textContent = ""; }, 8000);
  }
  function err(e) {
    var key = REASON_KEYS[String(e)];
    say(key ? t(key) : t("browser.error", { msg: String(e) }));
  }

  // Every call to the desktop app goes through here: it never throws (a
  // missing command is a failure, not a crash) and it always answers with a
  // promise, so a dead call never leaves a button stuck.
  function inv(cmd, args) {
    if (!hasTauri) return Promise.reject("no_desktop");
    try {
      return Promise.resolve(T.invoke(cmd, args || {}));
    } catch (e) {
      return Promise.reject(e);
    }
  }
  // A call whose answer nobody waits for: it is caught here, so the page
  // never leaves an unhandled rejection behind.
  function quietly(promise) {
    return Promise.resolve(promise).catch(function () { });
  }

  // The host of an address, for the addresses the network filter refuses.
  function hostOf(value) {
    try {
      return new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(value) ? value : "https://" + value).hostname;
    } catch (e) { return ""; }
  }
  function activeTab() {
    for (var i = 0; i < state.tabs.length; i++) {
      if (state.tabs[i].id === state.active) return state.tabs[i];
    }
    return null;
  }
  function isBlank(tab) {
    return !tab || !tab.url || tab.url === "about:blank";
  }
  // A page that was refused never finishes loading: the spinner would stay
  // there forever. A page that loads for more than half a minute is stuck
  // too, and the tab shows its name instead of a promise that never ends.
  function busy(tab) {
    if (!tab.loading || tab.blocked) return false;
    var since = loadingSince[tab.id];
    if (since === undefined) { loadingSince[tab.id] = Date.now(); return true; }
    return Date.now() - since < 30000;
  }


  // Rebuild the tab strip only when something visible changed. A rebuild that
  // lands between mousedown and click removes the target and macOS/WebKit
  // drops the click — that was the "first click on the tab bar does nothing".
  function render() {
    var box = $("tabs");
    var sig = state.tabs.map(function (tab) {
      return [tab.id, tab.id === state.active ? "1" : "0", tab.agent || "", busy(tab) ? "1" : "0",
        tab.title || "", tab.url || "", tab.control || ""].join("\x1f");
    }).join("\x1e");
    if (sig !== tabsSig) {
      tabsSig = sig;
      box.textContent = "";
      state.tabs.forEach(function (tab) {
        var el = document.createElement("div");
        el.className = "tab" + (tab.id === state.active ? " active" : "") + (tab.agent ? " agent" : "");
        el.setAttribute("data-id", tab.id);
        var s = document.createElement("span"); s.className = "t";
        var blank = isBlank(tab);
        s.textContent = (tab.agent ? t("browser.agent_prefix") + tab.agent + " · " : "") +
          (busy(tab) && !blank ? "… " : "") +
          (tab.title || (blank ? t("browser.new_tab") : tab.url));
        s.title = tab.url;
        var x = document.createElement("button"); x.textContent = "×"; x.title = t("browser.close_tab");
        x.setAttribute("data-close", "1");
        el.appendChild(s); el.appendChild(x); box.appendChild(el);
      });
    }
    state.tabs.forEach(function (tab) { if (!tab.loading) delete loadingSince[tab.id]; });
    var cur = activeTab();
    if (!editing) {
      $("url").value = cur ? (cur.url === "about:blank" ? "" : cur.url) : "";
    }
    var blocked = (cur && cur.blocked) || "";
    if (blocked && blocked !== lastBlocked) {
      say(t("browser.nav_blocked", {
        reason: blocked.split(" ")[0],
        detail: blocked.split(" ").slice(1).join(" ")
      }));
    }
    lastBlocked = blocked;
    var visible = startVisible();
    $("empty").textContent = (visible || state.tabs.length) ? "" : t("browser.no_tabs");
    // PR 8: agent tab controls (pause / take control / give back).
    var ab = $("agentbar");
    ab.hidden = !(cur && cur.agent);
    if (cur && cur.agent) {
      var who = {
        agent: t("browser.control_agent"),
        paused: t("browser.control_paused"),
        human: t("browser.control_human")
      }[cur.control] || cur.control;
      $("agentlabel").textContent = t("browser.agent_session", { id: cur.agent, who: who });
      $("ag-pause").disabled = cur.control !== "agent";
      $("ag-take").disabled = cur.control === "human";
      $("ag-give").disabled = cur.control === "agent";
    }
    paintStart();
    paintLeadButton();
    paintCaptureButton();
    paintQaButton();
    paintCopyButton();
    paintQuickBar();
    pollApprovals(cur && cur.agent);
  }

  // ── The start page ──────────────────────────────────────────────────────
  // The start page is the page of the window when there is nothing open:
  // no tab at all, or a new blank tab. Outside the desktop app it is the
  // whole page: there are no tabs there to show.
  function startVisible() {
    if (mode === "web") return true;
    if (mode !== "tauri") return false;
    var cur = activeTab();
    return !cur || (isBlank(cur) && !cur.agent);
  }
  // The page the person lands on: the search in the middle of the window,
  // the engine to search with, and the shortcuts that open at once.
  function paintStart() {
    var start = $("start");
    if (!start) return;
    var visible = startVisible();
    start.hidden = !visible;
    if (visible && !startShown) {
      // The search takes the keyboard when the page appears: the person
      // writes straight away.
      try { $("startq").focus(); } catch (e) { }
    }
    startShown = visible;
    paintEngines();
    paintHistory();
    paintBookmarks();
    paintShortcuts();
  }
  // The recent searches of the person, as a list of chips: one click and
  // the page is open again. The list is rebuilt only when it changes, so
  // the start page is not repainted every time the tabs are refreshed.
  var historySig = "";
  function paintHistory() {
    var box = $("historylist");
    if (!box) return;
    var list = readHistory();
    var wrap = $("history");
    if (wrap) wrap.hidden = list.length === 0;
    var sig = list.map(function (item) { return item.url; }).join("\x1f");
    if (sig === historySig) return;
    historySig = sig;
    box.textContent = "";
    list.forEach(function (item) {
      var chip = document.createElement("button");
      chip.type = "button";
      chip.className = "history-item";
      chip.textContent = item.text;
      chip.title = item.url;
      chip.setAttribute("data-url", item.url);
      box.appendChild(chip);
    });
  }
  // The shortcuts of the person: the ones they wrote, next to the ones
  // that come with the page. Each one opens the page with one click, and
  // each one has a discreet button to take it away.
  var bookmarksSig = "";
  function paintBookmarks() {
    var box = $("customlist");
    if (!box) return;
    var list = readBookmarks();
    var wrap = $("custom");
    if (wrap) wrap.hidden = list.length === 0;
    var sig = list.map(function (item) { return item.title + "\x1f" + item.url; }).join("\x1e");
    if (sig === bookmarksSig) return;
    bookmarksSig = sig;
    box.textContent = "";
    list.forEach(function (item) {
      var chip = document.createElement("div");
      chip.className = "custom-item";
      var open = document.createElement("button");
      open.type = "button";
      open.className = "custom-open";
      open.textContent = item.title;
      open.title = item.url;
      open.setAttribute("data-url", item.url);
      var drop = document.createElement("button");
      drop.type = "button";
      drop.className = "custom-remove";
      drop.textContent = "×";
      drop.title = t("browser.bookmark_remove");
      drop.setAttribute("aria-label", t("browser.bookmark_remove"));
      drop.setAttribute("data-remove", item.url);
      chip.appendChild(open);
      chip.appendChild(drop);
      box.appendChild(chip);
    });
  }
  // The quick bar of the research: the bookmarks of the person and the
  // last searches, under the address bar. The list is rebuilt only when
  // it changes, so the bar of the window is not repainted every time the
  // tabs are refreshed.
  var quickSig = "";
  function paintQuickBar() {
    var bar = $("quickbar");
    if (!bar) return;
    var marks = readQuickBookmarks();
    var recent = readQuickRecent();
    var sig = marks.map(function (item) { return item.title + "\x1f" + item.url; }).join("\x1e") +
      "\x1d" + recent.map(function (item) { return item.text + "\x1f" + item.url; }).join("\x1e");
    if (sig !== quickSig) {
      quickSig = sig;
      // The bookmarks of the person: one click and the page is open again,
      // and the discreet cross takes the bookmark away.
      var mbox = $("qbmlist");
      if (mbox) {
        mbox.textContent = "";
        marks.forEach(function (item) {
          var chip = document.createElement("div");
          chip.className = "qb-item";
          var open = document.createElement("button");
          open.type = "button";
          open.className = "qb-open";
          open.textContent = item.title;
          open.title = item.url;
          open.setAttribute("data-url", item.url);
          var drop = document.createElement("button");
          drop.type = "button";
          drop.className = "qb-remove";
          drop.textContent = "×";
          drop.title = t("browser.qbm_remove");
          drop.setAttribute("aria-label", t("browser.qbm_remove"));
          drop.setAttribute("data-remove", item.url);
          chip.appendChild(open);
          chip.appendChild(drop);
          mbox.appendChild(chip);
        });
      }
      var mrow = $("qbmarksrow");
      if (mrow) mrow.hidden = marks.length === 0;
      // The last searches: one click and the research of a minute ago is
      // open again.
      var rbox = $("qbrecentlist");
      if (rbox) {
        rbox.textContent = "";
        recent.forEach(function (item) {
          var chip = document.createElement("button");
          chip.type = "button";
          chip.className = "qb-open";
          chip.textContent = item.text;
          chip.title = item.url;
          chip.setAttribute("data-url", item.url);
          rbox.appendChild(chip);
        });
      }
      var rrow = $("qbrecentrow");
      if (rrow) rrow.hidden = recent.length === 0;
    }
    bar.hidden = marks.length === 0 && recent.length === 0;
    paintQuickBookmarkButton();
  }
  // The star of the address bar: it says if the page that is open is in
  // the bookmarks of the person (and what the next click is going to do).
  function paintQuickBookmarkButton() {
    var btn = $("qbm");
    if (!btn) return;
    var target = quickBookmarkTarget();
    var saved = false;
    if (target) {
      var marks = readQuickBookmarks();
      for (var i = 0; i < marks.length; i++) {
        if (marks[i].url === target.url) { saved = true; break; }
      }
    }
    btn.textContent = saved ? "★" : "☆";
    btn.setAttribute("aria-pressed", saved ? "true" : "false");
    btn.disabled = !target;
    if (!wordsReady) return;
    var label = saved ? t("browser.qbm_title_saved") : t("browser.qbm_title");
    btn.title = label;
    btn.setAttribute("aria-label", label);
  }
  // One click on the star: the page that is open goes into the bookmarks
  // of the person, and one click more takes it out of them.
  function toggleQuickBookmarkButton() {
    var target = quickBookmarkTarget();
    if (!target) { say(t("browser.qbm_no_page")); return false; }
    var result = toggleQuickBookmark(target.url, target.title);
    if (!result.ok) {
      if (result.error === "full") say(t("browser.qbm_full"));
      else if (result.error === "storage") say(t("browser.bookmark_error_storage"));
      else say(t("browser.qbm_no_page"));
      return false;
    }
    paintQuickBar();
    say(result.added ? t("browser.qbm_added") : t("browser.qbm_removed"));
    return true;
  }
  // The keys of the browser, written the way the platform of the person
  // writes them: ⌘ on the Mac, Ctrl everywhere else. They are shown when
  // the words are there: a line of keys is worse than no line at all.
  function paintShortcuts() {
    var box = $("startkeys");
    if (!box) return;
    if (!wordsReady) { box.hidden = true; return; }
    box.hidden = false;
    var mod = shortcutMod();
    box.textContent = [
      mod + "L " + t("browser.shortcuts_address"),
      "/ " + t("browser.shortcuts_search"),
      mod + "T " + t("browser.shortcuts_new_tab"),
      mod + "R " + t("browser.shortcuts_reload"),
      mod + "W " + t("browser.shortcuts_close_tab")
    ].join("  ·  ");
  }
  function paintEngines() {
    var pills = $("engines").querySelectorAll("[data-engine]");
    for (var i = 0; i < pills.length; i++) {
      var on = pills[i].getAttribute("data-engine") === state.engine;
      pills[i].classList.toggle("on", on);
      pills[i].setAttribute("aria-pressed", on ? "true" : "false");
    }
    var picker = $("engine");
    if (picker) picker.value = state.engine;
  }
  function pickEngine(id) {
    if (!ENGINES[id]) return;
    state.engine = id;
    rememberEngine(id);
    paintEngines();
  }
  // Open an address: in the tab that is active, or in a new tab when there is
  // none. Outside the desktop app there is no tab at all, and the address
  // opens in a new tab of the browser that is reading the page.
  function openAddress(url) {
    if (!url) return;
    if (!hasTauri) { openOutside(url); return; }
    pending = { host: hostOf(url), at: Date.now() };
    if (state.active) {
      inv("browser_navigate", { id: state.active, url: url }).then(refresh).catch(err);
    } else {
      inv("browser_open", { url: url }).then(refresh).catch(err);
    }
  }
  // Outside the desktop app the page cannot drive a native tab: the address
  // opens in a new tab of the browser that is reading it, and the person is
  // told where it went (a browser that blocks the pop-up says so too).
  function openOutside(url) {
    var win = null;
    try { win = window.open(url, "_blank", "noopener"); } catch (e) { win = null; }
    say(win ? t("browser.fallback_opened") : t("browser.fallback_blocked"));
  }


  // PR 9: the agent's click/type that need your OK. Bound to the page as the
  // agent read it: if the page changes, the approval is discarded.
  var apState = { sid: null, at: 0, key: "" };
  function pollApprovals(sid) {
    var box = $("approvals");
    if (!sid) { if (!box.hidden) { box.hidden = true; box.textContent = ""; apState.key = ""; sendBounds(); } return; }
    var now = Date.now();
    if (apState.sid === sid && now - apState.at < 1500) return;
    apState.sid = sid; apState.at = now;
    fetch("/api/sessions/" + sid + "/browser-approvals", { credentials: "same-origin" })
      .then(function (r) { return r.json(); }).then(function (j) {
        var rows = (j && j.approvals) || [];
        var key = rows.map(function (a) { return a.id; }).join(",");
        if (key === apState.key) return;
        apState.key = key; box.textContent = "";
        rows.forEach(function (a) {
          var p = a.payload || {}, row = document.createElement("div"); row.className = "ap";
          var label = document.createElement("span");
          label.textContent = (a.summary || t("browser.browser_action")) + " — " + (p.url || "");
          label.title = JSON.stringify(p.element || {}) + (p.text !== undefined ? "\ntext: " + p.text : "");
          var ok = document.createElement("button"); ok.textContent = t("browser.approve");
          var no = document.createElement("button"); no.textContent = t("browser.reject");
          function decide(d) {
            ok.disabled = no.disabled = true;
            api("/api/sessions/" + sid + "/browser-approvals", { id: a.id, decision: d })
              .catch(err).then(function () { apState.at = 0; apState.key = ""; });
          }
          ok.onclick = function () { decide("approve"); };
          no.onclick = function () { decide("reject"); };
          row.appendChild(label); row.appendChild(ok); row.appendChild(no); box.appendChild(row);
        });
        var was = box.hidden; box.hidden = rows.length === 0;
        if (was !== box.hidden) sendBounds();
      }).catch(function () { });
  }
  function refresh() {
    if (!hasTauri) return Promise.resolve();
    return inv("browser_list").then(function (l) {
      state.tabs = l.tabs || []; state.active = l.active;
      (l.new_window_requests || []).forEach(function (u) {
        inv("browser_open", { url: u }).catch(err);
      });
      if (pending && Date.now() - pending.at > 15000) pending = null;
      if (pending && (l.recent_blocks || []).indexOf(pending.host) >= 0) {
        say(t("browser.blocked_local", { host: pending.host }));
        pending = null;
      }
      render();
    }).catch(err);
  }
  function api(path, body) {
    return fetch(path, { method: "POST", credentials: "same-origin",
      headers: JSON_HEADERS, body: JSON.stringify(body || {}) })
      .then(function (r) { return r.json().then(function (j) { if (!r.ok || !j.ok) throw (j.message || j.error || r.status); return j; }); });
  }

  // The omnibox: what the person typed becomes an address, or a search on
  // the engine they chose.
  function go() {
    var raw = $("url").value.trim();
    editing = false;
    say("");
    if (!raw) { render(); return; }   // an empty bar goes nowhere
    var url = normalizeInputToUrl(raw, state.engine);
    rememberVisit(raw, url);
    rememberQuickRecent(raw, url);
    paintQuickBar();
    openAddress(url);
  }

  function sendBounds() {
    var view = $("viewport");
    if (!view) return;
    var r = view.getBoundingClientRect();
    if (r.width < 50 || r.height < 50) return;
    quietly(inv("browser_set_bounds", { x: r.left, y: r.top, width: r.width, height: r.height }));
  }
  function focusUrlBar() {
    try { $("url").focus(); $("url").select(); } catch (e) { }
  }
  // Is the person writing in a box? A key that belongs to the page (the
  // slash of the omnibox) must not steal the keyboard from a field.
  function isTypingTarget(target) {
    if (!target) return false;
    var tag = String(target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select") return true;
    if (target.isContentEditable) return true;
    return false;
  }
  // The search of the start page: the keyboard goes there when a tab opens.
  function focusStartSearch() {
    try { $("startq").focus(); } catch (e) { }
  }

  // ── The keys of the browser ────────────────────────────────────────────
  // The three keys everybody already has in the fingers: the address bar,
  // a new tab and a reload. The page takes them before the browser that
  // is reading it does, so the window behaves like the one they know.
  function isApple() {
    try {
      var nav = window.navigator || {};
      var info = String(nav.platform || nav.userAgent || "");
      return /Mac|iPhone|iPad|iPod/.test(info);
    } catch (e) { return false; }
  }
  // The keys are written the way the platform of the person writes them.
  function shortcutMod() {
    return isApple() ? "⌘" : "Ctrl+";
  }
  // A new tab: the desktop app opens a blank one and the page waits for
  // it; outside the desktop app there are no tabs and the page says so.
  // The focus goes where the caller asks for: the bar of the window for
  // the button, the search of the start page for the key.
  function openNewTab(focus) {
    var to = focus || focusUrlBar;
    say(""); editing = false;
    if (!hasTauri) { say(t("browser.fallback_note_short")); to(); return; }
    return inv("browser_open", { url: "" }).then(refresh).then(function () {
      to();
      quietly(inv("browser_focus_ui")).then(to, to);
      // A few retries: the new child webview can grab focus after create.
      setTimeout(to, 50);
      setTimeout(to, 200);
      setTimeout(to, 400);
    }).catch(err);
  }
  // The reload of the tab that is open. With no tab at all (a plain
  // browser) the page itself is what is on screen: it is the one that
  // reloads.
  function reloadActive() {
    if (state.active) { inv("browser_reload", { id: state.active }).catch(err); return; }
    try { location.reload(); } catch (e) { }
  }
  // The tab that is open goes away with the key everybody knows (⌘W).
  // The page takes the key before the browser that is reading it does,
  // but only when there is a tab to close: with no tabs at all (a plain
  // browser) the key belongs to the browser that is reading the page.
  function closeActiveTab() {
    var tab = activeTab();
    if (!tab) return false;
    inv("browser_close", { id: tab.id }).then(refresh).catch(err);
    return true;
  }
  function onKeyDown(ev) {
    if (!ev) return;
    // The slash of the browsers everybody knows: it takes the omnibox, so
    // the person types the address without taking the mouse. It only
    // works when the person is not writing in a box (a "/" in a note is
    // a "/"), and never with the command key (that is ⌘L).
    if (ev.key === "/" && !ev.metaKey && !ev.ctrlKey && !ev.altKey) {
      if (isTypingTarget(ev.target)) return;
      ev.preventDefault();
      focusUrlBar();
      return;
    }
    // The keys of the browser: the letter with the command key of the
    // platform, and nothing else (a shift or an alt is another shortcut).
    if (!(ev.metaKey || ev.ctrlKey)) return;
    if (ev.altKey || ev.shiftKey) return;
    var key = String(ev.key || "").toLowerCase();
    if (key === "l") {
      // The address bar takes the keyboard and its text is selected: the
      // person writes over what was there.
      ev.preventDefault();
      focusUrlBar();
      return;
    }
    if (key === "t") {
      // A new tab, with the cursor in the search of the start page.
      ev.preventDefault();
      if (!hasTauri) { focusStartSearch(); return; }
      openNewTab(focusStartSearch);
      return;
    }
    if (key === "r") {
      // The tab that is open loads again.
      ev.preventDefault();
      reloadActive();
      return;
    }
    if (key === "w") {
      // The tab that is open goes away. With no tab at all the key is
      // left to the browser that is reading the page, and the sheets of
      // the page (the form of a shortcut, the report of the QA check)
      // keep the key: nothing happens behind them.
      if (bookmarkDialogOpen || qaDialogOpen) return;
      if (!closeActiveTab()) return;
      ev.preventDefault();
    }
  }
  document.addEventListener("keydown", onKeyDown);


  // ── The form of a shortcut ──────────────────────────────────────────────
  // A small dialog over the start page: a name and an address, and
  // nothing else. It is a real dialog for the screen reader (the markup
  // says role="dialog" and aria-modal="true"), Escape closes it and the
  // focus comes back to the button that opened it.
  var bookmarkReturnFocus = null;
  var bookmarkDialogOpen = false;
  function bookmarkErrorText(kind) {
    if (kind === "title") return t("browser.bookmark_error_title");
    if (kind === "full") return t("browser.bookmark_error_full");
    if (kind === "storage") return t("browser.bookmark_error_storage");
    return t("browser.bookmark_error_url");
  }
  function showBookmarkError(kind) {
    var box = $("bm-error");
    if (!box) return;
    box.textContent = bookmarkErrorText(kind);
    box.hidden = false;
  }
  function hideBookmarkError() {
    var box = $("bm-error");
    if (!box) return;
    box.textContent = "";
    box.hidden = true;
  }
  function openBookmarkDialog() {
    var modal = $("bm-modal");
    if (!modal) return;
    bookmarkReturnFocus = document.activeElement;
    $("bm-title-input").value = "";
    $("bm-url-input").value = "";
    hideBookmarkError();
    modal.hidden = false;
    bookmarkDialogOpen = true;
    try { $("bm-title-input").focus(); } catch (e) { }
  }
  function closeBookmarkDialog() {
    var modal = $("bm-modal");
    if (!modal) return;
    modal.hidden = true;
    bookmarkDialogOpen = false;
    hideBookmarkError();
    var back = bookmarkReturnFocus;
    bookmarkReturnFocus = null;
    if (back && typeof back.focus === "function") {
      try { back.focus(); } catch (e) { }
    }
  }
  // The form of a shortcut: a name and an address that opens a page.
  function saveBookmark() {
    var title = String($("bm-title-input").value || "").trim();
    var url = String($("bm-url-input").value || "").trim();
    var saved = addBookmark(title, url);
    if (!saved.ok) { showBookmarkError(saved.error); return false; }
    closeBookmarkDialog();
    paintBookmarks();
    say(t("browser.bookmark_saved"));
    return true;
  }


  // ── The door to the Mini-CRM ────────────────────────────────────────────
  // The lead the page that is open would become, or null when the page
  // that is open is not a page of the web.
  function leadTarget() {
    var tab = activeTab();
    if (tab && !isBlank(tab)) return leadFor(tab.url, tab.title);
    var bar = $("url");
    var raw = String(bar ? bar.value : "").trim();
    if (!raw) return null;
    return leadFor(normalizeInputToUrl(raw, state.engine), "");
  }
  // The doors of the Mini-CRM are grey when there is no page to save, and
  // they light up when there is one.
  function paintLeadButton() {
    var btn = $("savelead");
    if (!btn) return;
    btn.disabled = !leadTarget();
    var form = $("leadedit");
    if (form) form.disabled = !leadTarget();
  }
  // The word of a click that worked (or that did not): it appears for a
  // moment over the page and goes away. The bar of the page says it too,
  // but the bar keeps the word for a long time and the toast does not
  // cover what the person is reading.
  var toastTimer = null;
  function toast(message, isError) {
    var box = $("toast");
    if (!box) return;
    box.textContent = String(message || "");
    box.className = "toast show" + (isError ? " err" : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      var again = $("toast");
      if (!again) return;
      again.className = "toast";
      again.textContent = "";
    }, 2600);
  }
  // Send the lead to the Mini-CRM (/leads). The request is safe: whatever
  // the server says, the person is told what happened and the button
  // comes back, so the click can be tried again.
  async function postLead(body) {
    say(t("browser.lead_saving"));
    try {
      var answer = await fetch(LEAD_ENDPOINT, {
        method: "POST", credentials: "same-origin",
        headers: JSON_HEADERS, body: JSON.stringify(body)
      });
      var json = (await answer.json()) || {};
      if (!answer.ok || !json.ok) throw (json.error || json.message || answer.status);
      var word = t("browser.lead_saved", { name: body.name });
      say(word);
      toast(word);
      return true;
    } catch (e) {
      var msg = t("browser.lead_failed", { msg: String(e && e.message ? e.message : e) });
      say(msg);
      toast(msg, true);
      return false;
    } finally {
      paintLeadButton();
    }
  }
  // Save the page that is open in the Mini-CRM (/leads) with one click:
  // the name, the company, the address and the note are already written.
  async function saveActivePageAsLead() {
    var target = leadTarget();
    if (!target) { say(t("browser.lead_no_page")); toast(t("browser.lead_no_page"), true); return false; }
    var btn = $("savelead");
    if (btn) btn.disabled = true;
    var saved = await postLead(target);
    return saved;
  }


  // ── The form of the lead ───────────────────────────────────────────────
  // The same lead, but written by the person before it is saved: the form
  // opens with the page that is open already in it (the name, the company
  // of the domain, the address and a note about what was seen), so the
  // person only has to correct what is wrong.
  var leadFormOpen = false;
  function showLeadError(text) {
    var box = $("lp-error");
    if (!box) return;
    box.textContent = String(text || "");
    box.hidden = !text;
  }
  function hideLeadError() {
    showLeadError("");
  }
  function openLeadForm() {
    var panel = $("leadpanel");
    var target = leadTarget();
    if (!panel || !target) { say(t("browser.lead_no_page")); toast(t("browser.lead_no_page"), true); return false; }
    $("lp-name").value = target.name || "";
    $("lp-company").value = target.company || "";
    $("lp-website").value = target.website || "";
    $("lp-notes").value = target.notes || "";
    hideLeadError();
    panel.hidden = false;
    leadFormOpen = true;
    try { $("lp-name").focus(); } catch (e) { }
    return true;
  }
  function closeLeadForm() {
    var panel = $("leadpanel");
    if (panel) panel.hidden = true;
    leadFormOpen = false;
    hideLeadError();
  }
  // The lead of the form: the four fields the Mini-CRM knows. A name is
  // needed (a lead without a name is not a lead) and the address has to
  // be an address of the web.
  function leadFromForm() {
    var name = String($("lp-name").value || "").trim();
    if (!name) return { ok: false, error: t("browser.lead_error_name"), body: null };
    var website = String($("lp-website").value || "").trim();
    if (website && !/^https?:\/\//i.test(website)) {
      return { ok: false, error: t("browser.lead_error_url"), body: null };
    }
    return {
      ok: true,
      error: "",
      body: {
        name: name.slice(0, LEAD_NAME_MAX),
        company: String($("lp-company").value || "").trim().slice(0, LEAD_NAME_MAX),
        website: website,
        notes: String($("lp-notes").value || "").trim().slice(0, LEAD_NOTES_MAX),
        source: LEAD_SOURCE
      }
    };
  }
  async function saveLeadFromForm() {
    var lead = leadFromForm();
    if (!lead.ok) { showLeadError(lead.error); return false; }
    var btn = $("lp-save");
    if (btn) btn.disabled = true;
    var saved = await postLead(lead.body);
    if (btn) btn.disabled = false;
    if (saved) closeLeadForm();
    return saved;
  }


  // ── The page in the inbox of the Brain ─────────────────────────────────
  // One click and the page that is open is thrown into the inbox of the
  // Brain (/api/capture): its address, its title and a line about it. The
  // inbox is where the person triages what they found later.
  //
  // Only a page of the web counts: a blank tab, a local file, an address
  // that is not http(s) and the local network of the person are not
  // pages, so the door stays grey.
  function paintCaptureButton() {
    var btn = $("capturebrain");
    if (!btn) return;
    btn.disabled = !pageTarget();
  }
  // The note of the capture: the title of the page and its address.
  function captureText(target) {
    var head = String(target.title || "").trim() || String(target.host || "").trim();
    return ((head ? head + "\n" : "") + target.url).slice(0, CAPTURE_TEXT_MAX);
  }
  async function captureToBrain() {
    var target = pageTarget();
    if (!target) {
      say(t("browser.capture_no_page"));
      toast(t("browser.capture_no_page"), true);
      return false;
    }
    var btn = $("capturebrain");
    if (btn) btn.disabled = true;
    say(t("browser.capture_saving"));
    try {
      var answer = await fetch(CAPTURE_ENDPOINT, {
        method: "POST", credentials: "same-origin",
        headers: JSON_HEADERS,
        body: JSON.stringify({
          kind: "url",
          url: target.url,
          text: captureText(target),
          source: CAPTURE_SOURCE
        })
      });
      var json = (await answer.json()) || {};
      if (!answer.ok || !json.ok) throw (json.error || json.message || answer.status);
      var word = t("browser.capture_done", { title: target.title || target.host });
      say(word);
      toast(word);
      return true;
    } catch (e) {
      var msg = t("browser.capture_failed", { msg: String(e && e.message ? e.message : e) });
      say(msg);
      toast(msg, true);
      return false;
    } finally {
      paintCaptureButton();
    }
  }


  // ── The QA check of the page that is open ───────────────────────────────
  // One click and the local server looks at the page that is open: how it
  // answers, how long it took, what its title is and what is wrong with
  // it (no title, no description, a slow answer, an error). The report
  // comes back in a small sheet over the page, which the person takes
  // away with one click (or with the Escape key).
  //
  // Only a page of the web can be looked at: a blank tab, a local file, an
  // address that is not http(s) and the local network of the person (the
  // server of the app itself included) are not pages the server can look
  // at, so the door stays grey.

  // The address of the page that is open: the tab that is active, or the
  // address the person wrote in the bar (outside the desktop app there are
  // no tabs at all, and the bar is the only page there is).
  function openPageUrl() {
    var tab = activeTab();
    if (tab && !isBlank(tab)) return String(tab.url || "").trim();
    var bar = $("url");
    return String(bar ? bar.value : "").trim();
  }
  // The address the QA check can look at, or an empty string when the page
  // that is open is not a page of the web.
  function qaUrl() {
    var address = openPageUrl();
    if (!address) return "";
    var parsed = null;
    try { parsed = new URL(address); } catch (e) { return ""; }
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "";
    if (isLocalAddress(parsed.hostname)) return "";
    return address;
  }
  // The door of the QA check is grey when there is no page to look at, and
  // it lights up when there is one.
  function paintQaButton() {
    var btn = $("qa");
    if (!btn) return;
    btn.disabled = !qaUrl();
  }

  // The sheet of the report: a dialog over the page (the markup says
  // role="dialog" and aria-modal="true"), Escape closes it and the focus
  // comes back to the button that opened it.
  var qaReturnFocus = null;
  var qaDialogOpen = false;
  function openQaDialog() {
    var modal = $("qa-modal");
    if (!modal) return;
    qaReturnFocus = document.activeElement;
    modal.hidden = false;
    qaDialogOpen = true;
    try { $("qa-close").focus(); } catch (e) { }
  }
  function closeQaDialog() {
    var modal = $("qa-modal");
    if (!modal) return;
    modal.hidden = true;
    qaDialogOpen = false;
    var back = qaReturnFocus;
    qaReturnFocus = null;
    if (back && typeof back.focus === "function") {
      try { back.focus(); } catch (e) { }
    }
  }
  // A line of the report: a paragraph with a look of its own.
  function qaLine(cls, text) {
    var el = document.createElement("p");
    el.className = cls;
    el.textContent = String(text == null ? "" : text);
    return el;
  }
  // The word of a warning: the one of the dictionary when the code is
  // known, the words of the server otherwise.
  function qaWarningText(warning, report) {
    var code = String((warning && warning.code) || "");
    var vars = {
      ms: String((report && report.latency_ms) || ""),
      status: String((report && report.status_code) || "")
    };
    var key = "browser.qa_warn_" + code;
    var word = t(key, vars);
    if (word && word !== key) return word;
    return String((warning && warning.message) || code);
  }
  // The reason why a check did not finish: the word of the dictionary when
  // the code is known, the words of the server otherwise.
  function qaFailureText(report) {
    var code = String((report && report.error) || "");
    var key = "browser.qa_err_" + code;
    var word = t(key);
    if (word && word !== key) return word;
    return String((report && report.message) || code);
  }
  // The report of the check, in the sheet: the status of the answer, the
  // time it took, the title of the page and what is wrong with it.
  function paintQaReport(report, failure) {
    var status = $("qa-status");
    var latency = $("qa-latency");
    var title = $("qa-title");
    var titleLine = $("qa-title-line");
    var box = $("qa-result");
    if (status) status.textContent = "—";
    if (latency) latency.textContent = "—";
    if (title) title.textContent = "";
    if (titleLine) titleLine.hidden = true;
    if (!box) return;
    box.textContent = "";
    if (!report) {
      box.appendChild(qaLine("qa-failed", t("browser.qa_failed", { msg: failure })));
      return;
    }
    if (report.ok !== true) {
      box.appendChild(qaLine("qa-failed", t("browser.qa_failed", { msg: qaFailureText(report) })));
      return;
    }
    if (status) status.textContent = String(report.status_code == null ? "—" : report.status_code);
    if (latency) latency.textContent = String(report.latency_ms == null ? "—" : report.latency_ms) + " ms";
    var name = String(report.title || "").trim();
    if (name && title) {
      title.textContent = name;
      if (titleLine) titleLine.hidden = false;
    }
    var warnings = Array.isArray(report.warnings) ? report.warnings : [];
    if (!warnings.length) {
      box.appendChild(qaLine("qa-ok", t("browser.qa_no_warnings")));
      return;
    }
    box.appendChild(qaLine("qa-sub", t("browser.qa_warnings")));
    var list = document.createElement("ul");
    list.className = "qa-warnings";
    for (var i = 0; i < warnings.length; i++) {
      var item = document.createElement("li");
      item.textContent = qaWarningText(warnings[i], report);
      list.appendChild(item);
    }
    box.appendChild(list);
  }
  // Run the QA check of the page that is open. The request is safe:
  // whatever the server says, the person is told what happened and the
  // button comes back, so the click can be tried again.
  async function runQaCheck() {
    var url = qaUrl();
    if (!url) { say(t("browser.qa_no_page")); return false; }
    var btn = $("qa");
    if (btn) btn.disabled = true;
    say(t("browser.qa_checking"));
    var report = null;
    var failure = "";
    try {
      var answer = await fetch(QA_ENDPOINT, {
        method: "POST", credentials: "same-origin",
        headers: JSON_HEADERS, body: JSON.stringify({ url: url })
      });
      var json = (await answer.json()) || {};
      report = json;
      if (!answer.ok && report.ok !== false) {
        // The server refused the check: the body of the answer says why.
        report = { ok: false, error: json.error || "", message: json.message || String(answer.status) };
      }
    } catch (e) {
      failure = String(e && e.message ? e.message : e);
    } finally {
      paintQaButton();
    }
    paintQaReport(report, failure);
    openQaDialog();
    if (!report) say(t("browser.qa_failed", { msg: failure }));
    else if (report.ok !== true) say(t("browser.qa_failed", { msg: qaFailureText(report) }));
    else say(t("browser.qa_done"));
    return !!(report && report.ok === true);
  }


  // ── The address of the page, on the clipboard ──────────────────────────
  // The door of the clipboard: one click and the address of the page that
  // is open is on the clipboard of the person, to paste somewhere else.
  //
  // Only a page of the web counts: a blank tab, a local file, an address
  // that is not http(s) and the local network of the person are not
  // addresses worth pasting somewhere else.
  function copyUrl() {
    var address = openPageUrl();
    if (!address) return "";
    var parsed = null;
    try { parsed = new URL(address); } catch (e) { return ""; }
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "";
    if (isLocalAddress(parsed.hostname)) return "";
    return address;
  }
  // The door of the clipboard is grey when there is no page of the web to
  // copy, and it lights up when there is one.
  function paintCopyButton() {
    var btn = $("copyurl");
    if (!btn) return;
    btn.disabled = !copyUrl();
  }
  // The button says "Copied" for a moment: the person sees that the click
  // worked. Then it goes back to what it says.
  var copyTimer = null;
  function flashCopied() {
    var btn = $("copyurl");
    if (!btn) return;
    btn.textContent = t("browser.copy_copied");
    clearTimeout(copyTimer);
    copyTimer = setTimeout(function () {
      var again = $("copyurl");
      if (again) again.textContent = t("browser.copy_url");
    }, 1600);
  }
  // The clipboard of the browser, the way it is written today. The promise
  // of the browser says whether it worked: it refuses in a page that is
  // not secure and in a browser that does not want to.
  function writeToClipboard(text) {
    return new Promise(function (resolve, reject) {
      try {
        var clipboard = (typeof navigator !== "undefined") ? navigator.clipboard : null;
        if (!clipboard || typeof clipboard.writeText !== "function") {
          reject(new Error("no clipboard"));
          return;
        }
        Promise.resolve(clipboard.writeText(text)).then(resolve, reject);
      } catch (e) {
        reject(e);
      }
    });
  }
  // The old way of copying, for the browser that has no clipboard of its
  // own: a box with the address in it, out of sight, selected and copied.
  function copyWithSelection(text) {
    try {
      var box = document.createElement("textarea");
      box.className = "copy-helper";
      box.value = text;
      document.body.appendChild(box);
      try {
        box.select();
        return document.execCommand("copy") === true;
      } finally {
        document.body.removeChild(box);
      }
    } catch (e) {
      return false;
    }
  }
  // The address of the page that is open goes to the clipboard. Whatever
  // the clipboard says, the person is told in the language of the person
  // and the door comes back, so the click can be tried again.
  async function copyActiveUrl() {
    var url = copyUrl();
    if (!url) { say(t("browser.copy_no_page")); return false; }
    var copied = false;
    try {
      await writeToClipboard(url);
      copied = true;
    } catch (e) {
      // The clipboard of the browser refused (or there is none): the old
      // way of copying is tried before giving up.
      copied = copyWithSelection(url);
    }
    if (copied) {
      flashCopied();
      say(t("browser.copy_copied"));
    } else {
      say(t("browser.copy_failed"));
    }
    paintCopyButton();
    return copied;
  }


  // ── The events of the page ──────────────────────────────────────────────
  // Act on pointerdown so a refresh cannot eat the gesture (see tabsSig).
  $("tabs").addEventListener("pointerdown", function (ev) {
    var tab = ev.target.closest(".tab");
    if (!tab || !$("tabs").contains(tab)) return;
    var id = tab.getAttribute("data-id");
    if (!id) return;
    if (ev.target.closest("[data-close]")) {
      inv("browser_close", { id: id }).then(refresh).catch(err);
      return;
    }
    editing = false;
    inv("browser_activate", { id: id }).then(refresh).then(function () {
      var cur = activeTab();
      if (cur && isBlank(cur) && !cur.agent) {
        try { $("url").focus(); } catch (e) { }
      }
    }).catch(err);
  });
  // When the pointer enters the chrome, take the keyboard back from the page
  // webview so the next click is not spent only on focus.
  ["tabs", "bar", "quickbar", "msg", "agentbar", "approvals"].forEach(function (id) {
    var el = $(id);
    if (!el) return;
    el.addEventListener("pointerenter", function () {
      quietly(inv("browser_focus_ui"));
    });
  });
  $("url").addEventListener("input", function () { editing = true; paintLeadButton(); paintCaptureButton(); paintQaButton(); paintCopyButton(); paintQuickBookmarkButton(); });
  $("url").addEventListener("blur", function () { editing = false; });
  $("url").addEventListener("keydown", function (e) {
    if (e.key === "Enter") {
      // The bar is not a form, but the page may be inside one: the key
      // belongs to the search, not to a submit that goes nowhere.
      e.preventDefault();
      go();
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      editing = false;
      $("url").blur();
      render();
    }
  });
  $("startform").addEventListener("submit", function (e) {
    e.preventDefault();
    var raw = $("startq").value.trim();
    if (!raw) return;
    $("startq").value = "";
    var url = normalizeInputToUrl(raw, state.engine);
    rememberVisit(raw, url);
    rememberQuickRecent(raw, url);
    paintQuickBar();
    openAddress(url);
  });
  $("startq").addEventListener("keydown", function (e) {
    if (e.key === "Escape") { e.preventDefault(); $("startq").blur(); }
  });
  $("engines").addEventListener("click", function (ev) {
    var pill = ev.target.closest("[data-engine]");
    if (!pill || !$("engines").contains(pill)) return;
    pickEngine(pill.getAttribute("data-engine"));
  });
  $("engine").addEventListener("change", function () { pickEngine($("engine").value); });
  $("quick").addEventListener("click", function (ev) {
    var item = ev.target.closest("[data-url]");
    if (!item || !$("quick").contains(item)) return;
    openAddress(item.getAttribute("data-url"));
  });
  // The recent searches: one click and the page is open again.
  $("historylist").addEventListener("click", function (ev) {
    var item = ev.target.closest("[data-url]");
    if (!item || !$("historylist").contains(item)) return;
    var url = item.getAttribute("data-url");
    if (!url) return;
    rememberVisit(item.textContent, url);
    openAddress(url);
  });
  // One click and the history is gone: the list of the person is theirs.
  $("historyclear").addEventListener("click", function () {
    clearHistory();
    paintHistory();
    say(t("browser.history_cleared"));
  });
  // The shortcuts of the person: one click and the page is open again,
  // and the discreet cross takes the shortcut away.
  $("customlist").addEventListener("click", function (ev) {
    var drop = ev.target.closest("[data-remove]");
    if (drop && $("customlist").contains(drop)) {
      if (!removeBookmark(drop.getAttribute("data-remove"))) return;
      paintBookmarks();
      say(t("browser.bookmark_removed"));
      return;
    }
    var item = ev.target.closest("[data-url]");
    if (!item || !$("customlist").contains(item)) return;
    openAddress(item.getAttribute("data-url"));
  });
  // The star of the address bar: one click and the page that is open is in
  // the bookmarks of the person, and one click more takes it out.
  $("qbm").addEventListener("click", function () {
    toggleQuickBookmarkButton();
  });
  // The bookmarks of the quick bar: one click and the page is open again,
  // and the discreet cross takes the bookmark away.
  $("qbmlist").addEventListener("click", function (ev) {
    var drop = ev.target.closest("[data-remove]");
    if (drop && $("qbmlist").contains(drop)) {
      if (!removeQuickBookmark(drop.getAttribute("data-remove"))) return;
      paintQuickBar();
      say(t("browser.qbm_removed"));
      return;
    }
    var item = ev.target.closest("[data-url]");
    if (!item || !$("qbmlist").contains(item)) return;
    var url = item.getAttribute("data-url");
    if (!url) return;
    rememberQuickRecent(item.textContent, url);
    openAddress(url);
  });
  // The last searches of the quick bar: one click and the research of a
  // minute ago is open again.
  $("qbrecentlist").addEventListener("click", function (ev) {
    var item = ev.target.closest("[data-url]");
    if (!item || !$("qbrecentlist").contains(item)) return;
    var url = item.getAttribute("data-url");
    if (!url) return;
    rememberQuickRecent(item.textContent, url);
    openAddress(url);
  });
  // One click and the last searches are gone: the list of the person is
  // theirs.
  $("qrecentclear").addEventListener("click", function () {
    clearQuickRecent();
    paintQuickBar();
    say(t("browser.qrecent_cleared"));
  });
  // The form of a shortcut: the button that opens it, the one that
  // closes it and the form itself.
  $("addshortcut").addEventListener("click", function () { openBookmarkDialog(); });
  $("bm-modal-close").addEventListener("click", function () { closeBookmarkDialog(); });
  $("bm-cancel").addEventListener("click", function () { closeBookmarkDialog(); });
  $("bm-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    saveBookmark();
  });
  // A click on the dark space around the form closes it, like the sheets
  // of the other pages of the app.
  $("bm-modal").addEventListener("click", function (ev) {
    if (ev.target === $("bm-modal")) closeBookmarkDialog();
  });
  // Escape closes the form of a shortcut and the sheet of the QA check:
  // the way out for the people who type. The key of the browser (⌘W and
  // the others) needs the command key, so the two never fight.
  document.addEventListener("keydown", function (ev) {
    if (!ev || ev.key !== "Escape") return;
    if (qaDialogOpen) {
      ev.preventDefault();
      closeQaDialog();
      return;
    }
    // The form of the lead is not a dialog: the Escape key closes it too.
    if (leadFormOpen) {
      ev.preventDefault();
      closeLeadForm();
      return;
    }
    if (!bookmarkDialogOpen) return;
    ev.preventDefault();
    closeBookmarkDialog();
  });
  $("newtab").addEventListener("click", function () { openNewTab(); });
  // PR 6: Save page. Extraction runs in the tab (Readability, hidden
  // nodes dropped); the backend re-validates and stores it as source="web".
  $("clip").addEventListener("click", function () {
    if (!state.active) { say(t("browser.open_page_first")); return; }
    var btn = $("clip"); btn.disabled = true; say(t("browser.saving"));
    inv("browser_extract", { id: state.active }).then(function (page) {
      return fetch("/api/web/clip", {
        method: "POST", credentials: "same-origin",
        headers: JSON_HEADERS, body: JSON.stringify(page)
      }).then(function (r) { return r.json().then(function (j) { if (!r.ok || !j.ok) throw (j.error || r.status); return j; }); });
    }).then(function (j) {
      say(t("browser.saved", { title: j.title }) + (j.truncated ? t("browser.truncated") : ""));
    }).catch(err).then(function () { btn.disabled = false; });
  });
  // The page that is open becomes a lead of the Mini-CRM (/leads): one
  // click, and the prospect is in the pipeline.
  $("savelead").addEventListener("click", function () {
    quietly(saveActivePageAsLead());
  });
  // The same lead, written by the person before it is saved: the form
  // opens with the page that is open already in it.
  $("leadedit").addEventListener("click", function () {
    openLeadForm();
  });
  $("lp-cancel").addEventListener("click", function () { closeLeadForm(); });
  $("leadform").addEventListener("submit", function (ev) {
    ev.preventDefault();
    quietly(saveLeadFromForm());
  });
  // The page that is open goes into the inbox of the Brain: one click,
  // and it is there to be triaged later.
  $("capturebrain").addEventListener("click", function () {
    quietly(captureToBrain());
  });
  // The health and the SEO of the page that is open: one click and the
  // local server looks at it and says what it finds.
  $("qa").addEventListener("click", function () {
    quietly(runQaCheck());
  });
  // The sheet of the report: the button that closes it and the dark space
  // around it.
  $("qa-close").addEventListener("click", function () { closeQaDialog(); });
  $("qa-done").addEventListener("click", function () { closeQaDialog(); });
  $("qa-modal").addEventListener("click", function (ev) {
    if (ev.target === $("qa-modal")) closeQaDialog();
  });
  // The address of the page that is open goes to the clipboard of the
  // person: one click, and it is there to paste somewhere else.
  $("copyurl").addEventListener("click", function () {
    quietly(copyActiveUrl());
  });


  // PR 7: ask the Brain about the open page. The answer is plain text
  // (textContent): no Markdown/HTML rendering of model output here.
  $("asktoggle").addEventListener("click", function () {
    var a = $("ask"); a.hidden = !a.hidden; sendBounds();
    if (!a.hidden) $("question").focus();
  });
  $("askgo").addEventListener("click", function () {
    if (!state.active) { say(t("browser.open_page_first")); return; }
    var q = $("question").value.trim();
    if (!q) { err("question_required"); return; }
    var btn = $("askgo"); btn.disabled = true; $("answer").textContent = t("browser.thinking"); say("");
    inv("browser_extract", { id: state.active }).then(function (page) {
      return fetch("/api/brain/ask-page", {
        method: "POST", credentials: "same-origin",
        headers: JSON_HEADERS, body: JSON.stringify({ question: q, page: page })
      }).then(function (r) { return r.json().then(function (j) { if (!r.ok || !j.ok) throw (j.message || j.error || r.status); return j; }); });
    }).then(function (j) {
      $("answer").textContent = j.answer;
      var notes = [];
      if (j.redactions) notes.push(t("browser.redacted", { n: j.redactions }));
      if (j.truncated) notes.push(t("browser.page_truncated"));
      if (notes.length) say(notes.join(" · "));
    }).catch(function (e) { $("answer").textContent = ""; err(e); })
      .then(function () { btn.disabled = false; });
  });
  function control(c) {
    if (!state.active) return;
    inv("browser_agent_control", { id: state.active, control: c }).then(refresh).catch(err);
  }
  $("ag-pause").addEventListener("click", function () { control("paused"); });
  $("ag-take").addEventListener("click", function () { control("human"); });
  $("ag-give").addEventListener("click", function () { control("agent"); });
  // The agent needs a provider, a model and a key: start from the first
  // provider that is set up instead of three empty boxes.
  var agentFilled = false;
  function fillAgentDefaults() {
    if (agentFilled) return;
    agentFilled = true;
    if (!$("ag-budget").value) $("ag-budget").value = "0.50";
    fetch("/api/brain/providers", { credentials: "same-origin" })
      .then(function (r) { return r.json(); }).then(function (rows) {
        var p = (rows || []).filter(function (x) { return x.available && x.name !== "mock"; })[0];
        if (!p) { say(t("browser.no_provider")); return; }
        if (!$("ag-provider").value) $("ag-provider").value = p.name;
        if (!$("ag-model").value && p.model) $("ag-model").value = p.model;
        if (!$("ag-key").value && (p.key_storage === "keychain" || p.key_storage === "vault")) {
          $("ag-key").value = "byok." + p.name + ".default";
        }
      }).catch(function () { });
  }
  $("agenttoggle").addEventListener("click", function () {
    var a = $("agent"); a.hidden = !a.hidden; sendBounds();
    if (!a.hidden) fillAgentDefaults();
  });
  $("ag-start").addEventListener("click", function () {
    var eur = parseFloat($("ag-budget").value);
    var body = { provider: $("ag-provider").value.trim(), model: $("ag-model").value.trim(),
      key_ref: $("ag-key").value.trim() || undefined, budget_cost_cents: Math.round(eur * 100),
      prompt: $("ag-prompt").value.trim(), browser_mode: $("ag-act").checked ? "act" : "read" };
    if (!body.prompt) { say(t("browser.describe_task")); return; }
    if (!(eur > 0)) { say(t("browser.set_budget")); return; }
    var btn = $("ag-start"); btn.disabled = true; say(t("browser.starting"));
    api("/api/sessions/browser", body).then(function (j) {
      if (!j.bridge_available) say(t("browser.no_bridge"));
      return api("/api/sessions/" + j.session.id + "/start").then(function () {
        say(t("browser.agent_started", { id: j.session.id }));
      });
    }).catch(err).then(function () { btn.disabled = false; });
  });
  $("back").addEventListener("click", function () { if (state.active) inv("browser_back", { id: state.active }).catch(err); });
  $("fwd").addEventListener("click", function () { if (state.active) inv("browser_forward", { id: state.active }).catch(err); });
  $("reload").addEventListener("click", function () { if (state.active) inv("browser_reload", { id: state.active }).catch(err); });

  // Native webviews sit above this page. The app hides them as soon as the
  // window starts loading another page and shows them when this one loads
  // (lib.rs). Asking from here on pagehide/visibilitychange went wrong: the
  // call made while leaving was frozen with the page in the history cache and
  // delivered on the way back, hiding the tabs again.
  // Back from the history cache (Go › Back, ⌘[) the script does not run again.
  window.addEventListener("pageshow", function (e) {
    if (!e.persisted) return;
    say(""); editing = false; sendBounds();
    inv("browser_set_visible", { visible: true }).then(refresh).catch(err);
  });
  // The last net: a promise nobody caught says so in the bar instead of
  // dying quietly in the console.
  window.addEventListener("unhandledrejection", function (e) {
    if (e && e.preventDefault) e.preventDefault();
    err(e && e.reason ? e.reason : "unknown");
  });


  // ── The beginning ───────────────────────────────────────────────────────
  // Platform gate: the browser only exists on macOS. Elsewhere the server
  // says so (GET /api/platform) and the page shows why instead of offering
  // to enable it.
  function checkPlatform() {
    return fetch("/api/platform", { credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (p) {
        if (!p || !p.browser || p.browser.available !== false) return false;
        var u = $("unsupported");
        whenWords(function () {
          u.textContent = p.browser.message || t("browser.not_available");
          u.hidden = false;
        });
        ["tabs", "bar", "quickbar", "msg", "agentbar", "approvals", "main"].forEach(function (id) {
          var el = $(id); if (el) el.classList.add("gone");
        });
        return true;
      })
      .catch(function () { return false; });   // unknown: leave the page as it was
  }

  // The tabs of the desktop app are experimental: the person turns them on
  // once and the choice is kept in this browser.
  function showGate() {
    mode = "gate";
    $("start").hidden = true;
    $("gate").hidden = false;
    $("tabs").classList.add("gone");
    $("bar").classList.add("gone");
    $("quickbar").classList.add("gone");
    $("msg").classList.add("gone");
  }
  $("enable").addEventListener("click", function () {
    writeStorage(EXPERIMENTAL_KEY, "1");
    location.reload();
  });

  // Outside the desktop app there are no tabs: the page keeps the search,
  // the engine and the shortcuts, and says what is missing.
  function showFallback() {
    $("tabs").classList.add("gone");
    $("startnote").hidden = false;
    ["back", "fwd", "reload", "newtab", "agenttoggle", "asktoggle", "clip", "capturebrain", "savelead", "leadedit", "qa", "copyurl"].forEach(function (id) {
      var el = $(id);
      if (el) el.disabled = true;
    });
  }

  if (typeof ResizeObserver === "function") new ResizeObserver(sendBounds).observe($("viewport"));
  window.addEventListener("resize", sendBounds);
  sendBounds();

  // The words arrive over the network: the page waits for them before it
  // paints, and it paints again in the new language when they change.
  whenWords(function () {
    if (window._i18n && window._i18n.onLocaleChange) {
      window._i18n.onLocaleChange(function () {
        tabsSig = "";   // the tab strip is rebuilt, so it says it in the new language
        bookmarksSig = "";   // and so are the shortcuts of the person
        quickSig = "";   // and so are the bookmarks and the last searches
        render();
      });
    }
    paintEngines();
    paintShortcuts();
    quickSig = "";   // the quick bar is painted again, in the language of the person
    paintQuickBar();
  });

  checkPlatform().then(function (unsupported) {
    if (unsupported) return;
    if (!hasTauri) { showFallback(); render(); return; }
    if (!experimentalOn()) { showGate(); return; }
    inv("browser_set_visible", { visible: true }).then(refresh).catch(err);
    setInterval(refresh, 800);
  });
})();

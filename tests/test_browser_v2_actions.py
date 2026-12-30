"""Browser v2: the 1-click capture to the Brain, the 1-click lead, the
smart omnibox and the zero-500 hardening of the routes of the browser.

Three things are locked in here, and they are the three things task #288
is about:

1. **The two doors of the bar.** The page that is open goes into the
   inbox of the Brain (``POST /api/capture``) with one click, and it
   becomes a prospect of the Mini-CRM (``POST /api/leads``) with one
   click (or with the small form of the lead, written with the page that
   is open). Both doors are grey when there is no page of the web to
   capture or to save, and both say what happened when the server says
   no.

2. **The smart omnibox.** The slash takes the omnibox when the person
   is not writing in a box, and the quotes of a paste are not part of the
   address.

3. **No 500 in the browser.** Every route of the browser answers with a
   status and never with the traceback of the server: a body that is not
   JSON, a body that is not an object, a field of the wrong type, an
   address that is not http(s) and a failure nobody expected are a 400,
   a 404, a 409, a 413 or a clean 503.

The logic of the page is not read but run: the script of the page is
loaded in node with a page that has no browser around it, and the answers
are the ones a person would get. The routes are walked by the real
server of the product on an ephemeral port, against a throwaway
database: no network, no provider, no keys.

    pytest tests/test_browser_v2_actions.py -v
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

# The page the tests are about: nobody real, nothing that leaves the
# machine.
PAGE_URL = "https://northwind.example/case-studies"
PAGE_TITLE = "Northwind — Case studies"

# What a broken answer of the server looks like in the body.
_ERROR_MARKERS = (
    "Traceback (most recent call last)",
    "internal server error",
    "TemplateNotFound",
    "jinja2.exceptions",
)

# The doors of the two new actions.
CAPTURE_ENDPOINT = "/api/capture"
LEAD_ENDPOINT = "/api/leads"

# The words of the two doors and of the form of the lead, in both
# languages.
CAPTURE_WORDS = (
    "capture_button",
    "capture_title",
    "capture_saving",
    "capture_done",
    "capture_failed",
    "capture_no_page",
)

LEAD_FORM_WORDS = (
    "lead_form_button",
    "lead_form_title",
    "lead_field_name",
    "lead_field_name_ph",
    "lead_field_company",
    "lead_field_company_ph",
    "lead_field_website",
    "lead_field_website_ph",
    "lead_field_notes",
    "lead_field_notes_ph",
    "lead_form_save",
    "lead_form_cancel",
    "lead_error_name",
    "lead_error_url",
)


def _words(lang: str) -> dict:
    path = I18N / f"browser.{lang}.json"
    return json.loads(path.read_text(encoding="utf-8"))["browser"]


# ── the page of the tests: the script of /browser in node ──────────────────
# A page with no browser around it: the elements are fakes, the storage
# of the browser works (and can be broken on purpose) and the server of
# the app is faked too, so every request the page makes is written down.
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
process.on("unhandledRejection", function (e) {
  process.stderr.write("unhandled rejection: " + ((e && e.stack) || String(e)) + "\\n");
  process.exit(3);
});
"""

# The same page, asked about the two doors of the bar: the steps are read
# one after the other and every answer is written down.
ACTIONS_HARNESS = DOM + """
global._i18n = {
  t: function (key, vars) {
    return vars ? key + " " + JSON.stringify(vars) : key;
  },
  ready: function () { return Promise.resolve(); },
  onLocaleChange: function () { }
};
global.calls = [];
// The page starts with the form of the lead closed (the HTML says so).
global.document.getElementById("leadpanel").hidden = true;
global.fetch = function (url, opts) {
  var path = String(url);
  global.calls.push({
    url: path,
    method: (opts && opts.method) || "GET",
    body: (opts && opts.body) || null
  });
  if (path === "/api/platform") {
    return Promise.resolve({
      ok: true,
      json: function () { return Promise.resolve({}); }
    });
  }
  if (__MODE__ === "error") {
    return Promise.resolve({
      ok: false,
      status: 400,
      json: function () { return Promise.resolve({ ok: false, error: "nope" }); }
    });
  }
  if (__MODE__ === "offline") {
    return Promise.reject(new Error("the server is not there"));
  }
  return Promise.resolve({
    ok: true,
    json: function () { return Promise.resolve({ ok: true, id: 7, lead: { id: 3 } }); }
  });
};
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
var steps = __STEPS__;
var out = [];
function step(i) {
  if (i >= steps.length) { finish(); return; }
  var one = steps[i];
  var action = one[0];
  var value = null;
  if (action === "capture") value = api.captureToBrain();
  else if (action === "lead") value = api.saveActivePageAsLead();
  else if (action === "openform") value = api.openLeadForm();
  else if (action === "saveform") value = api.saveLeadFromForm();
  else if (action === "set") {
    global.document.getElementById(one[1]).value = one[2];
  } else if (action === "key") {
    var prevented = 0;
    var target = one[2] ? { tagName: String(one[2]).toUpperCase() } : null;
    api.onKeyDown({
      key: one[1], target: target,
      metaKey: false, ctrlKey: false, altKey: false, shiftKey: false,
      preventDefault: function () { prevented++; }
    });
    value = prevented;
  } else if (action === "toast") {
    value = api.toast(one[1], one[2] === "err");
  } else if (action === "tick") {
    value = new Promise(function (r) { setTimeout(r, 40); });
  } else if (action === "call") {
    value = api[one[1]].apply(api, one[2] || []);
  }
  Promise.resolve(value).then(function (result) {
    out.push({ action: action, result: result === undefined ? null : result });
    step(i + 1);
  }).catch(function (e) {
    out.push({ action: action, error: String((e && e.message) || e) });
    step(i + 1);
  });
}
function finish() {
  var el = function (id) { return global.document.getElementById(id); };
  var box = el("toast");
  process.stdout.write(JSON.stringify({
    steps: out,
    calls: global.calls,
    message: el("msg").textContent,
    toast: { text: box.textContent, className: box.className },
    form: {
      hidden: el("leadpanel").hidden,
      name: el("lp-name").value,
      company: el("lp-company").value,
      website: el("lp-website").value,
      notes: el("lp-notes").value,
      error: el("lp-error").textContent,
      errorShown: el("lp-error").hidden === false
    },
    focused: global.focused || null,
    grey: {
      capture: el("capturebrain").disabled,
      lead: el("savelead").disabled,
      leadform: el("leadedit").disabled
    }
  }));
  process.exit(0);
}
setTimeout(function () { step(0); }, 60);
"""


@pytest.fixture(scope="module")
def page(tmp_path_factory):
    """The script of the page, run in node with a page that has no browser.

    The steps are what the person does: "capture" (the click of the door
    of the inbox), "lead" (the click of the door of the Mini-CRM),
    "openform" and "saveform" (the form of the lead), "set" (writing in a
    field of the form), "key" (a key of the keyboard) and "toast".
    """
    if not NODE:
        if os.environ.get("CI"):
            pytest.fail("node is required in CI to run the script of the page")
        pytest.skip("node is not installed")

    def ask(steps, tab=None, mode="ok"):
        path = tmp_path_factory.mktemp("browser-v2") / "harness.js"
        path.write_text(
            ACTIONS_HARNESS.replace("__SCRIPT__", json.dumps(str(WEB / "browser.js")))
            .replace("__STEPS__", json.dumps(steps))
            .replace("__TAB__", json.dumps(tab))
            .replace("__MODE__", json.dumps(mode)),
            encoding="utf-8",
        )
        done = subprocess.run([NODE, str(path)], capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, "the script of /browser did not run:\n" + done.stderr
        return json.loads(done.stdout)

    return ask


# ── the server of the tests ───────────────────────────────────────────────

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """The real handler on a real port, with a throwaway database.

    The pattern of the other server tests: a temporary path for the
    database, the schema of that database, and the handler of the product
    on an ephemeral port. The environment is restored when the module is
    done, so the rest of the suite never sees this database.
    """
    data_dir = tmp_path_factory.mktemp("browser-v2")
    db_path = data_dir / "browser.db"

    patch = pytest.MonkeyPatch()
    patch.setenv("CONDUCTLOOP_DB_PATH", str(db_path))
    patch.setenv("OPS_DATA_DIR", str(data_dir))

    from ops_dashboard import brain, db
    from ops_dashboard.server import DashboardHandler
    from ops_dashboard.sessions import providers

    patch.setattr(db, "DB_PATH", db_path)
    db.init_db()

    # The brain of the tests reads a config of its own (empty): the keys of
    # the machine that runs them are not part of these answers.
    patch.setattr(brain, "CONFIG_PATH", data_dir / "config.json")
    patch.setattr(brain, "ask_with_deadline", lambda *_a, **_k: "The answer of the tests.")
    # No provider is set up: a session that asks for none is refused, and
    # the answer does not depend on the keys of the machine.
    patch.setattr(providers, "session_defaults",
                  lambda: dict(provider=None, model=None, flat_rate=False,
                               budget_cost_cents=providers.DEFAULT_BUDGET_CENTS))

    class _QuietHandler(DashboardHandler):
        def log_message(self, *_a):  # silence per-request stderr noise
            pass

    port = _free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _QuietHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        patch.undo()


@pytest.fixture(autouse=True)
def _the_sessions_of_a_test_do_not_outlive_it(server):
    """The sessions of a test are forgotten before the next one."""
    yield
    from ops_dashboard import db

    with db.db() as conn:
        conn.execute("DELETE FROM path_claims")
        conn.execute("DELETE FROM session_messages")
        conn.execute("DELETE FROM session_events")
        conn.execute("DELETE FROM session_tasks")
        conn.execute("DELETE FROM agent_sessions")
        conn.execute("DELETE FROM agent_logs WHERE action = 'approval_proposed'")


def _request(base: str, method: str, path: str, payload=None, *,
             raw: bytes | None = None) -> tuple[int, object, str]:
    """(status, the headers, the body as text) of a request.

    A 400 or a 500 is a status and not an exception: the tests are about
    them.
    """
    data = raw
    if data is None and payload is not None:
        data = json.dumps(payload).encode("utf-8")
    headers = {"Accept-Language": "en"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, response.headers, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read().decode("utf-8", "replace")


def _post(base: str, path: str, payload=None, *, raw: bytes | None = None):
    """(status, the answer as an object, the answer as text).

    The object is None when the answer is not JSON: a route that answers
    with something else is a failure of its own.
    """
    status, _headers, text = _request(base, "POST", path, payload, raw=raw)
    try:
        return status, json.loads(text), text
    except ValueError:
        return status, None, text


def _get(base: str, path: str):
    status, _headers, text = _request(base, "GET", path)
    try:
        return status, json.loads(text), text
    except ValueError:
        return status, None, text


def _looks_like_a_server_error(text: str) -> bool:
    """True when the body of the answer carries the traceback of the server."""
    return any(marker in text for marker in _ERROR_MARKERS)


# ── the sweep: no route of the browser answers with a 500 ─────────────────

GOOD_CLIP = json.dumps(dict(url=PAGE_URL, title=PAGE_TITLE,
                            text="Northwind 4.2 is out.")).encode()
GOOD_ASK = json.dumps(dict(question="What does this page announce?",
                            page=dict(url=PAGE_URL, title=PAGE_TITLE,
                                      text="Northwind 4.2 is out."),
                            provider="mock")).encode()
GOOD_CAPTURE = json.dumps(dict(kind="url", url=PAGE_URL, text=PAGE_TITLE,
                               source="browser")).encode()
GOOD_LEAD = json.dumps(dict(name="Northwind", company="northwind.example",
                             website=PAGE_URL, notes="the page of the release notes",
                             source="browser")).encode()

# Every route of the browser (and the two doors the page of the browser
# uses: the inbox of the Brain and the Mini-CRM), with the bodies a
# request can carry: the good ones, the empty ones, the broken ones, the
# ones of the wrong type and the ones with an address that is not a page
# of the web. The last field says whether the answer has to be a
# refusal: a body nobody could send is never a 200.
SWEEP = (
    ("page", "GET", "/browser", None, False),
    ("stylesheet", "GET", "/browser.css", None, False),
    ("clip", "POST", "/api/web/clip", GOOD_CLIP, False),
    ("clip empty", "POST", "/api/web/clip", b"{}", True),
    ("clip broken", "POST", "/api/web/clip", b"{not json", True),
    ("clip list", "POST", "/api/web/clip", b"[1, 2]", True),
    ("clip string", "POST", "/api/web/clip", b'"a page"', True),
    ("clip null", "POST", "/api/web/clip", b"null", True),
    ("clip no body", "POST", "/api/web/clip", b"", True),
    ("clip bad url type", "POST", "/api/web/clip", b'{"url": 5}', True),
    ("clip javascript", "POST", "/api/web/clip",
     b'{"url": "javascript:alert(1)", "text": "x"}', True),
    ("clip file", "POST", "/api/web/clip",
     b'{"url": "file:///etc/hosts", "text": "x"}', True),
    ("clip ftp", "POST", "/api/web/clip",
     b'{"url": "ftp://northwind.example", "text": "x"}', True),
    ("clip credentials", "POST", "/api/web/clip",
     b'{"url": "https://me:secret@northwind.example", "text": "x"}', True),
    ("clip bad text type", "POST", "/api/web/clip",
     b'{"url": "https://northwind.example", "text": 5}', True),
    ("clip bad html type", "POST", "/api/web/clip",
     b'{"url": "https://northwind.example", "html": 5}', True),
    ("ask", "POST", "/api/brain/ask-page", GOOD_ASK, False),
    ("ask empty", "POST", "/api/brain/ask-page", b"{}", True),
    ("ask broken", "POST", "/api/brain/ask-page", b"{not json", True),
    ("ask list", "POST", "/api/brain/ask-page", b"[1, 2]", True),
    ("ask bad page", "POST", "/api/brain/ask-page",
     b'{"question": "What?", "page": "a page"}', True),
    ("ask no page", "POST", "/api/brain/ask-page",
     b'{"question": "What?"}', True),
    ("ask javascript page", "POST", "/api/brain/ask-page",
     b'{"question": "What?", "page": {"url": "javascript:alert(1)", "text": "x"}}', True),
    ("ask file page", "POST", "/api/brain/ask-page",
     b'{"question": "What?", "page": {"url": "file:///etc/hosts", "text": "x"}}', True),
    ("ask ftp page", "POST", "/api/brain/ask-page",
     b'{"question": "What?", "page": {"url": "ftp://northwind.example", "text": "x"}}', True),
    ("ask bad question type", "POST", "/api/brain/ask-page",
     b'{"question": 5, "page": {"url": "https://northwind.example", "text": "x"}}', True),
    ("ask bad provider type", "POST", "/api/brain/ask-page",
     b'{"question": "What?", "provider": 5, "page": {"url": "https://northwind.example", "text": "x"}}', False),
    ("ask unknown provider", "POST", "/api/brain/ask-page",
     b'{"question": "What?", "provider": "northwind-ai", "page": {"url": "https://northwind.example", "text": "x"}}', True),
    ("capture", "POST", "/api/capture", GOOD_CAPTURE, False),
    ("capture empty", "POST", "/api/capture", b"{}", True),
    ("capture broken", "POST", "/api/capture", b"{not json", True),
    ("capture list", "POST", "/api/capture", b"[1, 2]", True),
    ("capture bad kind", "POST", "/api/capture",
     b'{"kind": 5, "text": "a note"}', True),
    ("capture bad url type", "POST", "/api/capture",
     b'{"kind": "url", "url": 5, "text": "a note"}', True),
    ("capture bad text type", "POST", "/api/capture",
     b'{"kind": "url", "text": 5}', True),
    ("capture empty content", "POST", "/api/capture",
     b'{"kind": "url", "text": "   "}', True),
    ("lead", "POST", "/api/leads", GOOD_LEAD, False),
    ("lead empty", "POST", "/api/leads", b"{}", True),
    ("lead broken", "POST", "/api/leads", b"{not json", True),
    ("lead list", "POST", "/api/leads", b"[1, 2]", True),
    ("lead bad name", "POST", "/api/leads", b'{"name": {"a": 1}}', True),
    ("lead boolean name", "POST", "/api/leads", b'{"name": true}', True),
    ("lead bad status", "POST", "/api/leads",
     b'{"name": "Northwind", "status": "not-a-status"}', True),
    ("lead bad website", "POST", "/api/leads",
     b'{"name": "Northwind", "website": {"a": 1}}', True),
    ("session", "POST", "/api/sessions/browser",
     b'{"provider": "mock", "browser_mode": "read"}', False),
    ("session empty", "POST", "/api/sessions/browser", b"{}", True),
    ("session broken", "POST", "/api/sessions/browser", b"{not json", True),
    ("session bad provider", "POST", "/api/sessions/browser",
     b'{"provider": "northwind-ai"}', True),
    ("session bad provider type", "POST", "/api/sessions/browser",
     b'{"provider": 5}', True),
    ("session bad mode", "POST", "/api/sessions/browser",
     b'{"provider": "mock", "browser_mode": "off"}', True),
    ("session bad budget", "POST", "/api/sessions/browser",
     b'{"provider": "mock", "budget_cost_cents": "500"}', True),
    ("session bad iterations", "POST", "/api/sessions/browser",
     b'{"provider": "mock", "max_iterations": "many"}', True),
    ("mode unknown", "POST", "/api/sessions/999999/browser-mode",
     b'{"browser_mode": "act"}', True),
    ("mode good", "POST", "/api/sessions/{sid}/browser-mode",
     b'{"browser_mode": "act"}', False),
    ("mode broken", "POST", "/api/sessions/{sid}/browser-mode", b"{not json", True),
    ("mode no value", "POST", "/api/sessions/{sid}/browser-mode", b"{}", True),
    ("mode bad value", "POST", "/api/sessions/{sid}/browser-mode",
     b'{"browser_mode": "off"}', True),
    ("mode bad type", "POST", "/api/sessions/{sid}/browser-mode",
     b'{"browser_mode": 5}', True),
    ("approvals unknown", "GET", "/api/sessions/999999/browser-approvals", None, True),
    ("approvals not a number", "GET", "/api/sessions/northwind/browser-approvals", None, True),
    ("approvals list", "GET", "/api/sessions/{sid}/browser-approvals", None, False),
    ("decide unknown", "POST", "/api/sessions/999999/browser-approvals",
     b'{"decision": "approve", "id": 1}', True),
    ("decide broken", "POST", "/api/sessions/{sid}/browser-approvals", b"{not json", True),
    ("decide bad decision", "POST", "/api/sessions/{sid}/browser-approvals",
     b'{"decision": "maybe", "id": 1}', True),
    ("decide bad id", "POST", "/api/sessions/{sid}/browser-approvals",
     b'{"decision": "approve", "id": "first"}', True),
    ("decide no approval", "POST", "/api/sessions/{sid}/browser-approvals",
     b'{"decision": "approve", "id": 1}', True),
    ("qa bad scheme", "POST", "/api/workflows/check-url",
     b'{"url": "javascript:alert(1)"}', True),
    ("qa bad url type", "POST", "/api/workflows/check-url", b'{"url": 5}', True),
)


def _new_session(base: str) -> int:
    """A browser session of the tests, to walk the routes that need one."""
    status, body, text = _post(base, "/api/sessions/browser", dict(provider="mock"))
    assert status == 201, text[:200]
    return int(body["session"]["id"])


@pytest.mark.parametrize("label,method,path,raw,refused", SWEEP,
                         ids=[s[0] for s in SWEEP])
def test_no_route_of_the_browser_answers_with_a_server_error(server, label, method,
                                                             path, raw, refused):
    """Every route of the browser answers with a status and never with the
    traceback of the server.

    A 500 in the browser is invisible: the window shows an empty page and
    the person has no way of knowing what went wrong.
    """
    if "{sid}" in path:
        path = path.replace("{sid}", str(_new_session(server)))
    status, headers, text = _request(server, method, path, raw=raw)
    assert status < 500, f"{method} {path} ({label}) answered {status}: {text[:300]}"
    assert not _looks_like_a_server_error(text), \
        f"{method} {path} ({label}) leaked a traceback"
    if not path.startswith("/api/"):
        return
    assert "json" in headers.get("Content-Type", "").lower(), \
        f"{method} {path} ({label}) answered {headers.get('Content-Type')}"
    payload = json.loads(text)
    assert payload is not None
    if refused:
        # A body nobody could send is a refusal with the reason, never a
        # success and never a crash.
        assert status in (400, 404, 409, 413, 422), \
            f"{method} {path} ({label}) answered {status}"
        assert payload.get("ok") is False, payload
        assert payload.get("error"), payload


def test_the_capture_of_the_brain_is_a_capture(server):
    """The page that is open goes into the inbox of the Brain: the kind
    is a url, the address is the one that is open and the text says what
    was seen."""
    status, body, text = _post(server, "/api/capture", dict(
        kind="url", url=PAGE_URL, text=PAGE_TITLE, source="browser"))
    assert status == 200, text[:200]
    assert body["ok"] is True
    assert body["id"] > 0

    from ops_dashboard import capture

    rows = capture.list_captures()
    assert rows, "the capture did not land in the inbox"
    assert rows[0]["kind"] == "url"
    assert rows[0]["url"] == PAGE_URL


def test_the_lead_of_the_mini_crm_is_a_lead(server):
    """The prospect of the browser reaches the pipeline with the four
    fields the Mini-CRM knows."""
    status, body, text = _post(server, "/api/leads", dict(
        name="Northwind", company="northwind.example", website=PAGE_URL,
        notes="the page of the release notes", source="browser"))
    assert status == 201, text[:200]
    assert body["ok"] is True
    lead = body["lead"]
    assert lead["name"] == "Northwind"
    assert lead["company"] == "northwind.example"
    assert lead["website"] == PAGE_URL
    assert lead["notes"] == "the page of the release notes"
    assert lead["source"] == "browser"


def test_a_failure_nobody_expected_is_not_a_500_of_the_session(server, monkeypatch):
    """The configuration of the machine is broken: the route of the
    browser says so with a clean 503 and not with the traceback of the
    server."""
    from ops_dashboard.sessions import providers

    def broken():
        raise RuntimeError("the configuration of the machine is broken")

    monkeypatch.setattr(providers, "session_defaults", broken)
    status, body, text = _post(server, "/api/sessions/browser", dict())
    assert status == 503, text[:200]
    assert body["ok"] is False
    assert body["error"] == "unavailable"
    assert not _looks_like_a_server_error(text)


def test_a_failure_nobody_expected_is_not_a_500_of_the_clip(server, monkeypatch):
    """The database of the app is broken: the clip of the page says so
    with a clean 503 and not with the traceback of the server."""
    from ops_dashboard import db

    def broken(*_a, **_k):
        raise RuntimeError("the database is broken")

    monkeypatch.setattr(db, "upsert_document", broken)
    status, body, text = _post(server, "/api/web/clip", dict(
        url=PAGE_URL, title=PAGE_TITLE, text="Northwind 4.2 is out."))
    assert status == 503, text[:200]
    assert body["ok"] is False
    assert body["error"] == "unavailable"
    assert not _looks_like_a_server_error(text)


def test_the_routes_of_the_browser_are_registered():
    """Every route of the module is on the shared registry."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = set(router.registered())
    for method, path in (
        ("GET", "/browser"),
        ("GET", "/browser.css"),
        ("POST", "/api/web/clip"),
        ("POST", "/api/brain/ask-page"),
        ("POST", "/api/sessions/browser"),
        ("POST", "/api/sessions/<sid>/browser-mode"),
        ("GET", "/api/sessions/<sid>/browser-approvals"),
        ("POST", "/api/sessions/<sid>/browser-approvals"),
        ("POST", "/api/capture"),
        ("POST", "/api/leads"),
    ):
        assert (method, path) in registered, (method, path)


# ── the two doors of the bar, run in node ─────────────────────────────────

TAB = {"id": 7, "url": PAGE_URL, "title": PAGE_TITLE}
BLANK = {"id": 8, "url": "about:blank", "title": ""}


def _posts(out, url):
    return [c for c in out["calls"] if c["method"] == "POST" and c["url"] == url]


def test_the_capture_sends_the_page_that_is_open_to_the_inbox_of_the_brain(page):
    """One click and the page that is open is in the inbox of the Brain:
    its address, its title and the place it came from."""
    out = page([["tick"], ["capture"]], tab=TAB)
    posts = _posts(out, CAPTURE_ENDPOINT)
    assert len(posts) == 1, out["calls"]
    body = json.loads(posts[0]["body"])
    assert body["kind"] == "url"
    assert body["url"] == PAGE_URL
    assert body["source"] == "browser"
    assert PAGE_TITLE in body["text"]
    assert PAGE_URL in body["text"]
    assert out["steps"][-1]["result"] is True
    assert out["toast"]["text"].startswith("browser.capture_done")
    assert "err" not in out["toast"]["className"].split()


def test_the_capture_says_what_happened_when_the_server_says_no(page):
    """The server refuses the capture: the person is told, and the door
    comes back (the click can be tried again)."""
    out = page([["tick"], ["capture"]], tab=TAB, mode="error")
    assert len(_posts(out, CAPTURE_ENDPOINT)) == 1
    assert out["steps"][-1]["result"] is False
    assert out["toast"]["text"].startswith("browser.capture_failed")
    assert "err" in out["toast"]["className"].split()


def test_the_capture_needs_a_page_of_the_web(page):
    """A blank tab is not a page: nothing is captured and the person is
    told why."""
    out = page([["tick"], ["capture"]], tab=BLANK)
    assert not _posts(out, CAPTURE_ENDPOINT)
    assert out["steps"][-1]["result"] is False
    assert out["toast"]["text"].startswith("browser.capture_no_page")
    assert "err" in out["toast"]["className"].split()


def test_the_lead_is_saved_with_one_click(page):
    """One click and the page that is open is a prospect: its title is the
    name, its domain is the company, its address is the website and the
    note says what was seen."""
    out = page([["tick"], ["lead"]], tab=TAB)
    posts = _posts(out, LEAD_ENDPOINT)
    assert len(posts) == 1, out["calls"]
    body = json.loads(posts[0]["body"])
    assert body["name"] == PAGE_TITLE
    assert body["company"] == "northwind.example"
    assert body["website"] == PAGE_URL
    assert body["notes"] == PAGE_TITLE + " (northwind.example)"
    assert body["source"] == "browser"
    assert out["steps"][-1]["result"] is True
    assert out["toast"]["text"].startswith("browser.lead_saved")


def test_the_lead_says_what_happened_when_the_server_says_no(page):
    out = page([["tick"], ["lead"]], tab=TAB, mode="error")
    assert len(_posts(out, LEAD_ENDPOINT)) == 1
    assert out["steps"][-1]["result"] is False
    assert out["toast"]["text"].startswith("browser.lead_failed")
    assert "err" in out["toast"]["className"].split()


def test_the_form_of_the_lead_opens_with_the_page_that_is_open(page):
    """The form is not empty: the name, the company, the address and the
    note of the page that is open are already written in it."""
    out = page([["tick"], ["openform"]], tab=TAB)
    form = out["form"]
    assert form["hidden"] is False
    assert form["name"] == PAGE_TITLE
    assert form["company"] == "northwind.example"
    assert form["website"] == PAGE_URL
    assert form["notes"] == PAGE_TITLE + " (northwind.example)"
    assert out["focused"] == "lp-name"
    assert out["steps"][-1]["result"] is True


def test_the_form_of_the_lead_refuses_a_lead_without_a_name(page):
    """A lead without a name is not a lead: nothing is sent and the form
    says why."""
    out = page([["tick"], ["openform"], ["set", "lp-name", "   "], ["saveform"]], tab=TAB)
    assert not _posts(out, LEAD_ENDPOINT)
    assert out["steps"][-1]["result"] is False
    assert out["form"]["errorShown"] is True
    assert out["form"]["error"].startswith("browser.lead_error_name")


def test_the_form_of_the_lead_refuses_an_address_that_is_not_a_page(page):
    """The address of a lead has to be an address of the web: a
    "javascript:" is not one."""
    out = page([["tick"], ["openform"], ["set", "lp-website", "javascript:alert(1)"],
                ["saveform"]], tab=TAB)
    assert not _posts(out, LEAD_ENDPOINT)
    assert out["steps"][-1]["result"] is False
    assert out["form"]["errorShown"] is True
    assert out["form"]["error"].startswith("browser.lead_error_url")


def test_the_form_of_the_lead_saves_what_the_person_wrote(page):
    """What the person wrote is what reaches the Mini-CRM, and the form
    closes when the lead is saved."""
    out = page([["tick"], ["openform"],
                ["set", "lp-name", "Northwind"],
                ["set", "lp-company", "Northwind Inc"],
                ["set", "lp-website", "https://northwind.example/case-studies"],
                ["set", "lp-notes", "the notes of the call"],
                ["saveform"]], tab=TAB)
    posts = _posts(out, LEAD_ENDPOINT)
    assert len(posts) == 1, out["calls"]
    body = json.loads(posts[0]["body"])
    assert body == {
        "name": "Northwind",
        "company": "Northwind Inc",
        "website": "https://northwind.example/case-studies",
        "notes": "the notes of the call",
        "source": "browser",
    }
    assert out["steps"][-1]["result"] is True
    assert out["form"]["hidden"] is True


def test_the_slash_takes_the_omnibox(page):
    """The slash of the browsers everybody knows: it takes the omnibox,
    so the address is written without taking the mouse."""
    out = page([["key", "/", None]])
    assert out["steps"][-1]["result"] == 1
    assert out["focused"] == "url"


def test_the_slash_does_not_steal_the_keyboard_of_a_field(page):
    """A "/" written in a field is a "/": the omnibox does not take it."""
    out = page([["key", "/", "input"]])
    assert out["steps"][-1]["result"] == 0
    assert out["focused"] != "url"


def test_the_quotes_of_a_paste_are_not_part_of_the_address(page):
    """A page that copies an address brings the quotes along: they are
    not part of it."""
    out = page([["call", "normalizeInputToUrl", ['"' + PAGE_URL + '"']]])
    assert out["steps"][-1]["result"] == PAGE_URL
    out = page([["call", "normalizeInputToUrl", ["“" + PAGE_URL + "”"]]])
    assert out["steps"][-1]["result"] == PAGE_URL


def test_a_page_that_is_not_a_page_of_the_web_is_not_a_page(page):
    """A "javascript:", a "file:" and an "ftp:" address are not pages of
    the web: the doors stay grey and nothing is captured."""
    for address in ("javascript:alert(1)", "file:///etc/hosts", "ftp://northwind.example"):
        out = page([["call", "pageTargetOf", [address, "x"]]])
        assert out["steps"][-1]["result"] is None, address


def test_the_doors_are_grey_without_a_page(page):
    """With no page of the web in front, the two doors of the bar do
    nothing: they are grey."""
    out = page([["tick"]], tab=BLANK)
    assert out["grey"]["capture"] is True
    assert out["grey"]["lead"] is True
    assert out["grey"]["leadform"] is True


def test_the_doors_light_up_with_a_page(page):
    out = page([["tick"]], tab=TAB)
    assert out["grey"]["capture"] is False
    assert out["grey"]["lead"] is False
    assert out["grey"]["leadform"] is False


# ── the page itself: no inline code, and the two languages ────────────────

def test_the_page_of_the_browser_carries_no_inline_code():
    """The page is served with the strict policy of the product
    (``script-src 'self'``): a script, a style or a handler written in the
    HTML would not run at all."""
    for tag in re.findall(r"<script\b[^>]*>", HTML, re.IGNORECASE):
        assert "src=" in tag, tag
    assert "<script" not in re.sub(r"<script\b[^>]*>", "", HTML, flags=re.IGNORECASE)
    assert not re.search(r"\sstyle\s*=", HTML, re.IGNORECASE)
    assert not re.search(r"\son[a-z]+\s*=", HTML, re.IGNORECASE)
    assert "browser.js" in HTML
    assert "browser.css" in HTML


def test_the_two_languages_say_the_same_thing():
    """Every word of the two new doors is in both languages, and both
    languages fill the same placeholders."""
    en = _words("en")
    es = _words("es")
    assert set(en) == set(es)
    for key in CAPTURE_WORDS + LEAD_FORM_WORDS:
        assert key in en, key
        assert key in es, key
        assert en[key].strip(), key
        assert es[key].strip(), key
        assert set(re.findall(r"\{(\w+)\}", en[key])) == set(re.findall(r"\{(\w+)\}", es[key])), key


def test_every_word_the_page_asks_for_is_in_the_dictionary():
    """A word the page asks for and the dictionary does not have is a key
    on the screen: the person reads "browser.capture_done"."""
    en = _words("en")
    es = _words("es")
    keys = set()
    for attr in ("data-i18n", "data-i18n-title", "data-i18n-ph", "data-i18n-label"):
        for match in re.finditer(attr + r'="([^"]+)"', HTML):
            keys.add(match.group(1))
    assert keys, "the page asks for no word at all"
    for key in keys:
        assert key.startswith("browser."), key
        name = key.split(".", 1)[1]
        assert name in en, key
        assert name in es, key


def test_the_two_new_doors_are_in_the_bar_of_the_page():
    """The buttons of the two doors are in the bar of the page, with the
    words of the language of the person."""
    assert 'id="capturebrain"' in HTML
    assert 'id="savelead"' in HTML
    assert 'id="leadedit"' in HTML
    assert 'id="leadpanel"' in HTML
    assert 'id="leadform"' in HTML
    assert 'id="lp-name"' in HTML
    assert 'id="lp-company"' in HTML
    assert 'id="lp-website"' in HTML
    assert 'id="lp-notes"' in HTML
    assert 'id="lp-error"' in HTML
    assert 'id="toast"' in HTML


def test_the_styles_of_the_two_new_doors_are_in_the_stylesheet():
    """The page ships no inline style: the toast and the form of the lead
    are in the stylesheet of the page."""
    assert "#toast" in STYLE
    assert "#toast.show" in STYLE
    assert "#leadpanel" in STYLE
    assert "#leadform" in STYLE
    assert ".lp-input" in STYLE
    assert ".lp-error" in STYLE


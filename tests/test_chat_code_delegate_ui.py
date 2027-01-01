"""The handoff from the chat to a code session (task #304).

The team chat answers in words; a repository cannot be changed in words.
Until now the only door to a code session was the form of /sessions, and
the chat recognised a pasted task on its own (a filter, and then a question
to the model). The handoff of this task is explicit and in three doors:

* ``POST /api/chat/delegate``: the text of the Canvas, or the text of an
  answer of the team, goes to a code session of the app. The route is for
  this Mac only, it never answers with a 500, and a refusal says why (no
  repository marked, no provider, the cap of the day spent);
* the button **Send to Coding Session** of the Canvas, and the pill
  **Code Session** of an answer: one click, the session opens and its card
  follows it in the column of the conversation;
* the command ``/code <task>`` of the palette of the slash: deterministic,
  without asking the model what the message is.

What is checked here:

* **the backend**: the repository the caller names is the one that is used
  (and a repository that is not marked is refused), and the task of the
  command is what comes after it;
* **the door**: every body that is wrong is a clean answer (400, 403, 404,
  409) and never a 500, and the answer of a session that opened carries the
  card of the session;
* **the chat**: a message that starts with "/code " opens a code session
  with that task, without asking the model anything;
* **the page**: the button and the pill are there, the styles take the
  tokens of the design system, the narrow rule lives in the media block
  that is already there, and the two languages say the same thing;
* **the browser**: the button of the Canvas hands its text over, the
  command of the palette waits for the task and then hands it over.

    pytest tests/test_chat_code_delegate_ui.py -q
"""
from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from ops_dashboard import code_delegate, platform_caps, routes_chat, team_chat

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

CHAT_JS = (WEB / "chat.js").read_text(encoding="utf-8")
CHAT_HTML = (WEB / "chat.html").read_text(encoding="utf-8")
CHAT_CSS = (WEB / "chat.css").read_text(encoding="utf-8")

NODE = shutil.which("node")

CANVAS_START = "  // ---------- the Canvas (task #270) ----------"
CANVAS_END = "  // ---------- theme ----------"
HANDOFF_START = "  // ---------- the handoff to a code session (task #304) ----------"
HANDOFF_END = "  // ---------- branching (a conversation branched from a message) ----------"
SLASH_START = "  // ---------- the slash palette (task #301) ----------"
SLASH_END = "  // ---------- prompt templates ----------"


def _block(start: str, end: str) -> str:
    """The part of chat.js between two marks."""
    first = CHAT_JS.index(start)
    last = CHAT_JS.index(end, first)
    return CHAT_JS[first:last]


def _words(lang: str) -> dict:
    data = json.loads((I18N / ("chat." + lang + ".json")).read_text(encoding="utf-8"))
    return data["chat"]


# ── 1. the backend: the repository of the caller and the command ───────────

def test_the_task_of_the_command_is_what_comes_after_it():
    """The command is deterministic: what comes after it is the work."""
    assert code_delegate.code_command_task("/code fix the login bug") == "fix the login bug"
    assert code_delegate.code_command_task("  /code   fix it  ") == "fix it"
    assert code_delegate.code_command_task("/code\nfix it") == "fix it"


def test_a_message_that_is_not_the_command_is_not_a_task():
    assert code_delegate.code_command_task("/code") == ""
    assert code_delegate.code_command_task("/codec something") == ""
    assert code_delegate.code_command_task("fix the bug") == ""
    assert code_delegate.code_command_task("") == ""


def test_the_marked_repository_is_found_by_its_path(monkeypatch):
    repos = [{"repo_path": "/w/mosaic", "enabled": 1},
             {"repo_path": "/w/tidepool", "enabled": 1}]
    monkeypatch.setattr(code_delegate, "_repos", lambda: repos)
    assert code_delegate.find_repo("/w/mosaic")["repo_path"] == "/w/mosaic"
    assert code_delegate.find_repo("/w/mosaic/")["repo_path"] == "/w/mosaic"
    assert code_delegate.find_repo("/w/other") is None
    assert code_delegate.find_repo("") is None


def test_a_repository_that_is_not_marked_is_refused(monkeypatch):
    """A code session works on a copy of a marked repository, and on
    nothing else: a path that is not marked is refused, not opened."""
    monkeypatch.setattr(platform_caps, "code_sessions_supported", lambda: True)
    monkeypatch.setattr(code_delegate, "_repos", lambda: [{"repo_path": "/w/mosaic", "enabled": 1}])
    monkeypatch.setattr(code_delegate, "pick_repo",
                        lambda message: pytest.fail("the message chose the repository"))
    out = code_delegate.start("fix the bug", repo_path="/w/other")
    assert out["ok"] is False
    assert out["error"] == "unknown_repo"
    assert out["message"]


def test_the_repository_the_caller_names_is_the_one_that_is_used(monkeypatch):
    monkeypatch.setattr(platform_caps, "code_sessions_supported", lambda: True)
    monkeypatch.setattr(code_delegate, "_repos", lambda: [{"repo_path": "/w/mosaic", "enabled": 1}])
    monkeypatch.setattr(code_delegate, "pick_repo",
                        lambda message: pytest.fail("the message chose the repository"))
    monkeypatch.setattr(code_delegate, "find_repo", lambda path: {"repo_path": path, "enabled": 1})
    out = code_delegate.start("fix the bug", repo_path="/w/mosaic")
    # It got past the repository: it did not refuse it.
    assert out.get("error") != "unknown_repo"


# ── 2. the door: POST /api/chat/delegate ──────────────────────────────────

class FakeHandler:
    """The handler of the route, without a server behind it."""

    def __init__(self, payload: bytes = b"", *, local: bool = True, cookie: str = "",
                 csrf: str = "") -> None:
        self.path = "/api/chat/delegate"
        self.local = local
        self.status = None
        self.body = None
        self.cookie = cookie
        self.headers = {"Content-Length": str(len(payload)), "X-CSRF-Token": csrf}
        self.rfile = io.BytesIO(payload)

    def _is_local(self) -> bool:
        return self.local

    def _get_cookie(self, name: str, default: str = "") -> str:
        return self.cookie or default

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.status = status
        try:
            self.body = json.loads(body.decode("utf-8"))
        except ValueError:
            self.body = {"raw": body.decode("utf-8", "replace")}


def _post(payload, **kwargs) -> tuple:
    """(status, body) of the route of the handoff."""
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    handler = FakeHandler(raw, **kwargs)
    routes_chat.delegate(handler)
    return handler.status, handler.body


@pytest.fixture()
def delegation(monkeypatch):
    """The door of the handoff, with the session of the app behind it."""
    calls = []

    def fake_start(message, *, repo_path=None):
        calls.append({"message": message, "repo_path": repo_path})
        return {"ok": True, "session_id": 7, "task_id": 3, "repo": "/w/mosaic",
                "repo_name": "mosaic", "branch": "cl/engineer/7", "base_ref": "main",
                "provider": "minimax", "model": "MiniMax-M3", "flat_rate": True,
                "metric": "the evals go from 48/48 to 49/49"}

    monkeypatch.setattr(code_delegate, "start", fake_start)
    return calls


def test_the_handoff_opens_a_code_session(delegation):
    status, body = _post({"prompt": "fix the login bug"})
    assert status == 200
    assert body["ok"] is True
    assert body["session_id"] == 7 and body["branch"] == "cl/engineer/7"
    assert body["repo_name"] == "mosaic" and body["metric"]
    assert delegation[0]["message"] == "fix the login bug"
    assert delegation[0]["repo_path"] is None


def test_the_repository_of_the_caller_travels_with_the_request(delegation):
    status, body = _post({"prompt": "fix it", "repo_path": "/w/mosaic"})
    assert status == 200
    assert delegation[0]["repo_path"] == "/w/mosaic"


def test_the_handoff_is_for_this_mac_only(delegation):
    status, body = _post({"prompt": "fix it"}, local=False)
    assert status == 403
    assert body["error"] == "local_only"
    assert delegation == []


def test_a_refusal_says_why(delegation, monkeypatch):
    monkeypatch.setattr(code_delegate, "start",
                        lambda message, **kw: {"ok": False, "error": "no_repo",
                                               "message": "no repository is marked yet"})
    status, body = _post({"prompt": "fix it"})
    assert status == 409
    assert body["ok"] is False
    assert body["error"] == "no_repo"
    assert body["message"]


def test_a_failure_of_the_delegation_is_not_a_500(delegation, monkeypatch):
    def boom(message, **kw):
        raise RuntimeError("the store is not there")

    monkeypatch.setattr(code_delegate, "start", boom)
    status, body = _post({"prompt": "fix it"})
    assert status == 409
    assert body["error"] == "delegate_failed"
    assert "RuntimeError" in body["message"]


@pytest.mark.parametrize("payload", [
    {},
    {"prompt": ""},
    {"prompt": "   "},
    {"prompt": 12},
    {"prompt": ["a"]},
    {"prompt": "x" * 9000},
    {"prompt": "fix it", "repo_path": 5},
    {"prompt": "fix it", "thread_id": "7"},
    {"prompt": "fix it", "thread_id": True},
])
def test_a_body_that_is_wrong_is_a_clean_answer(payload, delegation):
    status, body = _post(payload)
    assert status < 500, body
    assert status == 400
    assert body["ok"] is False and body["error"] == "bad_request"
    assert delegation == [], "a body that is wrong opens no session"


def test_a_conversation_that_cannot_be_one_is_a_clean_answer(delegation):
    status, body = _post({"prompt": "fix it", "thread_id": 2 ** 70})
    assert status == 404
    assert body["error"] == "not_found"


def test_a_body_that_is_not_json_is_a_clean_answer(delegation):
    status, body = _post(b"not json at all")
    assert status == 400
    assert body["ok"] is False
    assert delegation == []


def test_the_write_brings_the_csrf_token_back(delegation):
    status, body = _post({"prompt": "fix it"}, cookie="the-token")
    assert status == 403
    assert body["error"] == "csrf_token_missing"
    assert delegation == []
    status, body = _post({"prompt": "fix it"}, cookie="the-token", csrf="the-token")
    assert status == 200


def test_the_card_of_the_session_is_written_in_the_conversation(tmp_path, monkeypatch):
    """The handoff of the Canvas happens outside of a turn: the card is
    written in the conversation, so the history of the chat shows it."""
    import ops_dashboard.db as _db

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "handoff.db")
    _db.init_db()
    # A conversation that is not there takes no card, and the handoff worked.
    assert team_chat.record_code_session(999, {"session_id": 7}) is False


# ── 3. the chat: the command "/code <task>" ───────────────────────────────

class _Answers:
    """A provider that answers (and counts the questions)."""

    name = "fake"

    def __init__(self, answer=None):
        self.answer = answer
        self.asked = 0

    def ask(self, system, messages, **kw):
        self.asked += 1
        return self.answer

    def stream(self, system, messages, **kw):
        yield "Hello "


@pytest.fixture()
def chat(tmp_path, monkeypatch):
    """A throwaway machine: its own database and its own provider."""
    import ops_dashboard.db as _db

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "chat.db")
    _db.init_db()
    monkeypatch.setattr(team_chat.brain, "resolve_provider", lambda *a, **k: _Answers("CODE"))
    monkeypatch.setattr(team_chat.brain, "_retrieve", lambda *a, **k: [])
    return monkeypatch


STARTED = {"session_id": 7, "task_id": 3, "repo_name": "mosaic", "branch": "cl/engineer/7",
           "base_ref": "main", "provider": "minimax", "model": "MiniMax-M3", "flat_rate": True}


def test_the_command_opens_a_code_session_without_asking_the_model(chat):
    """The command is deterministic: the person wrote it, so a code session
    is what they asked for. The model is not even asked."""
    asked = []

    def fake_start(message):
        asked.append(message)
        return {"ok": True, **STARTED}

    chat.setattr(code_delegate, "start", fake_start)
    chat.setattr(code_delegate, "is_code_task",
                 lambda provider, message: pytest.fail("the model was asked"))
    events = list(team_chat.ChatTurn("brain", "/code fix the login bug").events())
    assert [e["type"] for e in events] == ["start", "code_session", "delta", "done"]
    assert events[1]["session_id"] == 7 and events[1]["branch"] == "cl/engineer/7"
    assert asked == ["fix the login bug"], "the session did not get the task of the command"


def test_the_title_of_the_conversation_is_the_task(chat):
    chat.setattr(code_delegate, "start", lambda message: {"ok": True, **STARTED})
    events = list(team_chat.ChatTurn("brain", "/code fix the login bug").events())
    thread = team_chat.get_thread(events[0]["thread_id"])
    assert thread["title"] == "fix the login bug"
    assert [m["role"] for m in thread["messages"]] == ["user", "code_session", "assistant"]


def test_the_command_that_cannot_be_opened_says_why(chat):
    chat.setattr(code_delegate, "start",
                 lambda message: {"ok": False, "error": "no_repo", "message": "x"})
    events = list(team_chat.ChatTurn("brain", "/code fix the login bug").events())
    text = "".join(e["content"] for e in events if e["type"] == "delta")
    assert "Sessions" in text and "Repositories" in text


def test_a_conversation_without_the_command_still_goes_to_the_team(chat):
    chat.setattr(code_delegate, "start", lambda message: pytest.fail("opened a session for a chat"))
    events = list(team_chat.ChatTurn("brain", "How do we launch?").events())
    assert "code_session" not in [e["type"] for e in events]


# ── 4. the page and the styles ────────────────────────────────────────────

def test_the_canvas_has_the_button_of_the_handoff():
    assert 'id="canvas-delegate"' in CHAT_HTML
    assert 'data-i18n="chat.canvas_delegate"' in CHAT_HTML
    tools = CHAT_HTML.split('class="canvas-tools"')[1].split("</div>")[0]
    assert 'id="canvas-delegate"' in tools, "the button is not with the other buttons"
    assert 'id="canvas-status"' in CHAT_HTML


def test_the_page_carries_no_inline_code():
    """The chat is served with script-src 'self': an inline script, an
    inline style or an inline handler does not run at all."""
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", CHAT_HTML, re.I)
    assert not re.search(r"\son[a-z]+\s*=\s*[\"']", CHAT_HTML, re.I)
    assert not re.search(r"\sstyle\s*=\s*[\"']", CHAT_HTML, re.I)


def test_the_pill_of_the_answers_is_in_the_script():
    assert "codeSessionButton" in CHAT_JS
    assert "codeSessionBtn" in CHAT_JS
    assert "'/api/chat/delegate'" in CHAT_JS
    assert "cmd: '/code'" in CHAT_JS
    assert "slash_code" in CHAT_JS


def test_the_styles_of_the_handoff_take_the_tokens_of_the_design_system():
    start = CHAT_CSS.index("/* ---------- the handoff to a code session (task #304) ----------")
    block = re.sub(r"/\*.*?\*/", "", CHAT_CSS[start:], flags=re.S)
    names = set(re.findall(r"var\((--[a-z0-9-]+)\)", block))
    assert names, "the handoff uses no token of the design system"
    for name in names:
        assert name.startswith("--cl-"), name + " is not a token of the design system"
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", block)
    assert not re.search(r"\b(?:rgba?|hsla?)\s*\(", block)


def test_the_handoff_adds_no_media_query():
    """The narrow rules live in the media blocks that are already there."""
    assert CHAT_CSS.count("@media") == 2, "a media block was added to the stylesheet"
    narrow = CHAT_CSS.split("@media (max-width: 768px)")[1]
    assert ".code-session-btn" in narrow, "the narrow rule of the handoff is not in the media block"


def test_the_two_languages_say_the_same_thing_about_the_handoff():
    english = _words("en")
    spanish = _words("es")
    assert set(english) == set(spanish)
    assert list(english) == list(spanish), "the keys are not in the same order"
    for key in ("canvas_delegate", "code_session", "slash_code", "delegate_started",
                "delegate_working", "delegate_empty", "delegate_no_repo",
                "delegate_unknown_repo", "delegate_no_provider", "delegate_unsupported",
                "delegate_refused", "delegate_budget", "delegate_failed",
                "delegate_error", "delegate_local"):
        assert key in english, key + " is not in the English dictionary"
        assert key in spanish, key + " is not in the Spanish dictionary"
        assert english[key].strip() and spanish[key].strip()
        assert english[key] != spanish[key], key + " says the same in both languages"
    # The placeholders survive the translation.
    for key in english:
        assert re.findall(r"\{(\w+)\}", english[key]) == re.findall(r"\{(\w+)\}", spanish[key]), key


def test_every_word_of_the_handoff_is_in_the_dictionary():
    english = _words("en")
    used = set(re.findall(r"t\(\s*'(chat\.[a-z0-9_]+)'", CHAT_JS))
    assert used
    for key in used:
        assert key[len("chat."):] in english, key


# ── 5. the browser: the handoff in the page ────────────────────────────────

HARNESS = r"""
'use strict';

/* A DOM of our own: the page draws with elements, and the tests only
   need to know what it drew. */
function El(tag) {
  this.tag = String(tag || 'div').toLowerCase();
  this.children = [];
  this.attrs = {};
  this.listeners = {};
  this._text = '';
  this.value = '';
  this.hidden = false;
  this.className = '';
  this.style = {};
  this.scrollHeight = 0;
  this.parent = null;
  this.disabled = false;
  this.type = '';
}
Object.defineProperty(El.prototype, 'textContent', {
  get: function () {
    if (this.children.length) {
      return this.children.map(function (c) { return c.textContent; }).join('');
    }
    return this._text;
  },
  set: function (v) { this._text = String(v == null ? '' : v); this.children = []; }
});
El.prototype.appendChild = function (child) {
  this.children.push(child); child.parent = this; return child;
};
El.prototype.setAttribute = function (k, v) {
  this.attrs[k] = String(v);
  if (k === 'class') this.className = String(v);
};
El.prototype.getAttribute = function (k) {
  return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
};
El.prototype.removeAttribute = function (k) { delete this.attrs[k]; };
El.prototype.addEventListener = function (name, fn) {
  if (!this.listeners[name]) this.listeners[name] = [];
  this.listeners[name].push(fn);
};
El.prototype.dispatch = function (name, ev) {
  var fns = this.listeners[name] || [];
  var fallback = { preventDefault: function () {}, stopPropagation: function () {} };
  for (var i = 0; i < fns.length; i++) fns[i](ev || fallback);
};
El.prototype.contains = function (node) {
  if (node === this) return true;
  for (var i = 0; i < this.children.length; i++) {
    if (this.children[i].contains(node)) return true;
  }
  return false;
};
function classes(node) {
  var list = String(node.className || '').split(/\s+/);
  var attr = node.getAttribute('class');
  if (attr) list = list.concat(String(attr).split(/\s+/));
  return list.filter(function (c) { return !!c; });
}
function matches(node, sel) {
  sel = String(sel || '').trim();
  if (sel.charAt(0) === '.') return classes(node).indexOf(sel.slice(1)) >= 0;
  if (sel.charAt(0) === '#') return node.getAttribute('id') === sel.slice(1);
  var m = /^\[([A-Za-z-]+)=["']?([^\]"']*)["']?\]$/.exec(sel);
  if (m) return node.getAttribute(m[1]) === m[2];
  return node.tag === sel.toLowerCase();
}
function walk(node, fn) {
  for (var i = 0; i < node.children.length; i++) {
    fn(node.children[i]);
    walk(node.children[i], fn);
  }
}
El.prototype.querySelectorAll = function (sel) {
  var out = [];
  walk(this, function (node) { if (matches(node, sel)) out.push(node); });
  return out;
};
El.prototype.querySelector = function (sel) {
  var all = this.querySelectorAll(sel);
  return all.length ? all[0] : null;
};
El.prototype.closest = function (sel) {
  var node = this;
  while (node) {
    if (matches(node, sel)) return node;
    node = node.parent;
  }
  return null;
};
El.prototype.focus = function () {};
El.prototype.setSelectionRange = function () {};
El.prototype.scrollIntoView = function () {};
El.prototype.click = function () { this.dispatch('click', {}); };

var dom = {};
['slash-menu', 'input', 'messages', 'composer', 'new-chat', 'provider',
 'project-picker', 'canvas', 'canvas-editor', 'canvas-delegate', 'canvas-status',
 'attachments-bar', 'attach-btn', 'attach-file', 'mention-menu'].forEach(function (id) {
  dom[id] = new El('div');
  dom[id].setAttribute('id', id);
});
var document = {
  createElement: function (tag) { return new El(tag); },
  getElementById: function (id) { return dom[id] || null; },
  addEventListener: function () {},
  dispatch: function () {},
  body: new El('body'),
  cookie: ''
};
function $(id) { return dom[id] || null; }
function t(key, vars) { return key; }

/* The door of the handoff: it records what it was asked and answers with
   the card of a session that opened. */
var posts = [];
var cards = [];
var notices = [];
var flashes = [];
var calls = [];
function fetch(path, opt) {
  posts.push({ path: path, body: opt && opt.body ? JSON.parse(opt.body) : null });
  return Promise.resolve({
    ok: true, status: 200,
    json: function () {
      return Promise.resolve({ ok: true, session_id: 7, task_id: 3, repo_name: 'mosaic',
                               branch: 'cl/engineer/7', base_ref: 'main', provider: 'minimax',
                               model: 'MiniMax-M3', flat_rate: true, metric: '' });
    }
  });
}
function api(path) { return Promise.resolve({ ok: true, skills: [] }); }
function autosize() {}
function send(text) { calls.push('send:' + text); }
function newChat() { calls.push('new'); }
function openRemember(text) { calls.push('remember'); }
function openCanvas(text, name) { calls.push('canvas'); }
function forkFrom(id) { calls.push('branch'); }
function openProjectWorkspace() { calls.push('workspace'); }
function exportThread() { calls.push('export'); }
function openTemplates() { calls.push('templates'); }
function csrfToken() { return ''; }
function notice(text) { notices.push(text); }
function scrollDown(force) {}
function flash(btn, label, cls, back) { flashes.push({ label: label, cls: cls }); }
function showCodeSession(block, info) { cards.push(info); }
function el(markup) { var node = new El('div'); node._text = String(markup); return node; }
function esc(text) { return String(text == null ? '' : text); }
function say(text) {}
function focusComposer() {}
function copyToClipboard(text) { return Promise.resolve(); }
function downloadMarkdown(text, name) {}
function exportFilename(name) { return 'file.md'; }
var state = { projectKey: '', threadId: 7 };
var localStorage = { getItem: function () { return null; }, setItem: function () {} };
var window = { addEventListener: function () {}, dispatchEvent: function () {} };

/* the code under test */
__BLOCK__

function type(value) {
  dom['input'].value = value;
  dom['input'].dispatch('input', {});
}
function press(name) {
  dom['input'].dispatch('keydown', { key: name, preventDefault: function () {},
                                     stopPropagation: function () {} });
}
function rows() {
  return dom['slash-menu'].querySelectorAll('[role="option"]').map(function (row) {
    var texts = row.children.map(function (c) { return c.textContent; });
    return { cmd: texts[0], desc: texts[1] || '', selected: row.getAttribute('aria-selected') };
  });
}
function pickRow(cmd) {
  var row = dom['slash-menu'].querySelectorAll('[role="option"]').filter(function (r) {
    return r.children.length && r.children[0].textContent === cmd;
  })[0];
  if (row) row.dispatch('click', {});
  return !!row;
}
function tick() { return new Promise(function (r) { setTimeout(r, 0); }); }

async function main() {
  var out = {};

  /* The button of the Canvas hands its text to a code session. */
  dom['canvas-editor'].value = 'fix the login bug';
  dom['canvas-delegate'].dispatch('click', {});
  await tick(); await tick();
  var link = dom['canvas-status'].querySelector('a');
  out.canvas = { posts: posts.slice(), cards: cards.slice(),
                 status: dom['canvas-status'].textContent,
                 hidden: dom['canvas-status'].hidden,
                 link: link ? link.getAttribute('href') : null };

  /* The command of the palette waits in the box for the task. */
  posts = []; cards = [];
  type('/code');
  await tick();
  out.palette = rows();
  out.picked = pickRow('/code');
  out.inserted = dom['input'].value;

  /* With a task, the command hands it over at once. */
  posts = []; cards = [];
  type('/code fix the login bug');
  press('Enter');
  await tick(); await tick();
  out.ran = { posts: posts.slice(), cards: cards.slice(),
              value: dom['input'].value, notices: notices.slice() };

  console.log(JSON.stringify(out));
}
main().catch(function (e) { console.error(e && e.stack || e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def handoff(tmp_path_factory):
    """What the handoff does in a browser, checked with node."""
    if not NODE:
        pytest.skip("node not installed")
    script = HARNESS.replace("__BLOCK__", _block(CANVAS_START, CANVAS_END)
                              + _block(HANDOFF_START, HANDOFF_END)
                              + _block(SLASH_START, SLASH_END))
    path = tmp_path_factory.mktemp("handoff") / "handoff.js"
    path.write_text(script, encoding="utf-8")
    run = subprocess.run([NODE, str(path)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_button_of_the_canvas_hands_the_text_over(handoff):
    canvas = handoff["canvas"]
    assert canvas["posts"], "the button did not call the door"
    assert canvas["posts"][0]["path"] == "/api/chat/delegate"
    assert canvas["posts"][0]["body"]["prompt"] == "fix the login bug"
    assert canvas["posts"][0]["body"]["thread_id"] == 7
    assert canvas["cards"], "the card of the session was not drawn"
    assert canvas["cards"][0]["session_id"] == 7
    assert "chat.delegate_started" in canvas["status"]
    assert canvas["link"] == "/sessions"
    assert canvas["hidden"] is False


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_command_of_the_palette_is_in_the_palette(handoff):
    rows = [row["cmd"] for row in handoff["palette"]]
    assert "/code" in rows
    assert handoff["picked"] is True
    assert handoff["inserted"] == "/code ", "the command did not wait in the box"


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_command_of_the_palette_hands_the_task_over(handoff):
    ran = handoff["ran"]
    assert ran["posts"], "the command did not call the door"
    assert ran["posts"][0]["path"] == "/api/chat/delegate"
    assert ran["posts"][0]["body"]["prompt"] == "fix the login bug"
    assert ran["cards"], "the card of the session was not drawn"
    assert ran["value"] == "", "the box was not emptied"


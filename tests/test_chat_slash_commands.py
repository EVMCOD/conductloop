"""The slash palette of the composer of /chat (task #301).

A person who types a slash in the message box wants a command, not a
sentence: the palette of the slash opens with the commands of the chat
(/new, /remember, /canvas, /branch, /workspace, /export) and with the
skills of the workshop (``GET /api/skills``), it filters as the person
types, the arrow keys walk through it, Enter runs what is highlighted and
Escape closes it. It is the palette of Claude Code, of Cursor and of
Hermes, in the box of the chat.

What is checked here:

* **the page**: the palette is a listbox inside the composer, it starts
  closed, and it carries no inline script, no inline style and no inline
  handler (the page is served with a strict CSP);
* **the styles**: the palette is drawn with the tokens of the design
  system, and the narrow rule lives in the media block that is already
  there (the file does not grow a second one);
* **the words**: the two languages say the same things, with the same keys
  in the same order;
* **the palette in the browser**: the word that is typed decides what is
  shown, the arrow keys move the highlight, Enter runs the command (and
  never sends "/new" as a message), Escape and the click outside close it,
  and a skill of the workshop lands in the box as ``/skill:<slug>``;
* **the skill on the server**: ``/skill:<slug>`` is expanded with the
  instructions of that skill of the workshop (when it is switched on), so
  the prompt of the turn carries them and the box of the person does not.

    pytest tests/test_chat_slash_commands.py -q
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from ops_dashboard import brain, db, team_chat

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

CHAT_JS = (WEB / "chat.js").read_text(encoding="utf-8")
CHAT_HTML = (WEB / "chat.html").read_text(encoding="utf-8")
CHAT_CSS = (WEB / "chat.css").read_text(encoding="utf-8")

NODE = shutil.which("node")

# The block of the script that is the palette, and the block of the
# composer that drives it: they are the code under test.
SLASH_START = "  // ---------- the slash palette (task #301) ----------"
SLASH_END = "  // ---------- prompt templates ----------"


def _slash_block() -> str:
    start = CHAT_JS.index(SLASH_START)
    end = CHAT_JS.index(SLASH_END, start)
    return CHAT_JS[start:end]


def _words(lang: str) -> dict:
    data = json.loads((I18N / ("chat." + lang + ".json")).read_text(encoding="utf-8"))
    return data["chat"]


# The words of the palette.
SLASH_KEYS = (
    "slash_menu_label", "slash_commands", "slash_skills", "slash_empty",
    "slash_new", "slash_remember", "slash_canvas", "slash_branch",
    "slash_workspace", "slash_export", "slash_templates",
)

# The commands of the chat that the palette carries.
COMMANDS = ("/new", "/remember", "/canvas", "/branch", "/workspace", "/export")


# ── the machine of the tests ────────────────────────────────────────────────

@pytest.fixture()
def env(tmp_path, monkeypatch):
    """A throwaway machine: its own database."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "slash.db")
    db.init_db()
    return tmp_path


class FakeProvider(brain.Provider):
    """A provider that remembers what it was asked."""

    name = "fake"
    seen: list = []

    def ask(self, system, messages, **kwargs):
        FakeProvider.seen.append(("ask", system, messages))
        return "plain answer"

    def stream(self, system, messages, **kwargs):
        FakeProvider.seen.append(("stream", system, messages))
        yield "Hello "


@pytest.fixture()
def chat_db(env, monkeypatch):
    monkeypatch.setattr(team_chat.brain, "resolve_provider", lambda *a, **k: FakeProvider())
    monkeypatch.setattr(team_chat.brain, "_retrieve", lambda *a, **k: [])
    FakeProvider.seen = []
    return env


# ── 1. the page ────────────────────────────────────────────────────────────

def test_the_palette_is_in_the_composer():
    assert 'id="slash-menu"' in CHAT_HTML
    assert 'class="slash-menu"' in CHAT_HTML
    assert 'role="listbox"' in CHAT_HTML
    assert re.search(r'id="slash-menu"[^>]*\bhidden\b', CHAT_HTML, re.S)
    # It is inside the composer, next to the library of prompts.
    box = CHAT_HTML.split('class="composer-box"')[1].split("</footer>")[0]
    assert 'id="slash-menu"' in box


def test_the_palette_says_what_it_is_in_the_language_of_the_person():
    assert 'data-i18n-label="chat.slash_menu_label"' in CHAT_HTML
    assert "slash_menu_label" in _words("en")
    assert "slash_menu_label" in _words("es")


def test_the_page_carries_no_inline_code():
    """The chat is served with script-src 'self': an inline script, an
    inline style or an inline handler does not run at all."""
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", CHAT_HTML, re.I)
    assert not re.search(r"\son[a-z]+\s*=\s*[\"']", CHAT_HTML, re.I)
    assert not re.search(r"\sstyle\s*=\s*[\"']", CHAT_HTML, re.I)
    assert "@media" not in CHAT_HTML


def test_the_script_of_the_palette_carries_no_inline_code():
    block = _slash_block()
    assert not re.search(r"\son[a-z]+\s*=\s*[\"']", block, re.I)
    assert not re.search(r"setAttribute\(\s*['\"](?:style|on[a-z]+)['\"]", block, re.I)
    assert not re.search(r"\beval\s*\(|\bnew\s+Function\b|document\.write", block)


def test_the_palette_is_built_with_elements_and_never_with_markup():
    """The names and the descriptions of the skills come from the server:
    they are text, never markup."""
    block = _slash_block()
    assert "document.createElement" in block
    assert ".textContent =" in block
    assert "innerHTML" not in block
    assert "insertAdjacentHTML" not in block


# ── 2. the styles ──────────────────────────────────────────────────────────

def test_the_styles_of_the_palette_are_in_the_stylesheet():
    for cls in (".slash-menu", ".slash-group", ".slash-group-label", ".slash-item",
                ".slash-cmd", ".slash-name", ".slash-desc", ".slash-empty"):
        assert cls in CHAT_CSS, "there is no " + cls + " in the stylesheet"


def test_the_styles_of_the_palette_use_the_tokens_of_the_design_system():
    start = CHAT_CSS.index("/* ---------- the slash palette (task #301) ----------")
    block = CHAT_CSS[start:]
    block = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
    names = set(re.findall(r"var\((--[a-z0-9-]+)\)", block))
    assert names, "the palette uses no token of the design system"
    for name in names:
        assert name.startswith("--cl-"), name + " is not a token of the design system"
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", block)
    assert not re.search(r"\b(?:rgba?|hsla?)\s*\(", block)


def test_the_palette_adds_no_media_query():
    """The narrow rules live in the media blocks that are already there."""
    assert CHAT_CSS.count("@media") == 2, "a media block was added to the stylesheet"
    assert "@media (max-width: 768px)" in CHAT_CSS
    narrow = CHAT_CSS.split("@media (max-width: 768px)")[1]
    assert ".slash-menu" in narrow, "the narrow rule of the palette is not in the media block"


# ── 3. the words ───────────────────────────────────────────────────────────

def test_the_two_languages_say_the_same_thing_about_the_palette():
    english = _words("en")
    spanish = _words("es")
    assert set(english) == set(spanish)
    assert list(english) == list(spanish), "the keys are not in the same order"
    for key in SLASH_KEYS:
        assert key in english, key + " is not in the English dictionary"
        assert key in spanish, key + " is not in the Spanish dictionary"
        assert english[key].strip(), key + " is empty in English"
        assert spanish[key].strip(), key + " is empty in Spanish"


def test_every_word_of_the_palette_is_asked_for_by_the_page():
    for key in SLASH_KEYS:
        word = "chat." + key
        assert word in CHAT_HTML or word in CHAT_JS, (
            key + " is never asked for: the palette would show the key")


def test_the_commands_of_the_chat_have_their_own_words():
    english = _words("en")
    spanish = _words("es")
    for key in ("slash_new", "slash_remember", "slash_canvas", "slash_branch",
                "slash_workspace", "slash_export"):
        assert english[key] != spanish[key], key + " says the same in both languages"


# ── 4. the palette in the browser ──────────────────────────────────────────

HARNESS = r"""
'use strict';

/* A DOM of our own: the palette is drawn with elements, and the tests
   only need to know what it drew. */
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
}
Object.defineProperty(El.prototype, 'textContent', {
  get: function () { return this._text; },
  set: function (v) { this._text = String(v == null ? '' : v); this.children = []; }
});
El.prototype.appendChild = function (child) {
  this.children.push(child); child.parent = this; return child;
};
El.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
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
El.prototype.querySelectorAll = function (sel) {
  var out = [];
  var m = /^\[([A-Za-z-]+)=["']?([^\]"']*)["']?\]$/.exec(sel);
  if (!m) return out;
  (function walk(node) {
    for (var i = 0; i < node.children.length; i++) {
      var kid = node.children[i];
      if (kid.getAttribute(m[1]) === m[2]) out.push(kid);
      walk(kid);
    }
  })(this);
  return out;
};
El.prototype.closest = function () { return null; };
var focused = [];
El.prototype.focus = function () { focused.push(this); };
El.prototype.setSelectionRange = function () {};
El.prototype.scrollIntoView = function () {};

var dom = {};
['slash-menu', 'input', 'messages', 'composer', 'new-chat', 'provider',
 'project-picker'].forEach(function (id) { dom[id] = new El('div'); });
var docListeners = {};
var document = {
  createElement: function (tag) { return new El(tag); },
  getElementById: function (id) { return dom[id] || null; },
  addEventListener: function (name, fn) {
    if (!docListeners[name]) docListeners[name] = [];
    docListeners[name].push(fn);
  },
  dispatch: function (name, ev) {
    var fns = docListeners[name] || [];
    var fallback = { preventDefault: function () {}, stopPropagation: function () {} };
    for (var i = 0; i < fns.length; i++) fns[i](ev || fallback);
  },
  body: new El('body')
};

function $(id) { return dom[id] || null; }
function t(key) { return key; }         /* the dictionary of the harness */
var calls = [];
var SKILLS = [
  { slug: 'pricing-review', name: 'Pricing review',
    description: 'Reads the pricing notes', enabled: true },
  { slug: 'switched-off', name: 'Switched off',
    description: 'Not enabled', enabled: false }
];
var apiCalls = [];
function api(path) {
  apiCalls.push(path);
  if (path === '/api/skills') return Promise.resolve({ ok: true, skills: SKILLS });
  return Promise.resolve({ ok: true });
}
function autosize() {}
function send(text) { calls.push('send:' + text); }
function newChat() { calls.push('new'); }
function openRemember(text) { calls.push('remember:' + text); }
function openCanvas(text, name) { calls.push('canvas:' + name + '|' + text); }
function forkFrom(id) { calls.push('branch:' + id); }
function openProjectWorkspace() { calls.push('workspace'); }
function exportThread() { calls.push('export'); }
function openTemplates() { calls.push('templates'); }
var state = { projectKey: '', threadId: 7 };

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
    var skill = texts.length > 2;
    return { cmd: texts[0], name: skill ? texts[1] : '', desc: skill ? texts[2] : (texts[1] || ''),
             selected: row.getAttribute('aria-selected'), id: row.getAttribute('id') };
  });
}
function tick() { return new Promise(function (r) { setTimeout(r, 0); }); }

async function main() {
  var out = {};
  out.tokens = {};
  ['/', '/rem', '/remember x', 'hello', '/new\nfoo', '/new foo\nbar', ''].forEach(
    function (v) { out.tokens[v] = slashToken(v); });
  out.arg = slashArg('/remember We use PostgreSQL 16');

  type('/');
  out.opens = !dom['slash-menu'].hidden;
  out.items = rows();

  press('ArrowDown');
  out.afterDown = rows();
  press('ArrowUp');
  out.afterUp = rows();

  type('/rem');
  out.filtered = rows();

  calls = [];
  type('/new');
  press('Enter');
  out.newCommand = { calls: calls.slice(), value: dom['input'].value };

  calls = [];
  type('/remember We use PostgreSQL 16');
  press('Enter');
  out.rememberCommand = { calls: calls.slice(), value: dom['input'].value };

  calls = [];
  type('/canvas');
  press('Enter');
  out.canvasCommand = { calls: calls.slice() };

  calls = [];
  type('/branch');
  press('Enter');
  out.branchCommand = { calls: calls.slice() };

  calls = [];
  type('/export');
  press('Enter');
  out.exportCommand = { calls: calls.slice() };

  state.projectKey = 'alpha';
  calls = [];
  type('/workspace');
  press('Enter');
  out.workspaceCommand = { calls: calls.slice() };

  state.projectKey = '';
  calls = [];
  focused.length = 0;
  type('/workspace');
  press('Enter');
  out.workspaceWithoutProject = { calls: calls.slice(),
                                  picker: focused[focused.length - 1] === dom['project-picker'] };

  type('/');
  press('Escape');
  out.escapeCloses = dom['slash-menu'].hidden;

  type('/');
  document.dispatch('click', { target: dom['messages'] });
  out.clickOutsideCloses = dom['slash-menu'].hidden;

  type('/');
  type('hello');
  out.textCloses = dom['slash-menu'].hidden;

  calls = [];
  type('/');
  press('Tab');
  out.tabSelects = { calls: calls.slice() };

  type('/skill');
  await tick();
  out.skillRows = rows();
  out.askedForSkills = apiCalls.indexOf('/api/skills') >= 0;

  calls = [];
  type('/skill:pricing-review');
  await tick();
  out.skillFiltered = rows();
  press('Enter');
  out.skillPicked = { calls: calls.slice(), value: dom['input'].value };

  calls = [];
  type('/skill:pricing-review summarise the notes');
  press('Enter');
  out.skillSent = { calls: calls.slice(), value: dom['input'].value };

  console.log(JSON.stringify(out));
}
main().catch(function (e) { console.error(e && e.stack || e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def palette(tmp_path_factory):
    """What the palette does in a browser, checked with node."""
    if not NODE:
        pytest.skip("node not installed")
    script = HARNESS.replace("__BLOCK__", _slash_block())
    path = tmp_path_factory.mktemp("slash") / "palette.js"
    path.write_text(script, encoding="utf-8")
    run = subprocess.run([NODE, str(path)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_word_that_is_typed_decides_what_is_shown(palette):
    assert palette["tokens"]["/"] == "/"
    assert palette["tokens"]["/rem"] == "/rem"
    assert palette["tokens"]["/remember x"] == "/remember"
    assert palette["tokens"]["hello"] == ""
    assert palette["tokens"]["/new\nfoo"] == "", "a new line is not a command"
    assert palette["tokens"]["/new foo\nbar"] == "/new"
    assert palette["arg"] == "We use PostgreSQL 16"


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_a_slash_opens_the_palette_with_the_commands(palette):
    assert palette["opens"] is True
    cmds = [row["cmd"] for row in palette["items"]]
    for command in COMMANDS:
        assert command in cmds, command + " is not in the palette"
    # every row is an option of the listbox, and one of them is selected
    assert all(row["id"].startswith("slash-option-") for row in palette["items"])
    assert palette["items"][0]["selected"] == "true"
    assert sum(1 for row in palette["items"] if row["selected"] == "true") == 1


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_words_of_the_commands_come_from_the_dictionary(palette):
    first = palette["items"][0]
    assert first["cmd"] == "/new"
    assert first["desc"] == "chat.slash_new", "the description is not the word of the dictionary"


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_arrow_keys_walk_through_the_palette(palette):
    assert palette["items"][0]["selected"] == "true"
    assert palette["items"][1]["selected"] == "false"
    assert palette["afterDown"][0]["selected"] == "false"
    assert palette["afterDown"][1]["selected"] == "true"
    assert palette["afterUp"][0]["selected"] == "true"
    assert palette["afterUp"][1]["selected"] == "false"


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_palette_filters_what_the_person_types(palette):
    cmds = [row["cmd"] for row in palette["filtered"]]
    assert cmds == ["/remember"], cmds


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_a_command_runs_and_is_never_sent_as_a_message(palette):
    assert palette["newCommand"]["calls"] == ["new"]
    assert palette["newCommand"]["value"] == "", "the box is not emptied"


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_remember_takes_the_text_that_was_typed(palette):
    assert palette["rememberCommand"]["calls"] == ["remember:We use PostgreSQL 16"]
    assert palette["rememberCommand"]["value"] == ""


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_other_commands_run_too(palette):
    assert palette["canvasCommand"]["calls"] == ["canvas:|"]
    assert palette["branchCommand"]["calls"] == ["branch:null"]
    assert palette["exportCommand"]["calls"] == ["export"]
    assert palette["workspaceCommand"]["calls"] == ["workspace"]
    assert palette["workspaceWithoutProject"]["calls"] == []
    assert palette["workspaceWithoutProject"]["picker"] is True


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_escape_and_the_click_outside_close_the_palette(palette):
    assert palette["escapeCloses"] is True
    assert palette["clickOutsideCloses"] is True
    assert palette["textCloses"] is True, "the palette stays when the word is not a slash"


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_tab_key_chooses_what_is_highlighted(palette):
    assert palette["tabSelects"]["calls"] == ["new"]


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_skills_of_the_workshop_are_in_the_palette(palette):
    assert palette["askedForSkills"] is True, "the skills of the workshop are never asked for"
    rows = palette["skillRows"]
    assert len(rows) == 1, "a skill that is switched off is in the palette"
    assert rows[0]["cmd"] == "/skill:pricing-review"
    assert rows[0]["name"] == "Pricing review"
    assert rows[0]["desc"] == "Reads the pricing notes"


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_a_skill_lands_in_the_box_and_the_prompt_goes_to_the_agent(palette):
    assert palette["skillPicked"]["calls"] == [], "a skill is not a command of the chat"
    assert palette["skillPicked"]["value"] == "/skill:pricing-review "
    # and the prompt that follows it goes to the agent (the server expands it)
    assert palette["skillSent"]["calls"] == ["send:/skill:pricing-review summarise the notes"]


# ── 5. the skill on the server ─────────────────────────────────────────────

def _skill(name: str = "Pricing review", *, enabled: bool = True):
    from ops_dashboard.skills import workshop
    return workshop.create_skill(
        name=name, description="Reads the pricing notes",
        instructions="Read the pricing notes and say what is wrong with them.",
        enabled=enabled)


def test_a_message_without_a_skill_is_left_alone(env):
    assert team_chat.expand_skill_command("hello there") == "hello there"
    assert team_chat.expand_skill_command("") == ""
    assert team_chat.expand_skill_command("/news of the day") == "/news of the day"


def test_the_skill_of_the_workshop_goes_into_the_prompt(env):
    skill = _skill()
    out = team_chat.expand_skill_command("/skill:" + skill["slug"] + " summarise the notes")
    assert "Read the pricing notes" in out
    assert "[Skill: Pricing review]" in out
    assert out.endswith("summarise the notes")
    assert "/skill:" not in out, "the command is left in the prompt"


def test_the_skill_without_a_prompt_is_still_expanded(env):
    skill = _skill()
    out = team_chat.expand_skill_command("/skill:" + skill["slug"])
    assert "Read the pricing notes" in out
    assert out.endswith("wrong with them.")


def test_a_skill_that_is_switched_off_is_not_used(env):
    skill = _skill(enabled=False)
    message = "/skill:" + skill["slug"] + " summarise the notes"
    assert team_chat.expand_skill_command(message) == message


def test_a_skill_that_is_not_there_is_not_used(env):
    message = "/skill:no-such-skill summarise the notes"
    assert team_chat.expand_skill_command(message) == message


def test_the_title_of_the_conversation_does_not_carry_the_skill(env):
    assert team_chat.skill_free_text("/skill:pricing summarise the notes") == "summarise the notes"
    assert team_chat.skill_free_text("hello there") == "hello there"
    assert team_chat.skill_free_text("/skill:pricing") == "/skill:pricing"


def test_the_turn_sends_the_skill_to_the_agent(chat_db):
    """The prompt of the turn carries the instructions of the skill, and the
    message that is stored carries them too."""
    skill = _skill()
    turn = team_chat.ChatTurn("brain", "/skill:" + skill["slug"] + " summarise the notes")
    list(turn.events())
    assert FakeProvider.seen, "the agent was never asked"
    asked = FakeProvider.seen[-1][2]
    content = asked[-1]["content"]
    assert "Read the pricing notes" in content
    assert "summarise the notes" in content
    with db.db() as conn:
        rows = conn.execute(
            "SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY id",
            (turn.thread_id,)).fetchall()
    stored = [r["content"] for r in rows if r["role"] == "user"]
    assert stored and "Read the pricing notes" in stored[0]


def test_the_title_of_the_conversation_is_what_the_person_asked(chat_db):
    skill = _skill()
    turn = team_chat.ChatTurn("brain", "/skill:" + skill["slug"] + " summarise the notes")
    list(turn.events())
    with db.db() as conn:
        row = conn.execute("SELECT title FROM conversations WHERE id = ?",
                           (turn.thread_id,)).fetchone()
    assert row["title"] == "summarise the notes"

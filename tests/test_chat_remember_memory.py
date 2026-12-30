"""The Remember action of the chat: a message goes into the Brain (task #300).

The Brain keeps the memories the owner saved (task #299): a key, a value, a
category and a pinned flag. Until now the only door to them was the page of
/brain. Task #300 opens a second door: a "Remember" button on the messages
of /chat, which opens a small panel with the key, the value, the category
and the pin already filled in, and saves the message as a memory of the
Brain in one click (the "Memory updated" of ChatGPT, the "Save to Memory" of
OpenClaw).

What is checked here:

* **the name of a memory** (``ops_dashboard/brain_memories.py``): a name
  read out of a message is readable, deterministic, short enough for the
  limits of the manager, and different for two different messages (so two
  clicks never overwrite a memory that has nothing to do with them);
* **the route** (``POST /api/brain/memories/from-message``): it saves the
  message (201), it names the memory when no key is given, it refuses a
  body that cannot be read with a clean 400 (never a 500) and it refuses
  the caller that is not on this machine with a 403;
* **over the wire**: the same, with the real handler behind it;
* **the page**: the button of the message, the panel, the styles, the two
  languages, and the strict policy of the page (no inline script, no inline
  style, no inline handler);
* **the name in the browser**: the panel fills the key with the very name
  the server gives to the memory (the same algorithm, checked with node).

    pytest tests/test_chat_remember_memory.py -q
"""
from __future__ import annotations

import io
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

from ops_dashboard import brain_memories, db, routes_brain

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

CHAT_JS = (WEB / "chat.js").read_text(encoding="utf-8")
CHAT_HTML = (WEB / "chat.html").read_text(encoding="utf-8")
CHAT_CSS = (WEB / "chat.css").read_text(encoding="utf-8")

NODE = shutil.which("node")

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")

# The bodies a client can send that are not the body of a route.
MALFORMED = (
    b"{not json",
    b"",
    b"null",
    b"[1,2]",
    json.dumps("a string").encode(),
    b"123",
    b'{"a": tru}',
    b"\xff\xfe not utf-8",
)

# The words of the action, in the two languages.
REMEMBER_KEYS = (
    "remember", "remember_title", "remember_close", "remember_key",
    "remember_value", "remember_category", "remember_pin", "remember_cancel",
    "remember_save", "remember_saved", "remember_failed", "remember_open_brain",
    "remember_hint", "remember_empty", "remember_cat_preference",
    "remember_cat_fact", "remember_cat_rule", "remember_cat_goal",
    "remember_cat_context",
)

# The messages the name of a memory is read out of.
MESSAGES = (
    "The database of the product is PostgreSQL.",
    "We decided to ship on Friday.",
    "La base de datos es PostgreSQL.",
    "The API key lives in the vault, not in the repo.",
    "Hello there, good morning to you",
    "First line\nSecond line of the note",
    "A message without any word at all",
    "  ",
)


# ── the machine of the tests ────────────────────────────────────────────────

@pytest.fixture()
def env(tmp_path, monkeypatch):
    """A throwaway machine: its own database."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "remember.db")
    db.init_db()
    return tmp_path


@pytest.fixture()
def server(env):
    """The real handler on an ephemeral port."""
    from ops_dashboard.server import DashboardHandler

    class Handler(DashboardHandler):
        def log_message(self, *args):
            pass

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever,
                     kwargs=dict(poll_interval=0.02), daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    httpd.shutdown()
    httpd.server_close()


class FakeHandler:
    """The handler of the routes, without a server behind it."""

    def __init__(self, path: str, *, local: bool = True, body: bytes = b"{}") -> None:
        self.path = path
        self.local = local
        self.status = None
        self.body = None
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = io.BytesIO(body)

    def _is_local(self) -> bool:
        return self.local

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.status = status
        try:
            self.body = json.loads(body.decode("utf-8"))
        except ValueError:
            self.body = {"raw": body.decode("utf-8", "replace")}


def _route(fn, path: str, *, local: bool = True, body: bytes = b"{}") -> tuple[int, dict]:
    """The answer of a route of the manager, as (status, body)."""
    handler = FakeHandler(path, local=local, body=body)
    fn(handler)
    return handler.status, handler.body


def _request(base: str, path: str, method: str = "GET", raw: bytes | None = None):
    """The answer of a request over the wire, as (status, body)."""
    request = urllib.request.Request(base + path, data=raw, method=method)
    if raw is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(text)
        except ValueError:
            return exc.code, {"raw": text}


# ── 1. the name of a memory ────────────────────────────────────────────────

def test_the_name_of_a_memory_is_readable(env):
    key = brain_memories.derive_key("The database of the product is PostgreSQL.")
    assert key.startswith("the-database-of-the-product-is-postgresql")
    assert key == key.lower()
    assert " " not in key and "_" not in key


def test_the_name_of_a_memory_is_the_same_every_time(env):
    first = brain_memories.derive_key("The database of the product is PostgreSQL.")
    second = brain_memories.derive_key("The database of the product is PostgreSQL.")
    assert first == second


def test_two_different_messages_never_land_on_the_same_memory(env):
    said = [m for m in MESSAGES if m.strip()]
    keys = {brain_memories.derive_key(m) for m in said}
    assert len(keys) == len(said)


def test_the_name_of_a_memory_fits_the_limits_of_the_manager(env):
    for message in list(MESSAGES) + ["x" * 5000, "año nuevo, día de la razón y de la fiesta"]:
        key = brain_memories.derive_key(message)
        assert key, "a message without a word still gets a name"
        assert len(key) <= brain_memories.MAX_KEY
        assert key == key.strip()


def test_the_name_of_a_memory_uses_the_first_fact_of_the_message(env):
    """The fact is what names the memory best: the preamble of an answer
    ("Sure thing!") is not what the owner wants to remember."""
    key = brain_memories.derive_key(
        "Sure thing! The API key lives in the vault.")
    assert key.startswith("the-api-key-lives-in-the-vault")


def test_the_name_of_a_memory_falls_back_to_the_first_clause(env):
    key = brain_memories.derive_key("Hello there, good morning to you")
    assert key.startswith("hello-there-good-morning-to-you")


def test_a_message_with_no_word_still_gets_a_name(env):
    key = brain_memories.derive_key("   ")
    assert key.startswith("memory-")


def test_the_name_of_a_memory_is_readable_in_spanish(env):
    key = brain_memories.derive_key("La base de datos es PostgreSQL.")
    assert key.startswith("la-base-de-datos-es-postgresql")


# ── 2. the route ───────────────────────────────────────────────────────────

def test_the_route_saves_the_message(env):
    raw = json.dumps({"text": "The database of the product is PostgreSQL."}).encode()
    status, body = _route(routes_brain.brain_memories_from_message,
                           "/api/brain/memories/from-message", body=raw)
    assert status == 201
    assert body["ok"] is True
    memory = body["memory"]
    assert memory["key"].startswith("the-database-of-the-product-is-postgresql")
    assert memory["value"] == "The database of the product is PostgreSQL."
    assert memory["category"] == "fact"
    assert memory["pinned"] is False
    # the memory is really in the store of the Brain
    saved = brain_memories.list_memories()["memories"]
    assert [m["key"] for m in saved] == [memory["key"]]


def test_the_route_takes_the_key_the_client_gives(env):
    raw = json.dumps({"text": "anything at all", "key": "db"}).encode()
    status, body = _route(routes_brain.brain_memories_from_message,
                           "/api/brain/memories/from-message", body=raw)
    assert status == 201
    assert body["memory"]["key"] == "db"


def test_the_route_takes_the_category_and_the_pin(env):
    raw = json.dumps({"text": "We always answer in Spanish.", "category": "preference",
                      "pinned": True}).encode()
    status, body = _route(routes_brain.brain_memories_from_message,
                           "/api/brain/memories/from-message", body=raw)
    assert status == 201
    assert body["memory"]["category"] == "preference"
    assert body["memory"]["pinned"] is True
    # a pinned memory goes into the prompt of the brain
    assert "We always answer in Spanish." in brain_memories.pinned_context_block()


def test_clicking_twice_on_the_same_message_updates_the_same_memory(env):
    raw = json.dumps({"text": "The database of the product is PostgreSQL."}).encode()
    _route(routes_brain.brain_memories_from_message,
           "/api/brain/memories/from-message", body=raw)
    status, body = _route(routes_brain.brain_memories_from_message,
                           "/api/brain/memories/from-message", body=raw)
    assert status == 201
    assert brain_memories.list_memories()["summary"]["total"] == 1


def test_the_caller_that_is_not_on_this_machine_is_refused(env):
    raw = json.dumps({"text": "The database of the product is PostgreSQL."}).encode()
    status, body = _route(routes_brain.brain_memories_from_message,
                           "/api/brain/memories/from-message", local=False, body=raw)
    assert status == 403
    assert body["ok"] is False
    assert body["error"] == "local_only"


@pytest.mark.parametrize("raw", MALFORMED)
def test_a_body_that_is_not_a_body_is_a_400(env, raw):
    status, body = _route(routes_brain.brain_memories_from_message,
                           "/api/brain/memories/from-message", body=raw)
    assert status == 400
    assert body["ok"] is False
    assert body["error"]


@pytest.mark.parametrize("payload", [
    {},
    {"text": ""},
    {"text": "   "},
    {"text": 42},
    {"text": ["a message"]},
    {"text": "a message", "key": 42},
    {"text": "a message", "category": "not-a-category"},
    {"text": "a message", "category": 7},
    {"text": "a message", "pinned": "yes"},
    {"text": "a message", "pinned": 1},
])
def test_a_field_of_the_wrong_type_is_a_400(env, payload):
    raw = json.dumps(payload).encode()
    status, body = _route(routes_brain.brain_memories_from_message,
                           "/api/brain/memories/from-message", body=raw)
    assert status == 400
    assert body["ok"] is False
    assert body["error"]


def test_a_key_that_is_too_long_is_a_400(env):
    raw = json.dumps({"text": "a message", "key": "k" * 500}).encode()
    status, body = _route(routes_brain.brain_memories_from_message,
                           "/api/brain/memories/from-message", body=raw)
    assert status == 400
    assert body["ok"] is False


def test_a_text_that_is_too_long_is_cut_and_not_refused(env):
    raw = json.dumps({"text": "x" * (brain_memories.MAX_VALUE + 500)}).encode()
    status, body = _route(routes_brain.brain_memories_from_message,
                           "/api/brain/memories/from-message", body=raw)
    assert status == 201
    assert len(body["memory"]["value"]) == brain_memories.MAX_VALUE


def test_the_route_is_registered():
    from ops_dashboard.routing import router
    assert ("POST", "/api/brain/memories/from-message") in set(router.registered())


# ── 3. over the wire ───────────────────────────────────────────────────────

def test_the_action_answers_over_the_wire(server):
    raw = json.dumps({"text": "The database of the product is PostgreSQL."}).encode()
    status, body = _request(server, "/api/brain/memories/from-message", "POST", raw)
    assert status == 201
    assert body["ok"] is True
    assert body["memory"]["key"].startswith("the-database-of-the-product-is-postgresql")

    status, body = _request(server, "/api/brain/memories")
    assert len(body["memories"]) == 1
    assert body["memories"][0]["key"] == body["memories"][0]["key"]


@pytest.mark.parametrize("raw", MALFORMED)
def test_no_malformed_body_is_a_500_over_the_wire(server, raw):
    status, body = _request(server, "/api/brain/memories/from-message", "POST", raw)
    assert status < 500, (raw, status, body)
    if status >= 400:
        assert body.get("ok") is False
        assert body.get("error")


def test_the_action_never_answers_a_500(server):
    """Every body a client can send to the action."""
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        for raw in MALFORMED:
            status, body = _request(server, "/api/brain/memories/from-message", method, raw)
            assert status < 500, (method, raw, status)
            text = json.dumps(body)
            assert not any(m in text for m in _ERROR_MARKERS), (method, text[:200])


# ── 4. the page ────────────────────────────────────────────────────────────

def _words(locale: str) -> dict:
    data = json.loads((I18N / ("chat." + locale + ".json")).read_text(encoding="utf-8"))
    return data["chat"]


def test_the_two_languages_say_the_same_thing_about_the_action():
    english = _words("en")
    spanish = _words("es")
    assert set(english) == set(spanish)
    for key in REMEMBER_KEYS:
        assert key in english, key + " is not in the English dictionary"
        assert key in spanish, key + " is not in the Spanish dictionary"
        assert english[key].strip(), key + " is empty in English"
        assert spanish[key].strip(), key + " is empty in Spanish"
        assert set(re.findall(r"\{(\w+)\}", english[key])) == \
               set(re.findall(r"\{(\w+)\}", spanish[key])), key + " fills other slots"


def test_the_person_is_told_that_the_memory_is_saved():
    assert _words("en")["remember_saved"] == "Saved to Brain Memory"
    assert _words("en")["remember_save"] == "Save to Brain Memory"
    assert _words("es")["remember_saved"] == "Guardado en la memoria del cerebro"
    assert "/brain" in _words("en")["remember_open_brain"]
    assert "/brain" in _words("es")["remember_open_brain"]


def test_the_page_asks_for_the_words_it_shows():
    for key in REMEMBER_KEYS:
        word = "chat." + key
        assert word in CHAT_HTML or word in CHAT_JS, (
            key + " is never asked for: the button would show the key")


def test_the_page_carries_the_panel_of_the_action():
    for ident in ("remember-modal", "remember-key", "remember-value",
                  "remember-category", "remember-pinned", "remember-save",
                  "remember-cancel", "remember-close", "remember-status"):
        assert 'id="' + ident + '"' in CHAT_HTML, "there is no #" + ident + " in the page"
    assert 'role="dialog"' in CHAT_HTML
    assert 'aria-labelledby="remember-title"' in CHAT_HTML
    # the five categories of the manager of /brain
    for category in brain_memories.CATEGORIES:
        assert 'value="' + category + '"' in CHAT_HTML, category


def test_the_message_offers_the_remember_button():
    """The button sits with the other actions of the message."""
    assert "function rememberButton(" in CHAT_JS
    block = CHAT_JS.split("function agentBlock(")[1].split("function showCopy(")[0]
    assert "actions.appendChild(rememberBtn)" in block
    assert "actions.appendChild(branch)" in block
    # the bubble of the person has one too
    bubble = CHAT_JS.split("function userBubble(")[1].split("function agentBlock(")[0]
    assert "rememberButton(text)" in bubble
    # and it appears with the answer, like the buttons of the Canvas
    show = CHAT_JS.split("function showCopy(")[1].split("function setStatus(")[0]
    assert "block.rememberBtn.hidden = !has" in show


def test_the_panel_opens_with_the_message_and_saves_it():
    assert "function openRemember(" in CHAT_JS
    assert "function saveRemember(" in CHAT_JS
    assert "/api/brain/memories/from-message" in CHAT_JS
    open_remember = CHAT_JS.split("function openRemember(")[1].split("function closeRemember(")[0]
    assert "key.value = rememberKey(body)" in open_remember
    assert "value.value = body" in open_remember
    assert "cat.value = 'fact'" in open_remember
    assert "modal.hidden = false" in open_remember
    save = CHAT_JS.split("async function saveRemember(")[1].split("var rememberClose")[0]
    assert "method: 'POST'" in save
    assert "category" in save and "pinned" in save
    assert "rememberStatus(t('chat.remember_saved'), true)" in save
    # the confirmation carries the link to /brain
    status = CHAT_JS.split("function rememberStatus(")[1].split("async function saveRemember(")[0]
    assert "link.href = '/brain'" in status
    assert "document.createTextNode" in status, "the words of the status are not text"


def test_escape_closes_the_panel():
    escape = CHAT_JS.split("if (e.key === 'Escape') {")[1].split("return;")[0]
    assert "rememberModalOpen()" in escape and "closeRemember()" in escape


def test_the_styles_of_the_action_live_in_the_stylesheet():
    for cls in (".remember-btn", ".remember-modal", ".remember-box", ".remember-head",
                ".remember-title", ".remember-close", ".remember-field",
                ".remember-field-label", ".remember-pin", ".remember-hint",
                ".remember-status", ".remember-foot", ".remember-cancel",
                ".remember-save"):
        assert cls in CHAT_CSS, "there is no " + cls + " in the stylesheet"


def test_the_styles_of_the_action_use_the_tokens_of_the_design_system():
    """The colours of the panel come from /theme.css: a colour written
    down belongs to one appearance only."""
    start = CHAT_CSS.index("/* ---------- the Remember action")
    block = CHAT_CSS[start:]
    # the comments of the file are not declarations
    block = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
    names = set(re.findall(r"var\((--[a-z0-9-]+)\)", block))
    assert names, "the panel uses no token of the design system"
    for name in names:
        assert name.startswith("--cl-"), name + " is not a token of the design system"
    # no palette of its own
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", block)
    assert not re.search(r"\b(?:rgba?|hsla?)\s*\(", block)


def test_the_action_adds_no_media_query():
    """The narrow rules live in the media blocks that are already there."""
    assert CHAT_CSS.count("@media") == 2, "a media block was added to the stylesheet"


class _Scan(HTMLParser):
    """What the policy of a page would have to allow or forbid."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.handlers = []
        self.style_attrs = 0
        self.inline_scripts = 0

    def handle_starttag(self, tag, attrs):
        a = {}
        for k, v in attrs:
            a[k.lower()] = v or ""
        if tag == "script" and "src" not in a:
            if a.get("type", "").lower() not in ("application/json", "application/ld+json", "importmap"):
                self.inline_scripts += 1
        for name in a:
            if re.match(r"^on[a-z]+$", name, re.I):
                self.handlers.append(name)
            if name == "style":
                self.style_attrs += 1

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)


def test_the_page_of_the_chat_carries_no_inline_code():
    """The page is served with script-src 'self': an inline script, an
    inline style or an inline handler does not run at all."""
    scan = _Scan()
    scan.feed(CHAT_HTML)
    assert scan.inline_scripts == 0, "the page has an inline script"
    assert scan.handlers == [], "inline event handlers: " + str(scan.handlers)
    assert scan.style_attrs == 0, "the page has an inline style"
    assert "@media" not in CHAT_HTML
    assert "@media" not in CHAT_JS


def test_the_script_of_the_chat_writes_no_inline_code():
    code = re.sub(r"^[ \t]*//.*$", "", CHAT_JS, flags=re.M)
    handler = re.compile("\\son[a-z]{3,}\\s*=\\s*(?:\\\\?[\"'])", re.I)
    assert not handler.search(code), "an inline event handler in chat.js"
    assert not re.search(r"\\sstyle\\s*=\\s*[\"']", code), "an inline style in chat.js"
    assert not re.search(r"\\.style\\s*=", code), "the script writes a style of its own"


# ── 5. the name in the browser ─────────────────────────────────────────────

def _js_names(messages: list[str]) -> dict:
    """The name the browser gives to a message, with node."""
    src = CHAT_JS
    start = src.index("  var REMEMBER_FACT_CUE")
    end = src.index("  // The button of a message", start)
    script = src[start:end] + (
        "\nconst cases = JSON.parse(process.argv[1]); const out = {};"
        "cases.forEach(function (t) { out[t] = rememberKey(t); });"
        "console.log(JSON.stringify(out));")
    run = subprocess.run([NODE, "-e", script, json.dumps(messages)],
                         capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_name_the_person_sees_is_the_name_the_memory_carries(env):
    """The panel fills the key with the very name the server gives to the
    memory: the same algorithm, in the two places."""
    names = _js_names(list(MESSAGES))
    for message in MESSAGES:
        assert names[message] == brain_memories.derive_key(message), message



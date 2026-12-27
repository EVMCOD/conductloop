"""The Canvas of the chat: edit an answer beside the conversation, and save it.

An answer of an agent is not always the end of the story: the person wants
to correct a paragraph, to turn it into a note, to keep it. The Canvas is
the side panel where that happens: it opens beside the chat (the
conversation stays on the left), it holds the Markdown the agent wrote, and
it can be edited there. From the panel, or straight from the answer, the text
goes to the vault (the capture inbox of the app) in one click.

Three things have to be true at the same time:

* the panel is really there — the markup, the styles and the behaviour are
  in the files of the page, and the buttons of the answer sit next to the
  button of the branch;
* the note of the Canvas really lands in the inbox: the API takes the text
  under "text" (and still under "content"), answers 200 and keeps it;
* the page stays under a strict policy: no inline script, no inline style,
  no inline handler — every button is a listener and every style is a class.

The server of these tests stays on this machine: no provider, no key, no
network and no credit are ever spent here.
"""
from __future__ import annotations

import json
import re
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

CHAT_JS = (WEB / "chat.js").read_text(encoding="utf-8")
CHAT_HTML = (WEB / "chat.html").read_text(encoding="utf-8")
CHAT_CSS = (WEB / "chat.css").read_text(encoding="utf-8")

# The words of the Canvas, in the two languages.
CANVAS_KEYS = (
    "canvas_title", "canvas_open", "canvas_save", "canvas_copy",
    "canvas_download", "canvas_close", "canvas_editor", "canvas_hint",
    "canvas_saved", "canvas_saved_toast", "canvas_save_failed",
    "canvas_empty", "canvas_downloaded",
)


# ── the words ───────────────────────────────────────────────────────────────

def _words(locale: str) -> dict:
    data = json.loads((I18N / ("chat." + locale + ".json")).read_text(encoding="utf-8"))
    return data["chat"]


def test_the_two_languages_say_the_same_thing_about_the_canvas():
    """A word in one language and not in the other is a word nobody reads."""
    english = _words("en")
    spanish = _words("es")
    for key in CANVAS_KEYS:
        assert key in english, key + " is not in the English dictionary"
        assert key in spanish, key + " is not in the Spanish dictionary"
        assert english[key].strip(), key + " is empty in English"
        assert spanish[key].strip(), key + " is empty in Spanish"
        # The placeholders of a word are the same in the two languages.
        assert set(re.findall(r"\{(\w+)\}", english[key])) == \
               set(re.findall(r"\{(\w+)\}", spanish[key])), key + " fills other slots"


def test_the_canvas_says_what_it_does_in_both_languages():
    """The buttons say what they do, in the language of the person."""
    assert _words("en")["canvas_open"] == "Open in Canvas"
    assert _words("es")["canvas_open"] == "Abrir en Canvas"
    assert _words("en")["canvas_save"] == "Save to Vault"
    assert _words("es")["canvas_save"] == "Guardar en Vault"
    assert _words("es")["canvas_copy"] == "Copiar"
    assert _words("es")["canvas_download"] == "Descargar .md"


def test_the_page_asks_for_the_words_it_shows():
    """Every word of the Canvas is asked for by the page that shows it."""
    for key in CANVAS_KEYS:
        word = "chat." + key
        assert word in CHAT_HTML or word in CHAT_JS, (
            key + " is never asked for: the button would show the key")


# ── the panel ───────────────────────────────────────────────────────────────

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


def test_the_page_carries_the_panel_of_the_canvas():
    """The panel is in the page: the markup of the side editor."""
    for ident in ("canvas", "canvas-editor", "canvas-copy", "canvas-download",
                  "canvas-save", "canvas-close"):
        assert 'id="' + ident + '"' in CHAT_HTML, "there is no #" + ident + " in the page"
    assert "<textarea" in CHAT_HTML, "the Canvas has no editable area"
    # The panel is a dialog of its own, with a name: it is not a div nobody
    # can find.
    assert 'role="dialog"' in CHAT_HTML
    assert 'aria-labelledby="canvas-title"' in CHAT_HTML


def test_the_answer_offers_the_canvas_next_to_the_branch():
    """The buttons of the answer live in the bar of the actions."""
    assert ".msg-actions" in CHAT_JS
    assert "canvasAction('open'" in CHAT_JS
    assert "canvasAction('save'" in CHAT_JS
    # They are put in the bar of the actions, next to the branch.
    block = CHAT_JS.split("function agentBlock(")[1].split("function showCopy(")[0]
    assert "actions.appendChild(openBtn)" in block
    assert "actions.appendChild(saveBtn)" in block
    assert "actions.appendChild(branch)" in block
    assert "canvas-action" in CHAT_JS


def test_the_canvas_opens_with_the_text_of_the_answer():
    """The panel opens with the Markdown the agent wrote."""
    assert "function openCanvas(" in CHAT_JS
    open_canvas = CHAT_JS.split("function openCanvas(")[1].split("function closeCanvas(")[0]
    assert "ed.value" in open_canvas, "the panel opens empty"
    assert "panel.hidden = false" in open_canvas, "the panel never opens"
    assert "answer.rawAnswer" in CHAT_JS, "the panel opens with the markup, not with the text"


def test_the_canvas_saves_the_note_in_the_vault():
    """The note goes to the capture inbox of the app, in one click."""
    assert "'/api/capture'" in CHAT_JS
    save = CHAT_JS.split("async function saveToVault(")[1].split("function vaultBack(")[0]
    assert "kind: 'note'" in save
    assert "text: body" in save
    assert "method: 'POST'" in save
    # The person is told that it worked.
    assert "chat.canvas_saved_toast" in CHAT_JS


def test_the_canvas_copies_and_downloads_and_closes():
    """The head of the panel has the three buttons and the way out."""
    assert "copyToClipboard(text)" in CHAT_JS
    assert "downloadMarkdown(text" in CHAT_JS
    assert "onCanvasButton('canvas-close'" in CHAT_JS
    # Escape closes it too.
    escape = CHAT_JS.split("if (e.key === 'Escape') {")[1].split("return;")[0]
    assert "canvasIsOpen()" in escape and "closeCanvas()" in escape


def test_the_styles_of_the_canvas_live_in_the_stylesheet():
    """The panel is drawn by classes, not by an inline style."""
    for cls in (".canvas", ".canvas-head", ".canvas-title", ".canvas-tools",
                ".canvas-btn", ".canvas-editor", ".canvas-hint", ".canvas-close",
                ".canvas-action"):
        assert cls in CHAT_CSS, "there is no " + cls + " in the stylesheet"


# ── the strict policy ───────────────────────────────────────────────────────

def test_the_page_of_the_chat_carries_no_inline_code():
    """The page is served with script-src 'self': an inline script, an
    inline style or an inline handler does not run at all."""
    scan = _Scan()
    scan.feed(CHAT_HTML)
    assert scan.inline_scripts == 0, "the page has an inline script"
    assert scan.handlers == [], "inline event handlers: " + str(scan.handlers)
    assert scan.style_attrs == 0, "the page has an inline style"


def test_the_script_of_the_chat_writes_no_inline_code():
    """The markup the panel builds may not carry an inline handler or an
    inline style either."""
    code = re.sub(r"^[ \t]*//.*$", "", CHAT_JS, flags=re.M)
    handler = re.compile("\\son[a-z]{3,}\\s*=\\s*(?:\\\\?[\"'])", re.I)
    assert not handler.search(code), "an inline event handler in chat.js"
    style = re.compile("\\sstyle\\s*=\\s*\\\\?[\"']", re.I)
    assert not style.search(code), "an inline style in chat.js"
    attribute = re.compile("setAttribute\\(\\s*['\"](?:style|on[a-z]+)['\"]", re.I)
    assert not attribute.search(code), "an inline attribute in chat.js"


def test_the_buttons_of_the_canvas_are_listeners():
    """Every button of the panel is a listener, never an inline handler."""
    for ident in ("canvas-copy", "canvas-download", "canvas-save", "canvas-close"):
        listener = "onCanvasButton('" + ident + "'"
        assert listener in CHAT_JS, "#" + ident + " has no listener"
    # The helper really listens: it adds the listener to the button.
    helper = CHAT_JS.split("function onCanvasButton(")[1].split("onCanvasButton('canvas-copy'")[0]
    assert "addEventListener" in helper
    # The buttons of the answers are listened to in one place, because the
    # answers are drawn again and again.
    assert "$('messages').addEventListener" in CHAT_JS
    assert "[data-canvas-action]" in CHAT_JS


# ── the API: the note of the Canvas ─────────────────────────────────────────

@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine."""
    from ops_dashboard import db as _db
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "canvas.db")
    _db.init_db()
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPS_CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("OPS_VAULT_ROOT", str(tmp_path / "vault"))
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")

    class _Quiet(DashboardHandler):
        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                     daemon=True).start()
    try:
        yield "http://127.0.0.1:" + str(httpd.server_address[1])
    finally:
        httpd.shutdown()
        httpd.server_close()


def _req(base: str, path: str, method: str = "GET", *, raw=None):
    """(status, the body) of a request. A 400 is a status, not an exception."""
    req = urllib.request.Request(base + path, data=raw, method=method)
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _capture(base: str, kind: str, text: str, content=None):
    """A note in the inbox. The name of the text is the one the Canvas
    uses; the other one is the one the inbox has always used."""
    payload = dict()
    payload["kind"] = kind
    if content is None:
        payload["text"] = text
    else:
        payload["content"] = content
    return _req(base, "/api/capture", "POST", raw=json.dumps(payload).encode())


def test_the_note_of_the_canvas_lands_in_the_inbox(server):
    """One click: the text of the Canvas is a note in the capture inbox."""
    st, body = _capture(server, "note", "# A note\n\nFrom the Canvas.")
    assert st == 200, body
    data = json.loads(body)
    assert data["ok"] is True
    assert data["id"], "the note has no id"

    st, body = _req(server, "/api/capture")
    assert st == 200, body
    captures = json.loads(body)["captures"]
    assert len(captures) == 1
    assert captures[0]["content"] == "# A note\n\nFrom the Canvas."
    assert captures[0]["kind"] == "note"


def test_the_note_of_the_canvas_keeps_its_markdown(server):
    """The note keeps its lines: a note that loses its format is a worse
    note."""
    text = "## Title\n\n- one\n- two\n\n`code`"
    st, body = _capture(server, "note", text)
    assert st == 200, body
    st, body = _req(server, "/api/capture")
    assert json.loads(body)["captures"][0]["content"] == text


def test_the_inbox_still_takes_the_name_it_always_took(server):
    """The inbox has always called the note "content": it still does."""
    st, body = _capture(server, "note", "", content="from the bookmarklet")
    assert st == 200, body
    st, body = _req(server, "/api/capture")
    assert json.loads(body)["captures"][0]["content"] == "from the bookmarklet"


def test_an_empty_note_is_refused_and_not_a_crash(server):
    """A note with no words is a 400: the button says so and the server
    keeps running."""
    st, body = _capture(server, "note", "   ")
    assert st == 400, body
    assert json.loads(body)["ok"] is False
    # The inbox is untouched.
    st, body = _req(server, "/api/capture")
    assert json.loads(body)["captures"] == []


def test_a_body_that_is_not_a_note_is_refused_and_not_a_crash(server):
    """A body that is not an object is a 400, never the traceback of the
    server."""
    st, body = _req(server, "/api/capture", "POST", raw=b"[1, 2, 3]")
    assert st == 400, body
    assert json.loads(body)["ok"] is False

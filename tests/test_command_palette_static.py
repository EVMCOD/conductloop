"""The global command palette (⌘K / Ctrl+K).

The palette is one door to everything: the shortcut opens it, it filters as
you type, the arrow keys walk the results, Enter opens one and Escape closes
it. It knows the main views of the app, the actions that are worth one
keystroke and — from two letters on — everything that says what was typed:
the chats, the skills, the TaskFlows and the connectors (the one search of
the app, task #278).

It lives in web/app-nav.js, the file every page of the app window loads, so
the shortcut is the same everywhere; its words live in the shared dictionary
(command_palette.*), so it speaks the language of the person. The page it
opens and the styles it wears are checked here too: a palette that points at
a page that does not exist, or that breaks the CSP of the page it lives in,
is a palette nobody can use.

These checks read the source: they run in CI without a browser.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "ops_dashboard" / "web"
NAV = (WEB / "app-nav.js").read_text(encoding="utf-8")
CSS = (WEB / "theme.css").read_text(encoding="utf-8")

# Pages that are not part of the app window (see STANDALONE in app-nav.js):
# the palette is not there, the same way the sidebar is not.
STANDALONE = {"wizard.html", "tour.html", "pair.html", "browser.html", "mobile.html"}


def _commands() -> list[dict[str, str]]:
    """The commands of the palette, as they are written in the source."""
    block = NAV.split("var CMDK_COMMANDS = [")[1].split("];")[0]
    out = []
    for line in block.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        item = dict(re.findall(r"(\w+):\s*'([^']*)'", line))
        assert item, line
        out.append(item)
    return out


def _dictionary(lang: str) -> dict:
    return json.loads((WEB / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))


# ── the module ────────────────────────────────────────────────────────────

def test_the_palette_lives_in_the_nav_module_every_page_loads():
    assert "var CMDK_COMMANDS = [" in NAV
    assert "function initCommandPalette()" in NAV
    assert "initCommandPalette();" in NAV
    # The button that opens it is in the head of the nav, on every page.
    assert 'id="cmdk-trigger"' in NAV
    assert "cmdkTriggerHtml()" in NAV


def test_the_palette_is_reachable_from_every_page_of_the_app_window():
    for page in sorted(WEB.glob("*.html")):
        html = page.read_text(encoding="utf-8")
        if page.name in STANDALONE:
            continue
        assert '<script src="/app-nav.js"></script>' in html, page.name


def test_the_shortcut_opens_the_palette_and_the_keys_drive_it():
    handler = NAV.split("function initCommandPalette()")[1].split("var trigger")[0]
    assert "e.metaKey || e.ctrlKey" in handler          # ⌘K on the Mac, Ctrl+K elsewhere
    assert "String(e.key).toLowerCase() !== 'k'" in handler
    assert "e.preventDefault()" in handler
    keys = NAV.split("function cmdkOnKey(e)")[1].split("function cmdkBuild()")[0]
    for key in ("ArrowDown", "ArrowUp", "Enter", "Escape"):
        assert f"e.key === '{key}'" in keys, key
    # The keys the palette handles do not reach the page underneath it.
    assert "e.stopImmediatePropagation()" in keys


def test_the_palette_opens_the_main_views_of_the_app():
    hrefs = {c.get("href") for c in _commands()}
    for path in ("/chat", "/sessions", "/learning", "/", "/wizard", "/setup"):
        assert path in hrefs, path


def test_the_palette_has_the_quick_actions():
    commands = _commands()
    idle = [c for c in commands if c.get("action") == "closeIdle"]
    assert len(idle) == 1
    # Closing the idle sessions is a write: the server wants the CSRF token.
    assert "'/api/sessions/close-idle'" in NAV
    assert "method: 'POST'" in NAV
    assert "'X-CSRF-Token'" in NAV
    assert "csrfToken()" in NAV
    # The other two actions are a page away.
    assert "/chat?search=1" in {c.get("href") for c in commands}
    assert "command_palette.action_new_chat" in NAV


def test_the_palette_looks_for_everything_after_two_letters():
    """The palette asks the search of the app (task #278), not the chats alone.

    It used to ask the sidebar of the chats for the conversations that say
    the word; now it asks the one search of the app, which answers with the
    chats, the skills, the TaskFlows and the connectors.
    """
    assert "'/api/search?q='" in NAV
    assert "q.length < 2" in NAV
    # A result opens the thing it names: the URL comes with the answer.
    assert "row.url" in NAV


def test_a_thread_result_opens_the_chat_it_names():
    chat = (WEB / "chat.js").read_text(encoding="utf-8")
    assert "params.get('thread')" in chat
    # "Search chats" lands on the page with the search box focused.
    assert "params.get('search')" in chat


def test_the_icons_of_the_palette_are_in_the_sprite():
    sprite = set(re.findall(r"^\s*\['([a-z]+)', '<", NAV, re.M))
    used = {c["icon"] for c in _commands() if c.get("icon")}
    assert used
    assert used <= sprite, used - sprite


def test_the_pages_the_palette_opens_exist():
    pages = {p.stem for p in WEB.glob("*.html")}
    for href in {c.get("href") for c in _commands() if c.get("href")}:
        path = href.split("?")[0].strip("/")
        if not path:
            continue          # the dashboard itself
        assert path in pages, href


# ── the words ─────────────────────────────────────────────────────────────

def test_the_words_of_the_palette_are_written_in_both_languages():
    en = _dictionary("en").get("command_palette")
    es = _dictionary("es").get("command_palette")
    assert en and es, "the palette needs its words in both languages"
    assert set(en) == set(es), "the same keys in both languages"
    assert len(en) > 15


def test_every_word_the_palette_uses_is_in_the_dictionary():
    used = set(re.findall(r"command_palette\.([a-z_]+)", NAV))
    assert len(used) > 15
    for lang in ("en", "es"):
        words = _dictionary(lang)["command_palette"]
        for key in used:
            assert key in words, f"{lang}: command_palette.{key}"


def test_the_words_of_the_palette_are_not_empty():
    for lang in ("en", "es"):
        words = _dictionary(lang)["command_palette"]
        for key, value in words.items():
            assert isinstance(value, str) and value.strip(), f"{lang}: {key}"


# ── the CSP ───────────────────────────────────────────────────────────────

def test_the_palette_writes_no_inline_code():
    """The pages of the app window are served with a strict policy on some of
    them and a legacy one on the rest: neither allows an inline script or an
    inline style, so the palette is built with classes and addEventListener."""
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", NAV, re.I)
    assert not re.search(r"\son[a-z]+\s*=\s*[\"']", NAV, re.I)
    assert not re.search(r"\sstyle\s*=\s*[\"']", NAV, re.I)
    assert not re.search(r"setAttribute\(\s*['\"](?:style|on[a-z]+)['\"]", NAV, re.I)
    assert not re.search(r"\beval\s*\(|\bnew\s+Function\b|document\.write", NAV)


def test_the_palette_asks_the_server_for_nothing_outside_the_app():
    assert not re.search(r"""(?:fetch|EventSource|WebSocket)\s*\(\s*['"`]https?://""", NAV)
    assert not re.search(r"""url\(\s*['"]?https?://""", CSS)


def test_the_styles_of_the_palette_are_in_the_shared_stylesheet():
    for selector in (".cmdk ", ".cmdk-box", ".cmdk-head", ".cmdk-input", ".cmdk-list",
                     ".cmdk-item", ".cmdk-item.is-active", ".cmdk-foot", ".cmdk-status",
                     ".cmdk-trigger"):
        assert selector in CSS, selector
    assert ".cmdk[hidden] { display: none; }" in CSS

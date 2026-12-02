"""The shortcuts of the chat, and the sheet that says what they do.

The chat is used with the hands on the keyboard: a new chat, the search of the
chats by topic, the library of prompts. The keys that save the hands are
global (the same in every chat), in the style of Raycast or Linear:
⌘⇧O / Ctrl+Shift+O opens a new chat and puts the cursor in the box,
⌘⇧F / Ctrl+Shift+F goes to the search of the chats, and Escape closes the
menus that are open and brings the cursor back.

The sheet that lists them is discreet: a question mark in the bar of the chat,
or the command palette (⌘K). It is a real dialog, it is drawn with classes
and listeners (the page is served under a strict CSP), and it speaks the
language of the person.

These checks read the source: they run in CI without a browser.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "ops_dashboard" / "web"
CHAT_JS = (WEB / "chat.js").read_text(encoding="utf-8")
CHAT_HTML = (WEB / "chat.html").read_text(encoding="utf-8")
CHAT_CSS = (WEB / "chat.css").read_text(encoding="utf-8")
NAV_JS = (WEB / "app-nav.js").read_text(encoding="utf-8")


def _chat_words(lang: str) -> dict:
    return json.loads((WEB / "i18n" / f"chat.{lang}.json").read_text(encoding="utf-8"))["chat"]


def _shared_words(lang: str) -> dict:
    return json.loads((WEB / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))


# ── the shortcuts ──────────────────────────────────────────────────────────

def test_the_new_chat_has_a_key():
    # ⌘⇧O / Ctrl+Shift+O: a new chat, with the cursor in the box of the message.
    assert "(e.metaKey || e.ctrlKey) && e.shiftKey && (e.key === 'O' || e.key === 'o')" in CHAT_JS
    assert "if (!state.busy) newChat();" in CHAT_JS
    assert "focusComposer();" in CHAT_JS
    # The key of the browser (⌘⇧O opens a file) must not fight ours.
    assert "e.preventDefault();" in CHAT_JS


def test_the_search_of_the_chats_has_a_key():
    # ⌘⇧F / Ctrl+Shift+F: the search of the chats by topic.
    assert "(e.metaKey || e.ctrlKey) && e.shiftKey && (e.key === 'F' || e.key === 'f')" in CHAT_JS
    assert "var search = $('thread-search');" in CHAT_JS
    assert "search.focus();" in CHAT_JS


def test_escape_closes_the_menus_and_brings_the_cursor_back():
    assert "if (e.key === 'Escape') {" in CHAT_JS
    assert "if (shortcutsOpen()) { closeShortcuts(); closed = true; }" in CHAT_JS
    assert "if (templatesOpen()) { closeTemplates(); closed = true; }" in CHAT_JS
    # The cursor goes back to the box of the message: that is where the hands were.
    assert "function focusComposer()" in CHAT_JS
    assert "if (box) box.focus();" in CHAT_JS


def test_the_question_mark_opens_the_sheet():
    assert "if (e.key === '?' && !writing(e.target))" in CHAT_JS
    # The keys of the page stay out of the way while the person is writing.
    assert "function writing(target)" in CHAT_JS
    assert "target.isContentEditable === true" in CHAT_JS


def test_the_keys_are_written_for_the_keyboard_of_the_person():
    # On the Mac the sheet says ⌘ and ⇧; elsewhere, Ctrl and Shift.
    assert "var IS_MAC = /Mac|iPhone|iPad|iPod/.test(" in CHAT_JS
    assert "function modKey() { return IS_MAC ? '⌘' : 'Ctrl'; }" in CHAT_JS
    assert "function shiftKey() { return IS_MAC ? '⇧' : 'Shift'; }" in CHAT_JS
    assert "function shortcutRows()" in CHAT_JS


# ── the sheet ──────────────────────────────────────────────────────────────

def test_the_bar_of_the_chat_has_a_question_mark():
    assert 'id="shortcuts-btn"' in CHAT_HTML
    assert "$('shortcuts-btn')" in CHAT_JS
    assert "shortcutsBtn.addEventListener('click'" in CHAT_JS


def test_the_sheet_is_a_dialog_that_starts_closed():
    assert 'id="shortcuts-modal"' in CHAT_HTML
    assert 'role="dialog"' in CHAT_HTML
    assert 'aria-modal="true"' in CHAT_HTML
    assert re.search(r'id="shortcuts-modal"[^>]*\bhidden\b', CHAT_HTML, re.S)
    # It has a title and a way out.
    assert 'id="shortcuts-title"' in CHAT_HTML
    assert 'id="shortcuts-close"' in CHAT_HTML
    assert "$('shortcuts-close')" in CHAT_JS
    assert "shortcutsClose.addEventListener('click'" in CHAT_JS


def test_the_sheet_lists_the_keys_and_closes_again():
    assert "function openShortcuts()" in CHAT_JS
    assert "function closeShortcuts()" in CHAT_JS
    assert "function renderShortcuts()" in CHAT_JS
    # The list is drawn with elements, not with a string of markup.
    assert "list.textContent = '';" in CHAT_JS
    assert "'<kbd class=\"shortcuts-kbd\">'" in CHAT_JS
    # A click outside closes it.
    assert "if (e.target === shortcutsModal)" in CHAT_JS


def test_the_command_palette_opens_the_sheet():
    # The palette (⌘K) asks the page for the sheet; the pages without one
    # do nothing.
    assert "command_palette.action_shortcuts" in NAV_JS
    assert "action: 'shortcuts'" in NAV_JS
    assert "new CustomEvent('cl:shortcuts')" in NAV_JS
    assert "window.addEventListener('cl:shortcuts'" in CHAT_JS


def test_the_sheet_says_the_same_things_in_the_new_language():
    assert "if (shortcutsOpen()) renderShortcuts();" in CHAT_JS


# ── the words ──────────────────────────────────────────────────────────────

SHORTCUT_KEYS = ("shortcuts", "shortcuts_title", "shortcuts_close", "shortcuts_hint",
                 "shortcut_new_chat", "shortcut_search", "shortcut_templates",
                 "shortcut_palette", "shortcut_escape", "shortcut_send")


def test_the_words_of_the_sheet_are_written_in_both_languages():
    en, es = _chat_words("en"), _chat_words("es")
    for key in SHORTCUT_KEYS:
        assert en.get(key), f"en: chat.{key}"
        assert es.get(key), f"es: chat.{key}"


def test_the_two_languages_have_the_same_words():
    assert set(_chat_words("en")) == set(_chat_words("es"))


def test_every_word_the_sheet_uses_is_in_the_dictionary():
    used = set(re.findall(r"chat\.(shortcuts?_[a-z_]+)\b", CHAT_JS))
    assert used
    for lang in ("en", "es"):
        words = _chat_words(lang)
        for key in used:
            assert key in words, f"{lang}: chat.{key}"


def test_the_words_of_the_sheet_are_not_empty():
    for lang in ("en", "es"):
        for key in SHORTCUT_KEYS:
            assert _chat_words(lang)[key].strip(), f"{lang}: chat.{key}"


def test_the_command_of_the_palette_is_written_in_both_languages():
    en, es = _shared_words("en"), _shared_words("es")
    assert en["command_palette"].get("action_shortcuts"), "en: command_palette.action_shortcuts"
    assert es["command_palette"].get("action_shortcuts"), "es: command_palette.action_shortcuts"
    assert set(en["command_palette"]) == set(es["command_palette"])


# ── the CSP ────────────────────────────────────────────────────────────────

def test_the_sheet_writes_no_inline_code():
    """The chat is served with a strict policy: no inline script, no inline
    style, no event handler in the source."""
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", CHAT_JS, re.I)
    assert not re.search(r"\son[a-z]+\s*=\s*[\"']", CHAT_JS, re.I)
    assert not re.search(r"\sstyle\s*=\s*[\"']", CHAT_JS, re.I)
    assert not re.search(r"setAttribute\(\s*['\"](?:style|on[a-z]+)['\"]", CHAT_JS, re.I)
    assert not re.search(r"\beval\s*\(|\bnew\s+Function\b|document\.write", CHAT_JS)
    # The page of the sheet neither.
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", CHAT_HTML, re.I)
    assert not re.search(r"\son[a-z]+\s*=\s*[\"']", CHAT_HTML, re.I)
    assert not re.search(r"\sstyle\s*=\s*[\"']", CHAT_HTML, re.I)
    assert "<style" not in CHAT_HTML


def test_the_sheet_asks_the_server_for_nothing_outside_the_app():
    assert not re.search(r"""(?:fetch|EventSource|WebSocket)\s*\(\s*['"`]https?://""", CHAT_JS)
    assert not re.search(r"""\.(?:src|href)\s*=\s*['"`]\s*(?:https?:)?//""", CHAT_JS)


def test_the_styles_of_the_sheet_are_in_the_stylesheet_of_the_page():
    for selector in (".shortcuts-btn", ".shortcuts-modal", ".shortcuts-box", ".shortcuts-head",
                     ".shortcuts-title", ".shortcuts-close", ".shortcuts-list", ".shortcuts-row",
                     ".shortcuts-keys", ".shortcuts-kbd", ".shortcuts-label", ".shortcuts-hint"):
        assert selector in CHAT_CSS, selector

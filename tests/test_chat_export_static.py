"""The two buttons of the chat that write the conversation down: copy it and
export it as Markdown.

One click copies the answer the model wrote (the Markdown, not the HTML the
page shows, so what lands in the clipboard is what the person pastes into a
document). The other writes the whole conversation down as a ``.md`` file:
the title, the day it was had and the turns, in the order they happened.

The buttons live in web/chat.js, their words in web/i18n/chat.{es,en}.json,
and the page is served under a strict CSP: no inline script, no inline style,
nothing from outside the local server. A button that breaks the policy of its
page is a button nobody can press.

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


def _words(lang: str) -> dict:
    return json.loads((WEB / "i18n" / f"chat.{lang}.json").read_text(encoding="utf-8"))["chat"]


# ── the copy button ────────────────────────────────────────────────────────

def test_the_answer_has_a_copy_button():
    # The button says what it copies, so the page can find it again.
    assert 'data-copy="answer"' in CHAT_JS
    assert "copy-btn" in CHAT_JS and "answer-copy" in CHAT_JS
    # It appears when there is something to copy, and it is a real button.
    assert "function showCopy(block)" in CHAT_JS
    assert 'type="button"' in CHAT_JS


def test_the_copy_takes_the_markdown_the_model_wrote():
    # What is copied is the raw answer, not the HTML the page draws: what
    # the person pastes into a document is the answer, not the markup.
    assert "rawAnswer" in CHAT_JS
    assert "answer.rawAnswer" in CHAT_JS
    assert "target.rawAnswer = text" in CHAT_JS


def test_the_copy_says_what_happened():
    assert "function flash(btn, label, cls, back)" in CHAT_JS
    assert "chat.copied" in CHAT_JS and "chat.copy_failed" in CHAT_JS
    # The button goes back to what it does after a moment.
    assert "FLASH_MS" in CHAT_JS


def test_the_copy_falls_back_when_the_clipboard_is_not_there():
    # A WebView without the async clipboard still copies: a hidden field and
    # the old command do the work.
    assert "navigator.clipboard" in CHAT_JS
    assert "execCommand('copy')" in CHAT_JS


def test_the_copy_button_of_a_block_of_code_is_its_own():
    assert 'data-copy="code"' in CHAT_JS
    assert "code-copy" in CHAT_JS


# ── the export button ──────────────────────────────────────────────────────

def test_the_page_has_a_button_to_export_the_conversation():
    assert 'id="export-md"' in CHAT_HTML
    assert "$('export-md')" in CHAT_JS
    assert "function exportThread()" in CHAT_JS


def test_the_export_writes_a_markdown_file():
    assert "function buildThreadMarkdown(" in CHAT_JS
    assert "function exportFilename(" in CHAT_JS
    assert ".md'" in CHAT_JS
    assert "text/markdown" in CHAT_JS
    # A download, not a new tab: the desktop window cannot open tabs.
    assert "URL.createObjectURL" in CHAT_JS
    assert "a.download = filename" in CHAT_JS


def test_the_export_holds_the_title_the_day_and_the_turns():
    assert "'# ' + (title || t('chat.export_untitled'))" in CHAT_JS
    assert "chat.export_date" in CHAT_JS
    assert "chat.export_you" in CHAT_JS and "chat.export_assistant" in CHAT_JS


def test_the_export_takes_the_turns_of_the_conversation():
    # The plan, the notes of the agents and the code session are not turns of
    # the conversation: the file holds what was said.
    assert "m.role === 'user' || m.role === 'assistant'" in CHAT_JS
    assert "function turnsOnScreen()" in CHAT_JS


def test_the_export_says_when_there_is_nothing_to_export():
    assert "chat.export_empty" in CHAT_JS
    assert "chat.export_done" in CHAT_JS


# ── the words ──────────────────────────────────────────────────────────────

EXPORT_KEYS = ("export_md", "export_done", "export_empty", "export_date",
               "export_you", "export_assistant", "export_untitled")
COPY_KEYS = ("copy", "copied", "copy_failed")


def test_the_words_of_the_buttons_are_written_in_both_languages():
    en, es = _words("en"), _words("es")
    for key in EXPORT_KEYS + COPY_KEYS:
        assert en.get(key), f"en: chat.{key}"
        assert es.get(key), f"es: chat.{key}"


def test_the_two_languages_have_the_same_words():
    assert set(_words("en")) == set(_words("es"))


def test_every_word_the_buttons_use_is_in_the_dictionary():
    used = set(re.findall(r"chat\.(export_[a-z_]+|copied|copy_failed|copy)\b", CHAT_JS))
    assert used
    for lang in ("en", "es"):
        words = _words(lang)
        for key in used:
            assert key in words, f"{lang}: chat.{key}"


def test_the_words_of_the_buttons_are_not_empty():
    for lang in ("en", "es"):
        for key in EXPORT_KEYS + COPY_KEYS:
            assert _words(lang)[key].strip(), f"{lang}: chat.{key}"


# ── the CSP ────────────────────────────────────────────────────────────────

def test_the_buttons_write_no_inline_code():
    """The chat is served with a strict policy: no inline script, no inline
    style, no event handler in the source. The buttons are built with
    classes and addEventListener."""
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", CHAT_JS, re.I)
    assert not re.search(r"\son[a-z]+\s*=\s*[\"']", CHAT_JS, re.I)
    assert not re.search(r"\sstyle\s*=\s*[\"']", CHAT_JS, re.I)
    assert not re.search(r"setAttribute\(\s*['\"](?:style|on[a-z]+)['\"]", CHAT_JS, re.I)
    assert not re.search(r"\beval\s*\(|\bnew\s+Function\b|document\.write", CHAT_JS)


def test_the_buttons_ask_the_server_for_nothing_outside_the_app():
    assert not re.search(r"""(?:fetch|EventSource|WebSocket)\s*\(\s*['"`]https?://""", CHAT_JS)
    assert not re.search(r"""\.(?:src|href)\s*=\s*['"`]\s*(?:https?:)?//""", CHAT_JS)


def test_the_download_is_a_blob_and_not_a_page_of_its_own():
    """The file is made in the page (a blob the browser hands to the
    download), so the policy of the page needs nothing extra for it."""
    assert "new Blob(" in CHAT_JS
    assert "URL.revokeObjectURL" in CHAT_JS
    assert not re.search(r"window\.open\(|location\.href\s*=\s*['\"]data:", CHAT_JS)


def test_the_page_of_the_buttons_is_served_with_the_strict_policy():
    from ops_dashboard import routes_chat
    from ops_dashboard.routes_learning import PAGE_CSP

    assert "'unsafe-inline'" not in PAGE_CSP
    assert "script-src 'self'" in PAGE_CSP
    # The page and its script are served by the chat routes.
    assert routes_chat.PAGE_CSP == PAGE_CSP


def test_the_server_strings_are_escaped_before_they_reach_the_page():
    """The title and the snippet of a chat come from the database: they are
    escaped before they are written into the page."""
    assert "function esc(s)" in CHAT_JS
    assert "highlight(thread.title, term)" in CHAT_JS
    assert "highlight(thread.snippet, term)" in CHAT_JS
    # The highlight marks the word that was searched for after the escaping.
    assert "'<mark class=\"hl\">$1</mark>'" in CHAT_JS


def test_the_styles_of_the_buttons_are_in_the_stylesheet_of_the_page():
    assert ".copy-btn" in CHAT_CSS
    assert ".copy-btn.copied" in CHAT_CSS and ".copy-btn.failed" in CHAT_CSS
    assert ".export-btn" in CHAT_CSS
    assert ".msg-actions" in CHAT_CSS

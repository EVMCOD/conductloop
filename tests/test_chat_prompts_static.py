"""The library of prompt templates of the chat.

A person who asks the same thing every week should not write it every week:
four prompts come with the app (the summary of the day, the audit of the code,
the review of the vault notes and the plan of a task) and the ones the person
writes are saved in the browser, never on the server.

The library opens with the button next to the send button, and with the
slash: the palette of the slash (task #301) carries it as one of its
commands. The built-in templates speak the
language of the person: their words live in the dictionary (chat.tpl_*), so
the same prompt is "Resumen del día" in Spanish and "Summary of the day" in
English.

It lives in web/chat.js, its words in web/i18n/chat.{es,en}.json, and the page
is served under a strict CSP: no inline script, no inline style, nothing from
outside the local server. A library that breaks the policy of its page is a
library nobody can open.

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


# ── the selector ───────────────────────────────────────────────────────────

def test_the_composer_has_a_button_for_the_library():
    # The button sits next to the send button and says what it opens.
    assert 'id="templates-btn"' in CHAT_HTML
    assert "$('templates-btn')" in CHAT_JS
    assert 'aria-haspopup="menu"' in CHAT_HTML
    assert 'aria-expanded="false"' in CHAT_HTML
    # The menu it opens is a menu, and it starts closed.
    assert 'id="templates-menu"' in CHAT_HTML
    assert 'role="menu"' in CHAT_HTML
    assert re.search(r'id="templates-menu"[^>]*\bhidden\b', CHAT_HTML, re.S)


def test_the_library_opens_with_the_slash_and_with_the_button():
    # A slash in an empty box: the way the hands that already type it reach
    # it. The slash opens the palette of the commands and of the skills
    # (task #301), and the library is one of the commands of that palette.
    assert "if ($('input').value === '/')" in CHAT_JS
    assert "openTemplates();" in CHAT_JS
    assert "'/templates'" in CHAT_JS
    # And the button, which opens and closes it.
    assert "function openTemplates()" in CHAT_JS
    assert "function closeTemplates()" in CHAT_JS
    assert "if (templatesOpen()) closeTemplates(); else openTemplates();" in CHAT_JS


def test_the_menu_is_a_menu_and_not_a_pile_of_markup():
    # It is drawn with elements and listeners, not with a string of HTML.
    assert "function renderTemplates()" in CHAT_JS
    assert "function templateRow(tpl, custom)" in CHAT_JS
    assert "menu.textContent = '';" in CHAT_JS
    assert "addEventListener('click'" in CHAT_JS


def test_a_template_lands_in_the_box_and_the_cursor_waits_at_its_end():
    # The text goes into the box, it is not sent: the person reads it first.
    assert "function applyTemplate(text)" in CHAT_JS
    assert "box.value = before + text + after;" in CHAT_JS
    assert "box.setSelectionRange(pos, pos);" in CHAT_JS
    assert "closeTemplates();" in CHAT_JS


def test_the_built_in_templates_are_the_ones_the_app_brings():
    assert "var BUILTIN_TEMPLATES = [" in CHAT_JS
    for key in ("chat.tpl_day_summary", "chat.tpl_code_audit",
                "chat.tpl_vault_notes", "chat.tpl_plan_task"):
        assert key in CHAT_JS, key
    # Their words come from the dictionary, so they speak the language of the
    # person; the ones the person wrote keep their own words.
    assert "if (tpl.key) return { title: t(tpl.title), text: t(tpl.text) };" in CHAT_JS


def test_the_templates_the_person_wrote_stay_in_the_browser():
    # They are saved in this browser and nowhere else: the server never sees
    # the prompts of the person.
    assert "var TEMPLATES_STORAGE = 'cl_custom_prompts';" in CHAT_JS
    assert "localStorage.getItem(TEMPLATES_STORAGE)" in CHAT_JS
    assert "localStorage.setItem(TEMPLATES_STORAGE" in CHAT_JS
    assert not re.search(r"fetch\([^)]*template", CHAT_JS, re.I)
    assert "/api/chat/template" not in CHAT_JS


def test_throwing_a_template_away_asks_first():
    # Two clicks, no dialog: the first click arms, the second one throws away.
    assert "function deleteTemplate(id, btn)" in CHAT_JS
    assert "btn.dataset.armed" in CHAT_JS
    assert "chat.templates_delete_confirm" in CHAT_JS


def test_the_box_can_be_saved_as_a_template():
    assert "function showTemplateForm()" in CHAT_JS
    assert "'<input class=\"templates-name\" type=\"text\"" in CHAT_JS
    assert "chat.templates_save_confirm" in CHAT_JS
    assert "chat.templates_name" in CHAT_JS


# ── the words ──────────────────────────────────────────────────────────────

TEMPLATE_KEYS = ("templates", "templates_builtin", "templates_custom", "templates_none",
                 "templates_save", "templates_save_confirm", "templates_cancel",
                 "templates_name", "templates_delete", "templates_delete_confirm")
BUILTIN_KEYS = ("tpl_day_summary", "tpl_day_summary_text", "tpl_code_audit",
                "tpl_code_audit_text", "tpl_vault_notes", "tpl_vault_notes_text",
                "tpl_plan_task", "tpl_plan_task_text")


def test_the_words_of_the_library_are_written_in_both_languages():
    en, es = _words("en"), _words("es")
    for key in TEMPLATE_KEYS + BUILTIN_KEYS:
        assert en.get(key), f"en: chat.{key}"
        assert es.get(key), f"es: chat.{key}"


def test_the_two_languages_have_the_same_words():
    assert set(_words("en")) == set(_words("es"))


def test_every_word_the_library_uses_is_in_the_dictionary():
    used = set(re.findall(r"chat\.(templates?_[a-z_]+|tpl_[a-z_]+)\b", CHAT_JS))
    assert used
    for lang in ("en", "es"):
        words = _words(lang)
        for key in used:
            assert key in words, f"{lang}: chat.{key}"


def test_the_words_of_the_library_are_not_empty():
    for lang in ("en", "es"):
        for key in TEMPLATE_KEYS + BUILTIN_KEYS:
            assert _words(lang)[key].strip(), f"{lang}: chat.{key}"


def test_the_built_in_templates_say_something():
    """A template without text is a button that does nothing."""
    for lang in ("en", "es"):
        words = _words(lang)
        for key in ("tpl_day_summary_text", "tpl_code_audit_text",
                    "tpl_vault_notes_text", "tpl_plan_task_text"):
            assert len(words[key].strip()) > 20, f"{lang}: chat.{key}"


# ── the CSP ────────────────────────────────────────────────────────────────

def test_the_library_writes_no_inline_code():
    """The chat is served with a strict policy: no inline script, no inline
    style, no event handler in the source. The library is built with classes
    and addEventListener."""
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", CHAT_JS, re.I)
    assert not re.search(r"\son[a-z]+\s*=\s*[\"']", CHAT_JS, re.I)
    assert not re.search(r"\sstyle\s*=\s*[\"']", CHAT_JS, re.I)
    assert not re.search(r"setAttribute\(\s*['\"](?:style|on[a-z]+)['\"]", CHAT_JS, re.I)
    assert not re.search(r"\beval\s*\(|\bnew\s+Function\b|document\.write", CHAT_JS)


def test_the_page_of_the_library_has_no_inline_code_either():
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", CHAT_HTML, re.I)
    assert not re.search(r"\son[a-z]+\s*=\s*[\"']", CHAT_HTML, re.I)
    assert not re.search(r"\sstyle\s*=\s*[\"']", CHAT_HTML, re.I)
    assert "<style" not in CHAT_HTML


def test_the_library_asks_the_server_for_nothing_outside_the_app():
    assert not re.search(r"""(?:fetch|EventSource|WebSocket)\s*\(\s*['"`]https?://""", CHAT_JS)
    assert not re.search(r"""\.(?:src|href)\s*=\s*['"`]\s*(?:https?:)?//""", CHAT_JS)


def test_the_page_of_the_library_is_served_with_the_strict_policy():
    from ops_dashboard import routes_chat
    from ops_dashboard.routes_learning import PAGE_CSP

    assert "'unsafe-inline'" not in PAGE_CSP
    assert "script-src 'self'" in PAGE_CSP
    # The page and its script are served by the chat routes.
    assert routes_chat.PAGE_CSP == PAGE_CSP


def test_the_styles_of_the_library_are_in_the_stylesheet_of_the_page():
    for selector in (".templates-btn", ".templates-menu", ".templates-head", ".templates-row",
                     ".templates-item", ".templates-del", ".templates-empty", ".templates-sep",
                     ".templates-save", ".templates-form", ".templates-name", ".templates-actions",
                     ".templates-ok", ".templates-cancel"):
        assert selector in CHAT_CSS, selector
    # The menu floats above the box of the message, where the eyes already are.
    assert ".composer-box" in CHAT_CSS

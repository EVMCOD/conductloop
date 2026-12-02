"""The theme: light, dark or system.

The app has three appearances and the person picks one of them: the
discreet button in the head of the nav and three entries in the ⌘K palette
change the appearance under the finger, without a reload and without losing
the state of the page. The choice is kept in the browser (localStorage,
'cl_theme') and written on <html> as data-theme, which theme.css reads to
swap the tokens of the two palettes.

These checks read the source: they run in CI without a browser. They say
that the three doors exist, that the preference is remembered, that the
words of the switcher are in both languages and that nothing here breaks
the CSP of the page it lives in (no inline script, no inline style).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "ops_dashboard" / "web"
APPEARANCE = (WEB / "appearance.js").read_text(encoding="utf-8")
NAV = (WEB / "app-nav.js").read_text(encoding="utf-8")
CSS = (WEB / "theme.css").read_text(encoding="utf-8")


def _dictionary(lang: str) -> dict:
    return json.loads((WEB / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))


def _rule(selector: str) -> str:
    """The body of the rule that starts with the selector."""
    start = CSS.index(selector)
    opening = CSS.index("{", start)
    return CSS[opening + 1:CSS.index("}", opening)]


def _media_rule(query: str) -> str:
    """The body of the rule inside the media query."""
    start = CSS.index(query)
    opening = CSS.index("{", CSS.index("{", start) + 1)
    return CSS[opening + 1:CSS.index("}", opening)]


# ── the three doors ──────────────────────────────────────────────────────

def test_the_appearance_knows_the_three_doors():
    assert "var CHOICES = ['light', 'dark', 'system'];" in APPEARANCE
    assert "function set(" in APPEARANCE
    assert "function cycle(" in APPEARANCE
    assert "function toggle(" in APPEARANCE


def test_the_choice_is_remembered_in_the_browser():
    assert "var KEY = 'cl_theme';" in APPEARANCE
    assert "localStorage.getItem(KEY)" in APPEARANCE
    assert "localStorage.setItem(KEY, v)" in APPEARANCE


def test_the_choice_is_written_on_the_page():
    assert "document.documentElement" in APPEARANCE
    assert "root.setAttribute('data-theme', choice)" in APPEARANCE


def test_the_choice_of_before_the_three_doors_is_kept():
    # A person who picked light or dark with the old switch keeps it.
    assert "var LEGACY_KEY = 'ops-theme';" in APPEARANCE
    assert "function legacy()" in APPEARANCE
    assert "if (old) remember(choice);" in APPEARANCE


def test_the_classes_of_the_body_stay_in_step():
    # chat.css and the older pages read body.dark / body.light, so the
    # classes have to say the same thing the attribute says.
    assert "body.classList.toggle('dark'" in APPEARANCE
    assert "body.classList.toggle('light'" in APPEARANCE
    assert "body.dark" in (WEB / "chat.css").read_text(encoding="utf-8")


def test_the_system_is_followed_until_a_person_picks():
    assert "prefers-color-scheme: dark" in APPEARANCE
    assert "media.addEventListener('change', systemChanged)" in APPEARANCE
    assert "if (choice !== 'system') return;" in APPEARANCE


# ── the stylesheet ───────────────────────────────────────────────────────

def test_the_stylesheet_has_a_block_for_each_door():
    assert ':root[data-theme="light"]' in CSS
    assert ':root[data-theme="dark"]' in CSS
    assert "@media (prefers-color-scheme: dark)" in CSS


def test_the_light_palette_is_the_one_of_the_light_door():
    light = _rule(':root[data-theme="light"]')
    assert "--cl-bg: #ffffff;" in light
    assert "--cl-ink: #1d1d1f;" in light
    assert "--cl-accent: #7c3aed;" in light


def test_the_dark_palette_is_the_one_of_the_dark_door():
    dark = _rule(':root[data-theme="dark"]')
    assert "--cl-bg: #1e1e1e;" in dark
    assert "--cl-ink: #f5f5f7;" in dark
    assert "--cl-accent: #8b5cf6;" in dark


def test_the_palette_of_the_system_is_the_one_of_the_media_query():
    system = _media_rule("@media (prefers-color-scheme: dark)")
    assert "--cl-bg: #1e1e1e;" in system
    assert "--cl-ink: #f5f5f7;" in system


def test_the_tokens_of_both_palettes_reach_the_root():
    # A page that aliases them on :root (--ink: var(--cl-ink)) resolves
    # the alias there, so the tokens have to be set on :root as well.
    assert ":root:has(> body.dark), body.dark {" in CSS
    assert ":root:not(:has(> body.light)), body:not(.light) {" in CSS
    assert ":root," in CSS


def test_the_door_that_was_chosen_beats_the_system():
    # The block of the system comes first and the door the person chose
    # comes after it: with the same weight, the rule that comes later is
    # the one that counts.
    light = CSS.index(':root[data-theme="light"]')
    dark = CSS.index(':root[data-theme="dark"]')
    system = CSS.index("@media (prefers-color-scheme: dark)")
    assert system < light < dark


# ── the switcher in the nav ──────────────────────────────────────────────

def test_the_nav_has_a_discreet_button_for_the_theme():
    assert "function themeButtonHtml()" in NAV
    assert 'id="theme-switch"' in NAV
    assert "function initTheme()" in NAV
    assert "initTheme();" in NAV


def test_the_button_is_in_the_head_of_the_nav():
    # The head of the nav is the chrome every page of the app window has:
    # the button of the palette is there, so the theme is one click away.
    head = NAV.split("function render(")[1].split("function pinned(")[0]
    assert "cmdkTriggerHtml()" in head
    assert "themeButtonHtml()" in head


def test_the_button_shows_the_door_the_app_is_in():
    assert "function paintThemeButton()" in NAV
    assert "icon('sun')" in NAV
    assert "icon('moon')" in NAV
    assert "icon('appearance')" in NAV


def test_the_button_changes_the_theme_without_a_reload():
    body = NAV.split("function initTheme()")[1].split("function item(")[0]
    assert "addEventListener('click', cycleTheme)" in body
    assert "cycleTheme" in body
    assert "location.reload" not in body


def test_the_icons_of_the_theme_are_in_the_sprite():
    sprite = set(re.findall(r"^\s*\['([a-z]+)', '<", NAV, re.M))
    assert {"sun", "moon", "appearance"} <= sprite


def test_the_styles_of_the_button_are_in_the_shared_stylesheet():
    assert ".activity-bar-theme" in CSS


# ── the palette ──────────────────────────────────────────────────────────

def test_the_palette_has_the_three_doors():
    commands = NAV.split("var CMDK_COMMANDS = [")[1].split("];")[0]
    for choice in ("light", "dark", "system"):
        assert f"action: 'theme:{choice}'" in commands
        assert f"command_palette.action_theme_{choice}" in commands


def test_the_palette_changes_the_theme_without_a_reload():
    body = NAV.split("function cmdkRunSelected()")[1].split("function cmdkGo(")[0]
    assert "item.action.indexOf('theme:')" in body
    assert "setTheme(" in body
    assert "location.reload" not in body


def test_the_palette_does_not_open_a_page_to_change_the_theme():
    for line in NAV.split("var CMDK_COMMANDS = [")[1].split("];")[0].splitlines():
        if "theme:" in line:
            assert "href" not in line, line


# ── the words ────────────────────────────────────────────────────────────

def test_the_words_of_the_switcher_are_in_both_languages():
    for lang in ("en", "es"):
        words = _dictionary(lang)
        for key in ("theme_light", "theme_dark", "theme_system", "theme_title"):
            assert words["common"].get(key), f"{lang}: common.{key}"
        for key in ("action_theme_light", "action_theme_dark", "action_theme_system"):
            assert words["command_palette"].get(key), f"{lang}: command_palette.{key}"


def test_the_two_languages_say_the_same_keys():
    en, es = _dictionary("en"), _dictionary("es")
    assert set(en["command_palette"]) == set(es["command_palette"])
    assert set(en["common"]) == set(es["common"])


def test_every_word_the_switcher_uses_is_in_the_dictionary():
    palette = set(re.findall(r"command_palette\.([a-z_]+)", NAV))
    common = set(re.findall(r"'common\.([a-z_]+)'", NAV))
    assert len(palette) > 15
    assert len(common) >= 4
    for lang in ("en", "es"):
        words = _dictionary(lang)
        for key in palette:
            assert key in words["command_palette"], f"{lang}: command_palette.{key}"
        for key in common:
            assert key in words["common"], f"{lang}: common.{key}"


def test_the_words_of_the_switcher_are_not_empty():
    for lang in ("en", "es"):
        words = _dictionary(lang)
        for key in ("theme_light", "theme_dark", "theme_system", "theme_title"):
            assert words["common"][key].strip(), f"{lang}: common.{key}"


# ── the CSP ──────────────────────────────────────────────────────────────

def test_the_switcher_writes_no_inline_code():
    """The pages of the app window are served with a strict policy on some
    of them and a legacy one on the rest: neither allows an inline script
    or an inline style, so the button is built with classes and
    addEventListener."""
    for source in (APPEARANCE, NAV):
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", source, re.I)
        assert not re.search(r"\son[a-z]+\s*=\s*[\"']", source, re.I)
        assert not re.search(r"\sstyle\s*=\s*[\"']", source, re.I)
        assert not re.search(r"setAttribute\(\s*['\"](?:style|on[a-z]+)['\"]", source, re.I)
        assert not re.search(r"\beval\s*\(|\bnew\s+Function\b|document\.write", source)


def test_the_switcher_asks_the_server_for_nothing():
    assert not re.search(r"""(?:fetch|EventSource|WebSocket)\s*\(\s*['"`]https?://""", APPEARANCE + NAV)
    assert not re.search(r"""url\(\s*['"]?https?://""", CSS)

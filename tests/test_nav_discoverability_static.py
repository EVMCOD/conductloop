"""The nav and the command palette: every main page is one keystroke away.

The app has two doors and they are written in one file (``web/app-nav.js``):
the sidebar every page of the app window carries, and the palette that
opens with ⌘K (Ctrl+K). Both are lists, and a list that forgets an entry is
a page nobody opens: the Mini-CRM (``/leads``), the business workflows
(``/workflows``) and the in-app browser (``/browser``) grew late and were
easy to leave out.

What is checked here:

* every main page of the product — the dashboard, the sessions, the
  learning, the agents, the boardroom, the leads, the workflows, the
  browser, the settings and the setup wizard — is reachable from the nav or
  from the palette, and the three that grew last are in both;
* the two names of the settings page (``/settings`` and ``/setup``) are the
  same door, and the nav knows it;
* every word of the nav and of the palette exists in English and in
  Spanish, with the same keys on both sides, and every command of the
  palette says what it is in the language of the person;
* the pages the nav and the palette open are pages that exist;
* the nav writes no inline code: no inline ``<script>``, no ``style=`` and
  no ``onclick=``, so the strict policy of the server has nothing to allow.

These checks read the source: they run in CI without a browser.

    pytest tests/test_nav_discoverability_static.py -v
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"
NAV = (WEB / "app-nav.js").read_text(encoding="utf-8")
CSS = (WEB / "theme.css").read_text(encoding="utf-8")
LOCALES = ("en", "es")

# The pages a person opens. Every one of them has to be one keystroke away.
MAIN_PATHS = (
    "/",
    "/sessions",
    "/learning",
    "/agents",
    "/boardroom",
    "/leads",
    "/workflows",
    "/browser",
    "/settings",
    "/wizard",
)

# The surfaces that grew last: they are in the nav AND in the palette.
UPGRADED_PATHS = ("/browser", "/leads", "/workflows")

# The word of each of them in the nav (the sidebar entry).
NAV_WORDS = {
    "/browser": "nav.browser",
    "/leads": "nav.leads",
    "/workflows": "nav.workflows",
}

# The word of each of them in the palette (the command that opens it).
PALETTE_WORDS = {
    "/browser": "command_palette.view_browser",
    "/leads": "command_palette.view_leads",
    "/workflows": "command_palette.view_workflows",
}

# The keys of the dictionary the nav and the palette ask for.
KEY_RE = re.compile(r"""['"]((?:sidebar|nav|command_palette)\.[a-z_0-9]+)['"]""")


# ── helpers ────────────────────────────────────────────────────────────────

def _dictionary(lang: str) -> dict:
    return json.loads((I18N / f"{lang}.json").read_text(encoding="utf-8"))


def _word(dictionary: dict, key: str) -> str:
    """The word of a key, the way the translator looks it up."""
    current: object = dictionary
    for part in key.split("."):
        if not isinstance(current, dict) or part not in current:
            return ""
        current = current[part]
    return current if isinstance(current, str) else ""


def _nav_links() -> set[str]:
    """The pages the sidebar links to."""
    block = NAV.split("var SECTIONS = [")[1].split("\n  ];")[0]
    return set(re.findall(r"\['link', '([^']+)'", block))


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


def _palette_links() -> set[str]:
    """The pages the palette opens."""
    return {c["href"].split("?")[0] for c in _commands() if c.get("href")}


def _aliases() -> dict[str, str]:
    """The pages that answer to two names (the nav declares them)."""
    block = NAV.split("var PAGE_ALIASES = {")[1].split("};")[0]
    return dict(re.findall(r"'([^']+)':\s*'([^']+)'", block))


def _pages() -> set[str]:
    """The pages of the web directory."""
    return {p.stem for p in WEB.glob("*.html")}


# ── the doors ──────────────────────────────────────────────────────────────

def test_every_main_page_is_reachable_from_the_nav_or_the_palette():
    """A page that no list names is a page nobody opens."""
    doors = _nav_links() | _palette_links()
    aliases = _aliases()
    missing = []
    for path in MAIN_PATHS:
        # "/settings" and "/setup" are the same page: the alias says which
        # door it is, and that door has to be open.
        target = aliases.get(path, path)
        if target not in doors:
            missing.append(path)
    assert not missing, "no door opens: " + str(missing)


def test_the_pages_that_grew_last_are_in_the_nav_and_in_the_palette():
    """The browser, the leads and the workflows are in both lists."""
    nav = _nav_links()
    palette = _palette_links()
    for path in UPGRADED_PATHS:
        assert path in nav, path + " is not in the nav"
        assert path in palette, path + " is not in the palette"


def test_the_browser_is_a_door_of_the_palette_with_its_own_icon():
    """The browser of the app is one keystroke away: the palette, then Browser."""
    commands = {c.get("href"): c for c in _commands()}
    browser = commands.get("/browser")
    assert browser, "the palette does not open /browser"
    assert browser.get("key") == "command_palette.view_browser"
    assert browser.get("icon") == "globe"
    # The page goes back to the app: the browser stands on its own.
    assert 'href="/"' in (WEB / "browser.html").read_text(encoding="utf-8")


def test_the_settings_page_answers_to_the_two_names_it_has():
    """The nav calls that group "Settings"; the server answers both names."""
    aliases = _aliases()
    assert aliases.get("/settings") == "/setup"
    assert "/setup" in _nav_links(), "the settings page is not in the nav"
    # The entry of the page is the one marked as open, whichever name the
    # person arrived with.
    assert "PAGE_ALIASES[path] || path" in NAV


# ── the words ──────────────────────────────────────────────────────────────

def test_every_word_the_nav_and_the_palette_use_is_in_both_languages():
    """A word that is not in the dictionary is shown as the key itself."""
    keys = set(KEY_RE.findall(NAV))
    assert len(keys) > 40, "the nav uses almost no word: " + str(len(keys))
    for lang in LOCALES:
        dictionary = _dictionary(lang)
        for key in sorted(keys):
            assert _word(dictionary, key), f"{lang}: {key}"


def test_the_two_languages_hold_the_same_words_of_the_palette():
    """A word in one language and not in the other is a word nobody reads."""
    en = _dictionary("en").get("command_palette")
    es = _dictionary("es").get("command_palette")
    assert en and es, "the palette needs its words in both languages"
    assert set(en) == set(es), "the same keys in both languages"


def test_the_three_upgraded_pages_have_their_word_in_both_languages():
    """The label of each page is written in the language of the person."""
    for path, key in sorted(NAV_WORDS.items()):
        assert key in NAV, path + " has no word in the nav"
        for lang in LOCALES:
            assert _word(_dictionary(lang), key), f"{lang}: {key}"
    for path, key in sorted(PALETTE_WORDS.items()):
        assert key in NAV, path + " has no word in the palette"
        for lang in LOCALES:
            assert _word(_dictionary(lang), key), f"{lang}: {key}"


def test_every_command_of_the_palette_says_what_it_is():
    """The line under the label: the key of its word and the English that
    stands until the dictionary has arrived."""
    for command in _commands():
        assert command.get("desc"), command
        assert command.get("descText"), command
        for lang in LOCALES:
            words = _dictionary(lang)["command_palette"]
            name = command["desc"].split(".")[-1]
            assert words.get(name), f"{lang}: {command['desc']}"


def test_the_description_of_a_command_is_written_in_the_language_of_the_dict():
    """The Spanish line is a translation, not the English one copied."""
    en = _dictionary("en")["command_palette"]
    es = _dictionary("es")["command_palette"]
    for command in _commands():
        name = command["desc"].split(".")[-1]
        assert en[name] != es[name], name + " is the same word in both languages"


def test_every_command_of_the_palette_is_complete():
    """A command without a group, a word or a door is a broken row."""
    for command in _commands():
        assert command.get("group") in ("views", "actions"), command
        assert command.get("key", "").startswith("command_palette."), command
        assert command.get("label"), command
        assert command.get("href") or command.get("action"), command


def test_the_icons_of_the_commands_are_in_the_sprite():
    sprite = set(re.findall(r"^\s*\['([a-z]+)', '<", NAV, re.M))
    used = {c["icon"] for c in _commands() if c.get("icon")}
    assert used
    assert used <= sprite, used - sprite


# ── the pages the doors open ───────────────────────────────────────────────

def test_the_pages_the_nav_opens_exist():
    """A link to a page that is not there is a 404 in the browser."""
    pages = _pages()
    for href in sorted(_nav_links()):
        assert href.strip("/").replace("/", "-") in pages, href


def test_the_pages_the_palette_opens_exist():
    """The same for the palette: it points at pages, not at wishes."""
    pages = _pages()
    for href in sorted(_palette_links()):
        path = href.split("?")[0].strip("/")
        if not path:
            continue          # the dashboard itself
        assert path in pages, href


def test_the_aliases_of_the_nav_point_at_a_page_that_exists():
    """An alias that points nowhere is a door with no room behind it."""
    pages = _pages()
    for _name, target in sorted(_aliases().items()):
        assert target.strip("/").replace("/", "-") in pages, target


# ── the CSP ────────────────────────────────────────────────────────────────

def test_the_nav_writes_no_inline_code():
    """No inline script, no inline style, no inline handler: the palette and
    the sidebar are built with classes and addEventListener."""
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", NAV, re.I)
    assert not re.search(r"\son[a-z]+\s*=\s*[\"']", NAV, re.I)
    assert not re.search(r"\sstyle\s*=\s*[\"']", NAV, re.I)
    assert not re.search(r"setAttribute\(\s*['\"](?:style|on[a-z]+)['\"]", NAV, re.I)
    assert not re.search(r"\beval\s*\(|\bnew\s+Function\b|document\.write", NAV)


def test_the_line_of_the_command_is_styled_and_not_written_inline():
    """The description under the label is a class of the shared stylesheet."""
    assert "cmdk-item-desc" in NAV, "the command does not say what it is"
    for selector in (".cmdk-item-text", ".cmdk-item-label", ".cmdk-item-desc"):
        assert selector in CSS, selector


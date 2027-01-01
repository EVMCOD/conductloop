"""The theme of /leads, /workflows, /browser, /agents, /sessions, /learning
and /brain: one palette, two appearances.

The app has three appearances (light, dark and system) and the design system
of /theme.css carries the tokens of each of them. A page that writes a colour
of its own -- a #hex in a background, a white text on a dark fill -- is a
page that reads well in one appearance and badly in the other: white on
white, or an ink too dark to read on a dark surface.

What is checked here:

* the six stylesheets take their colours from the design system: every
  var(--token) they use is a token /theme.css declares, and they carry no
  palette (and no appearance) of their own;
* the braces of the six files are balanced: a missing brace would
  silently drop every rule that comes after it;
* no declaration of the six files hardcodes a colour (a #hex, an rgb(), a
  named colour) outside a var(--token, fallback): a colour that is written
  down belongs to one appearance only;
* the ink of the text, and the ink on a coloured fill, are tokens of the
  design system: they change with the appearance, so a page never shows
  white on white;
* the pages load the design system before their own stylesheet, and their
  stylesheet imports nothing: the tokens have to be there before the page
  asks for them;
* every colour token the six stylesheets use is declared in every
  appearance of /theme.css (light, dark and system): a token that is
  missing in one of them leaves the page with no colour at all.

The checks read the source of the files: they run in CI without a browser.

    pytest tests/test_theme_tokens_static.py -v
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"

# The six pages of the task: their stylesheet and their page.
STYLESHEETS = {
    "leads": WEB / "leads.css",
    "workflows": WEB / "workflows.css",
    "browser": WEB / "browser.css",
    "agents": WEB / "agents.css",
    "sessions": WEB / "sessions.css",
    "learning": WEB / "learning.css",
    "mobile": WEB / "mobile.css",
    "brain": WEB / "brain.css",
}
PAGES = {
    "leads": WEB / "leads.html",
    "workflows": WEB / "workflows.html",
    "browser": WEB / "browser.html",
    "agents": WEB / "agents.html",
    "sessions": WEB / "sessions.html",
    "learning": WEB / "learning.html",
    "mobile": WEB / "mobile.html",
    "brain": WEB / "brain.html",
}
THEME = WEB / "theme.css"

# The colours a stylesheet may write down instead of taking them from the
# design system: a #hex, an rgb()/rgba(), an hsl()/hsla() or one of the
# names a stylesheet usually uses.
HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
FUNC = re.compile(r"\b(?:rgba?|hsla?)\s*\(", re.I)
NAMED = re.compile(
    r"\b(?:white|black|red|green|blue|yellow|orange|purple|pink|brown|gray|grey|"
    r"silver|gold|navy|teal|cyan|magenta|lime|olive|maroon|aqua|fuchsia|indigo|"
    r"violet|salmon|crimson|tan|wheat|snow|ivory|beige|coral|khaki|lavender|"
    r"plum|orchid|azure|turquoise)\b", re.I)

# The words a declaration may use instead of a colour: they mean "no colour
# of its own" and they say the same thing in both appearances.
NEUTRAL = {"transparent", "currentcolor", "inherit", "initial", "unset", "none", "auto"}

# The families of tokens that carry a colour. A token of one of them has to
# be declared in every appearance of the design system: the others (the
# type, the space, the radius) are the same in both.
COLOUR_FAMILIES = (
    "--cl-bg", "--cl-ink", "--cl-border", "--cl-accent", "--cl-on-",
    "--cl-ok", "--cl-warn", "--cl-danger", "--cl-info",
    "--cl-overlay", "--cl-scrim", "--cl-shadow", "--cl-hairline", "--cl-focus",
)

# The fills of the design system: a text on one of them has to be the ink
# of that fill, not a colour of its own.
FILLS = ("var(--cl-accent)", "var(--cl-ok)", "var(--cl-warn)",
         "var(--cl-danger)", "var(--cl-info)")

# The fills that carry no text of their own: the bar of the budget of a
# session is a picture, not a line of text, so it has no ink to declare.
# A coloured fill that is not on this list has to declare the ink of that
# fill.
DECORATIONS = {
    # The bar of the budget of a session, the bar of the trace (task #306) and
    # the bars of the life of the rules (task #308): pictures, not lines of
    # text, so they have no ink to declare.
    "sessions": (".fill", ".fill.warn", ".fill.over", ".trace-bar > i"),
    "learning": (".history-cell", ".history-cell.good", ".history-cell.mixed",
                 ".history-cell.bad"),
}


# -- reading a stylesheet ----------------------------------------------------

def _source(name: str) -> str:
    """The text of a stylesheet."""
    return STYLESHEETS[name].read_text(encoding="utf-8")


def _without_comments(src: str) -> str:
    """The text of a stylesheet without its comments."""
    return re.sub(r"/\*.*?\*/", "", src, flags=re.S)


def _balanced(src: str) -> bool:
    """Are the braces of a text balanced? The strings are skipped: a brace
    inside a sentence is not a brace."""
    depth = 0
    quote = ""
    i = 0
    while i < len(src):
        char = src[i]
        if quote:
            if char == "\\":
                i += 2
                continue
            if char == quote:
                quote = ""
            i += 1
            continue
        if char in "\"'":
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth < 0:
                return False
        i += 1
    return depth == 0 and not quote


def _closing(src: str, start: int) -> int:
    """The index of the brace that closes the one at ``start``."""
    depth = 0
    quote = ""
    i = start
    while i < len(src):
        char = src[i]
        if quote:
            if char == "\\":
                i += 2
                continue
            if char == quote:
                quote = ""
            i += 1
            continue
        if char in "\"'":
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise AssertionError("the braces are not balanced")


def _blocks(src: str) -> list[tuple[str, str]]:
    """The blocks of a stylesheet: their selector (at-rule included) and
    their body."""
    text = _without_comments(src)
    out: list[tuple[str, str]] = []
    start = 0
    i = 0
    while i < len(text):
        char = text[i]
        if char in "\"'":
            quote = char
            i += 1
            while i < len(text) and text[i] != quote:
                i += 2 if text[i] == "\\" else 1
            i += 1
            continue
        if char == "{":
            end = _closing(text, i)
            out.append((" ".join(text[start:i].split()), text[i + 1:end]))
            i = end + 1
            start = i
            continue
        if char == "}":
            i += 1
            start = i
            continue
        i += 1
    return out


def _rules(src: str) -> list[tuple[str, str]]:
    """Every rule of a stylesheet: its selector and its body. The rules of
    a media block are rules of the stylesheet too."""
    out: list[tuple[str, str]] = []
    for selector, body in _blocks(src):
        if selector.startswith("@"):
            out.extend(_rules(body))
        else:
            out.append((selector, body))
    return out


def _split(text: str, sep: str) -> list[str]:
    """Split a text on a separator that is not inside a string."""
    out: list[str] = []
    quote = ""
    current = ""
    for char in text:
        if quote:
            current += char
            if char == quote:
                quote = ""
            continue
        if char in "\"'":
            quote = char
            current += char
            continue
        if char == sep:
            out.append(current)
            current = ""
            continue
        current += char
    out.append(current)
    return out


def _declarations(body: str) -> list[tuple[str, str]]:
    """The declarations of a rule: the property and the value."""
    out: list[tuple[str, str]] = []
    for part in _split(body, ";"):
        name, sep, value = part.partition(":")
        if sep and name.strip() and value.strip():
            out.append((name.strip().lower(), value.strip()))
    return out


def _without_vars(value: str) -> str:
    """The value without the var() groups: what is left is what the
    stylesheet writes down itself."""
    out: list[str] = []
    i = 0
    while i < len(value):
        if value.startswith("var(", i):
            depth = 0
            while i < len(value):
                if value[i] == "(":
                    depth += 1
                elif value[i] == ")":
                    depth -= 1
                    if depth == 0:
                        i += 1
                        break
                i += 1
            continue
        out.append(value[i])
        i += 1
    return "".join(out)


def _used_tokens(name: str) -> set[str]:
    """The tokens a stylesheet asks for."""
    return set(re.findall(r"var\(\s*(--[a-z0-9-]+)", _source(name)))


def _declared_tokens(src: str) -> set[str]:
    """The tokens a text declares."""
    return set(re.findall(r"(--[a-z0-9-]+)\s*:", src))


def _palettes() -> dict[str, str]:
    """The three palettes of the design system: the light one, the dark one
    the person chose and the dark one of the system."""
    out: dict[str, str] = {}
    for selector, body in _blocks(THEME.read_text(encoding="utf-8")):
        key = ""
        if selector.startswith("@") and "prefers-color-scheme: dark" in selector:
            key = "system"
            inside = _blocks(body)
            body = inside[0][1] if inside else ""
        elif 'data-theme="light"' in selector:
            key = "light"
        elif 'data-theme="dark"' in selector:
            key = "dark"
        if key:
            out[key] = body
    return out


# -- the design system --------------------------------------------------------

@pytest.mark.parametrize("name", sorted(STYLESHEETS))
def test_the_stylesheet_takes_its_colours_from_the_design_system(name):
    """Every var(--token) of the stylesheet is a token /theme.css declares:
    a token of its own would be a colour of one appearance only."""
    used = _used_tokens(name)
    assert used, name + ": the stylesheet asks for no token at all"
    known = _declared_tokens(THEME.read_text(encoding="utf-8"))
    unknown = used - known
    assert not unknown, name + ": tokens the design system does not declare: " \
        + ", ".join(sorted(unknown))


@pytest.mark.parametrize("name", sorted(STYLESHEETS))
def test_the_stylesheet_carries_no_palette_of_its_own(name):
    """The page follows the door the person chose (appearance.js writes it
    on the page): a stylesheet that brings its own palette, or that picks
    the appearance by itself, would fight that door."""
    src = _source(name)
    assert "prefers-color-scheme" not in src, \
        name + ": the stylesheet follows the system by itself"
    assert "data-theme" not in src, \
        name + ": the stylesheet reads the door of the page by itself"
    declared = _declared_tokens(src)
    assert not declared, name + ": the stylesheet declares a palette of its own: " \
        + ", ".join(sorted(declared))


def test_every_colour_token_of_the_pages_is_declared_in_every_appearance():
    """A colour token that is missing in one of the appearances leaves the
    page with no colour at all in that one: the text of a light page would
    be the ink of a dark one."""
    palettes = _palettes()
    assert set(palettes) == {"light", "dark", "system"}, sorted(palettes)
    used: set[str] = set()
    for name in sorted(STYLESHEETS):
        used |= _used_tokens(name)
    colours = {token for token in used if token.startswith(COLOUR_FAMILIES)}
    assert colours, "the six stylesheets ask for no colour token at all"
    for token in sorted(colours):
        for appearance in sorted(palettes):
            assert token in _declared_tokens(palettes[appearance]), \
                token + " is missing in the " + appearance + " appearance"


# -- the stylesheets ----------------------------------------------------------

@pytest.mark.parametrize("name", sorted(STYLESHEETS))
def test_the_braces_of_the_stylesheet_are_balanced(name):
    """A missing brace silently drops every rule that comes after it."""
    assert _balanced(_without_comments(_source(name))), \
        name + ": the braces are not balanced"


@pytest.mark.parametrize("name", sorted(STYLESHEETS))
def test_the_stylesheet_does_not_hardcode_a_colour(name):
    """No declaration writes a colour down: a #hex, an rgb() or a named
    colour belongs to one appearance only. The one exception is the
    fallback of a var(--token, fallback), which the browser only reads
    when the token is missing."""
    for selector, body in _rules(_source(name)):
        for prop, value in _declarations(body):
            written = _without_vars(value)
            assert not HEX.search(written), \
                name + ": " + selector + " -> " + prop + ": " + value
            assert not FUNC.search(written), \
                name + ": " + selector + " -> " + prop + ": " + value
            assert not NAMED.search(written), \
                name + ": " + selector + " -> " + prop + ": " + value


@pytest.mark.parametrize("name", sorted(STYLESHEETS))
def test_the_ink_of_the_text_is_a_token_of_the_design_system(name):
    """The colour of the text is a token: it changes with the appearance,
    so the text of the page is never white on white."""
    for selector, body in _rules(_source(name)):
        for prop, value in _declarations(body):
            if prop != "color":
                continue
            assert "var(" in value or value.lower() in NEUTRAL, \
                name + ": " + selector + " -> " + value


@pytest.mark.parametrize("name", sorted(STYLESHEETS))
def test_the_ink_on_a_coloured_fill_is_the_ink_of_that_fill(name):
    """A text on a coloured fill (the accent, the green, the orange, the
    red) takes the ink the design system keeps for it: white on the deep
    fills of the light palette, the dark ink on the bright fills of the
    dark one. A fill with no text of its own (the bar of a budget) has no
    ink to declare."""
    for selector, body in _rules(_source(name)):
        if selector in DECORATIONS.get(name, ()):
            continue
        declarations = dict(_declarations(body))
        background = declarations.get("background", declarations.get("background-color", ""))
        if background not in FILLS:
            continue
        ink = declarations.get("color", "")
        assert ink.startswith("var(--cl-on-"), \
            name + ": " + selector + " -> the ink on " + background + " is " + ink


# -- the pages ----------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(PAGES))
def test_the_page_loads_the_design_system_before_its_own_stylesheet(name):
    """The tokens have to be there before the page asks for them."""
    html = PAGES[name].read_text(encoding="utf-8")
    assert 'href="/theme.css"' in html, name + ": the design system is not linked"
    assert f'href="/{name}.css"' in html, name + ": the stylesheet is not linked"
    assert html.index("/theme.css") < html.index(f"/{name}.css"), \
        name + ": the stylesheet of the page comes before the design system"


@pytest.mark.parametrize("name", sorted(STYLESHEETS))
def test_the_stylesheet_imports_nothing(name):
    """The design system is linked by the page, before the stylesheet of
    the page: an import would put the tokens of the design system in the
    middle of the rules of the page, and the page would ask for a colour
    that is not there yet."""
    assert "@import" not in _source(name), \
        name + ": the stylesheet imports a stylesheet"

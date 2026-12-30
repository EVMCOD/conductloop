"""The narrow screens of /leads, /workflows, /sessions, /agents, /learning
and /brain: the CSS that makes them fit.

A page that only looks right on a wide screen is a page a person on a
phone (or in the narrow pane of a split window) cannot use: the counters
and the pills of the quick filter run off the screen, the search and the
actions of a row fight for the same line, the grid of the cards keeps two
columns where only one fits, and the sheet of the editor of a draft or the
drawer of a workflow opens wider than the screen.

What is checked here:

* the five stylesheets carry a narrow-viewport breakpoint (``max-width:
  768px``) and every ``@media`` block of them is closed;
* the braces of the five files are balanced: a missing brace would silently
  drop every rule that comes after it;
* the counters of the summary bar and the pills of the quick filter wrap
  instead of overflowing, and the search takes a line of its own;
* the rows of the list of /leads and of /agents stack, and the catalog of
  /workflows, the catalog of /sessions and the grids of the pages collapse
  to one column;
* the sheet of /leads and the drawer of /workflows fit inside a small
  screen (``max-width: calc(100vw - 24px)``) and scroll inside themselves;
* the long texts break where they have to, instead of running off the
  screen;
* the styling stays in the external stylesheets: the strict policy of the
  server (``style-src 'self'``) allows no inline style, so none of the
  pages grew a ``style=`` attribute, no script writes one, and the narrow
  rules are not written in the page.

The checks read the source of the five stylesheets, the five pages and the
five scripts. The samples are made up on purpose: no real name, no real
path.

    pytest tests/test_responsive_css_static.py -v
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"

# The five pages of the task: their stylesheet, their page and their script.
STYLESHEETS = {
    "leads": WEB / "leads.css",
    "workflows": WEB / "workflows.css",
    "sessions": WEB / "sessions.css",
    "agents": WEB / "agents.css",
    "learning": WEB / "learning.css",
    "mobile": WEB / "mobile.css",
    "brain": WEB / "brain.css",
}
PAGES = {
    "leads": WEB / "leads.html",
    "workflows": WEB / "workflows.html",
    "sessions": WEB / "sessions.html",
    "agents": WEB / "agents.html",
    "learning": WEB / "learning.html",
    "mobile": WEB / "mobile.html",
    "brain": WEB / "brain.html",
}
SCRIPTS = {
    "leads": WEB / "leads.js",
    "workflows": WEB / "workflows.js",
    "sessions": WEB / "sessions.js",
    "agents": WEB / "agents.js",
    "learning": WEB / "learning.js",
    "mobile": WEB / "mobile.js",
    "brain": WEB / "brain.js",
}

# The width of a narrow screen: the phone of a person, and the narrow pane
# of a split window. The same number in every stylesheet.
NARROW = "768px"

# The width a sheet may take on a narrow screen: the screen minus a
# finger of margin on each side.
FITS_THE_SCREEN = "calc(100vw - 24px)"

# The bar of the counters of each page. On most of them it is the same
# bar of counters; /learning shows its three counters in a row of its own.
SUMMARY = {
    "leads": ".summary-bar",
    "workflows": ".summary-bar",
    "sessions": ".summary-bar",
    "agents": ".summary-bar",
    "learning": ".stats",
    "mobile": ".summary-bar",
    "brain": ".summary-bar",
}

# The search of each page: it is the one control of the filter that needs
# a whole line of its own on a narrow screen.
SEARCH = {
    "leads": ".lead-search",
    "workflows": ".wf-search",
    "sessions": ".session-search",
    "agents": ".agent-search",
    "learning": ".learning-search",
    "mobile": ".mobile-search",
    "brain": ".mem-search",
}

# The texts of each page that must break instead of running off the
# screen: an address, a sentence, a prompt.
BREAKS = {
    "leads": (".lead-meta", ".lead-fit", ".lead-draft", ".stat-label"),
    "workflows": (".wf-live-from", ".wf-live-snippet", ".wf-prompt",
                  ".wf-live-page-title"),
    "sessions": (".session .meta", ".last-error", ".budget-text",
                 ".stat-label"),
    "agents": (".agent-who", ".shift-meta", ".shift-error", ".stat-label"),
    "learning": (".mono", ".feed .excerpt", ".feed .comment"),
    "mobile": (".mob-name", ".mob-meta", ".mob-text", ".stat-label"),
    "brain": (".mem-key", ".mem-value", ".mem-badge", ".stat-label"),
}

# The properties a script may write through the CSSOM. The width of the
# bar of the budget of a session is a number only the server knows: it is
# the one thing a script of these pages writes, and the CSSOM is not an
# inline style (the strict policy of the server allows it).
RUNTIME_WIDTH = {"sessions": {"width"}}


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


def _media(src: str) -> list[tuple[str, str]]:
    """Every ``@media`` block of a stylesheet: its condition and its body."""
    text = _without_comments(src)
    out = []
    for match in re.finditer(r"@media([^{]+)\{", text):
        end = _closing(text, match.end() - 1)
        out.append((" ".join(match.group(1).split()), text[match.end():end]))
    return out


def _without_media(src: str) -> str:
    """The text of a stylesheet without its media blocks: the rules that
    apply to every screen."""
    text = _without_comments(src)
    out = []
    i = 0
    for match in re.finditer(r"@media([^{]+)\{", text):
        out.append(text[i:match.start()])
        i = _closing(text, match.end() - 1) + 1
    out.append(text[i:])
    return "".join(out)


def _rules(body: str) -> list[tuple[str, str]]:
    """The rules of a block: their selector and their declarations."""
    out = []
    i = 0
    while i < len(body):
        brace = body.find("{", i)
        if brace < 0:
            break
        end = _closing(body, brace)
        out.append((" ".join(body[i:brace].split()), body[brace + 1:end]))
        i = end + 1
    return out


def _declarations(body: str, selector: str) -> str:
    """The declarations of a rule, by its selector. A selector that comes
    in a list (``.a,.b{...}``) counts for both of them."""
    for found, declarations in _rules(body):
        parts = [part.strip() for part in found.split(",")]
        if selector in parts:
            return declarations
    return ""


def _merge(base: str, other: str) -> str:
    """The declarations of two rules, the second one winning property by
    property (as a browser does)."""
    out: list[str] = []
    seen: set[str] = set()
    for declarations in (other, base):
        for declaration in declarations.split(";"):
            name, sep, _value = declaration.partition(":")
            if not sep:
                continue
            name = name.strip()
            if name and name not in seen:
                seen.add(name)
                out.append(declaration.strip())
    return ";".join(out)


def _effective(name: str, selector: str) -> str:
    """The declarations that apply to a selector on a narrow screen: the
    rules of the file, then the ones of the narrow media block."""
    src = _source(name)
    decls = _declarations(_without_media(src), selector)
    for condition, body in _media(src):
        if "max-width" in condition and NARROW in condition:
            found = _declarations(body, selector)
            if found:
                decls = _merge(decls, found)
    return decls


def _value(declarations: str, prop: str) -> str:
    """The value of a declaration ("" when the rule does not set it)."""
    for declaration in declarations.split(";"):
        name, sep, value = declaration.partition(":")
        if sep and name.strip() == prop:
            return value.strip()
    return ""


# -- the breakpoint ----------------------------------------------------------

@pytest.mark.parametrize("name", sorted(STYLESHEETS))
def test_the_stylesheet_has_a_narrow_viewport_breakpoint(name):
    """Below 768px the page changes: the counters wrap, the search takes a
    line of its own, the sheets fit the screen. The other way round (a
    ``min-width``) would mean the wide layout on a phone."""
    conditions = [condition for condition, _body in _media(_source(name))]
    assert any(condition.startswith("(max-width") and NARROW in condition
               for condition in conditions), \
        name + ": no (max-width: " + NARROW + ") breakpoint"


@pytest.mark.parametrize("name", sorted(STYLESHEETS))
def test_the_braces_of_the_stylesheet_are_balanced(name):
    """A missing brace silently drops every rule that comes after it."""
    assert _balanced(_source(name)), name + ": the braces are not balanced"


@pytest.mark.parametrize("name", sorted(STYLESHEETS))
def test_every_media_block_of_the_stylesheet_is_closed(name):
    """Every ``@media`` opens and closes, and none of them is empty: a
    rule left outside its block applies to every screen."""
    src = _source(name)
    blocks = _media(src)
    assert blocks, name + ": no media block at all"
    assert src.count("@media") == len(blocks), \
        name + ": a media block is not closed"
    for condition, body in blocks:
        assert body.strip(), name + ": an empty media block (" + condition + ")"


@pytest.mark.parametrize("name", sorted(STYLESHEETS))
def test_the_narrow_block_has_rules_of_its_own(name):
    """The narrow block is not a line with one rule in it: the counters,
    the filter, the search, the rows and the sheets each have their own
    rule there."""
    body = ""
    for condition, block in _media(_source(name)):
        if "max-width" in condition and NARROW in condition:
            body = block
    assert len(_rules(body)) >= 8, \
        name + ": the narrow block has only " + str(len(_rules(body))) + " rules"


def test_the_stylesheets_use_the_same_narrow_breakpoint():
    """One number for the five pages: a screen narrow enough for /leads is
    narrow enough for /learning. The wider breakpoint of the pages with two
    columns (the grid of /sessions and of /learning) is not the narrow one
    and is left alone."""
    conditions = set()
    for name in sorted(STYLESHEETS):
        for condition, _body in _media(_source(name)):
            if "max-width" in condition and NARROW in condition:
                conditions.add(condition)
    assert len(conditions) == 1, conditions


@pytest.mark.parametrize("name", sorted(STYLESHEETS))
def test_the_declarations_of_the_stylesheet_are_well_formed(name):
    """Every declaration says a property and a value: a missing colon
    would drop the rule, and the browser would say nothing about it."""
    src = _source(name)
    bodies = [_without_media(src)] + [body for _condition, body in _media(src)]
    for body in bodies:
        for selector, declarations in _rules(body):
            for declaration in declarations.split(";"):
                if not declaration.strip():
                    continue
                prop, sep, value = declaration.partition(":")
                assert sep and prop.strip() and value.strip(), \
                    name + ": " + selector + " -> " + declaration


# -- the counters and the pills of the filter --------------------------------

@pytest.mark.parametrize("name", sorted(STYLESHEETS))
def test_the_counters_of_the_summary_bar_wrap_instead_of_overflowing(name):
    """The counters are a flex row: on a narrow screen they wrap, and a
    counter may shrink below its own width (``min-width:0``), so the bar
    never asks for more room than the screen has."""
    bar = _effective(name, SUMMARY[name])
    assert "wrap" in _value(bar, "flex-wrap"), bar
    stat = _effective(name, ".stat")
    assert _value(stat, "min-width") == "0", stat
    assert "%" in _value(stat, "flex") or "calc" in _value(stat, "flex"), stat


@pytest.mark.parametrize("name", sorted(STYLESHEETS))
def test_the_pills_of_the_quick_filter_wrap_instead_of_overflowing(name):
    """The pills of the filter are a flex row too: they wrap, and none of
    them is wider than the screen."""
    filters = _effective(name, ".filters")
    assert "wrap" in _value(filters, "flex-wrap"), filters
    pill = _effective(name, ".filter")
    assert _value(pill, "max-width") == "100%", pill


@pytest.mark.parametrize("name", sorted(STYLESHEETS))
def test_the_search_takes_a_line_of_its_own(name):
    """The search is the only control of the filter that needs a whole
    line: on a narrow screen it goes under the pills, at the width of the
    screen, and not pushed to the right by the margin of the wide layout."""
    decls = _effective(name, SEARCH[name])
    assert _value(decls, "width") == "100%", decls
    assert "100%" in _value(decls, "flex"), decls
    assert _value(decls, "min-width") == "0", decls
    assert _value(decls, "margin-left") == "0", decls


# -- the rows of the list and the catalog ------------------------------------

def test_the_rows_of_the_list_of_the_leads_stack():
    """A row of the list has the lead on the left and its actions on the
    right: on a narrow screen the actions go under the lead, where the
    whole width is theirs."""
    lead = _effective("leads", ".lead")
    assert _value(lead, "flex-direction") == "column", lead
    side = _effective("leads", ".lead-side")
    assert _value(side, "max-width") == "100%", side
    actions = _effective("leads", ".lead-actions")
    assert "wrap" in _value(actions, "flex-wrap"), actions
    assert _value(actions, "justify-content") == "flex-start", actions


def test_the_two_columns_of_the_forms_become_one():
    """The forms of /leads have their fields side by side: on a narrow
    screen one goes under the other."""
    decls = _effective("leads", ".two")
    assert _value(decls, "flex-direction") == "column", decls


def test_the_catalog_of_the_workflows_collapses_to_one_column():
    """The catalog is a grid of cards: on a narrow screen it holds one
    card per line, instead of a column too narrow to read."""
    decls = _effective("workflows", ".wf-grid")
    assert _value(decls, "grid-template-columns") == "1fr", decls


def test_the_catalog_of_the_sessions_collapses_to_one_column():
    """The sessions are a grid of cards too: on a narrow screen there is
    one card per line, instead of a column too narrow to read."""
    decls = _effective("sessions", ".sessions")
    assert _value(decls, "grid-template-columns") == "1fr", decls


@pytest.mark.parametrize("name", ("sessions", "learning"))
def test_the_grid_of_the_page_becomes_one_column(name):
    """The page has a column of forms and a column of the list: on a
    narrow screen one goes under the other."""
    decls = _effective(name, ".grid")
    assert _value(decls, "grid-template-columns") == "1fr", decls


def test_the_row_of_an_agent_stacks():
    """A row of the list of /agents has the agent on the left and its
    pills on the right: on a narrow screen the pills go under the agent,
    where the whole width is theirs."""
    agent = _effective("agents", ".agent")
    assert _value(agent, "flex-direction") == "column", agent
    tags = _effective("agents", ".agent-tags")
    assert "wrap" in _value(tags, "flex-wrap"), tags


def test_the_row_of_a_shift_stacks():
    """A row of a shift has the brief on the left and its button on the
    right: on a narrow screen the button goes under the brief."""
    shift = _effective("agents", ".shift")
    assert _value(shift, "flex-direction") == "column", shift
    side = _effective("agents", ".shift-side")
    assert _value(side, "max-width") == "100%", side


def test_the_two_fields_of_the_form_of_an_agent_become_one():
    """The form of a new agent has its role and its model side by side: on
    a narrow screen one goes under the other."""
    decls = _effective("agents", ".two")
    assert _value(decls, "flex-direction") == "column", decls


# -- the sheets --------------------------------------------------------------

def test_the_sheet_of_the_leads_fits_a_small_screen():
    """The sheet of the editor of a draft never opens wider than the
    screen, and it scrolls inside itself when the draft is long."""
    decls = _effective("leads", ".draft-box")
    assert _value(decls, "max-width") == FITS_THE_SCREEN, decls
    assert "vh" in _value(decls, "max-height"), decls
    assert "auto" in _value(decls, "overflow-y"), decls


def test_the_drawer_of_the_workflows_fits_a_small_screen():
    """The drawer of a workflow takes the width of the screen (a little
    less), and it scrolls inside itself."""
    decls = _effective("workflows", ".wf-panel")
    assert _value(decls, "max-width") == FITS_THE_SCREEN, decls
    assert "auto" in _value(decls, "overflow-y"), decls


# -- the texts that must not run off the screen ------------------------------

@pytest.mark.parametrize("name", sorted(BREAKS))
def test_the_long_texts_break_instead_of_running_off_the_screen(name):
    """An address, a sentence or a prompt that is too long for the screen
    breaks on its own lines."""
    for selector in BREAKS[name]:
        decls = _effective(name, selector)
        breaking = _value(decls, "word-break") + _value(decls, "overflow-wrap")
        assert "break" in breaking or "anywhere" in breaking, \
            name + ": " + selector + " does not break"


# -- the policy of the server: the styles live in the stylesheet ------------

@pytest.mark.parametrize("name", sorted(PAGES))
def test_the_page_carries_no_inline_style(name):
    """The strict policy of the server (``style-src 'self'``) allows no
    inline style: the look of the page, narrow screens included, lives in
    the stylesheet."""
    html = PAGES[name].read_text(encoding="utf-8")
    assert not re.search(r"""\sstyle\s*=""", html), name + ": an inline style"
    assert not re.search(r"<style\b", html, re.I), name + ": a block of styles"
    assert f'href="/{name}.css"' in html, name + ": the stylesheet is not linked"


@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_the_script_writes_no_inline_style(name):
    """The script of the page may not write a style of its own either: the
    only thing it may set is the width of the bar of a budget, a number that
    only the server knows."""
    script = SCRIPTS[name].read_text(encoding="utf-8")
    assert not re.search(r"""\sstyle\s*=\s*["']""", script), \
        name + ": an inline style"
    assert not re.search(r"""setAttribute\(\s*["'](?:style|on)""", script, re.I), \
        name + ": an inline style or handler written by the script"
    assert not re.search(r"\.style\s*=", script), \
        name + ": the script writes a style of its own"
    # The properties it writes through the CSSOM: a property set, a
    # property set through the brackets, or a method called on it.
    written = set(re.findall(r"\.style\.([A-Za-z][A-Za-z0-9]*)\s*=", script))
    written |= set(re.findall(
        r"""\.style\[\s*["']([A-Za-z][A-Za-z0-9]*)["']\s*\]\s*=""", script))
    written |= set(re.findall(r"\.style\.([A-Za-z][A-Za-z0-9]*)\s*\(", script))
    allowed = RUNTIME_WIDTH.get(name, set())
    assert written <= allowed, \
        name + ": the script writes a style of its own: " \
        + ", ".join(sorted(written - allowed))


@pytest.mark.parametrize("name", sorted(PAGES))
def test_the_narrow_rules_are_not_written_in_the_page(name):
    """A media query inside the page would be an inline style: the narrow
    rules live in the stylesheet of the page."""
    html = PAGES[name].read_text(encoding="utf-8")
    script = SCRIPTS[name].read_text(encoding="utf-8")
    assert "@media" not in html, name + ": a media query in the page"
    assert "@media" not in script, name + ": a media query in the script"


@pytest.mark.parametrize("name", sorted(STYLESHEETS))
def test_the_stylesheet_loads_nothing_from_outside(name):
    """The policy of the page allows no style from another place: the
    stylesheet loads nothing but what the local server serves."""
    src = _source(name)
    assert not re.search(r"""@import\s+(?:url\()?\s*['"]?(?:https?:)?//""", src, re.I), \
        name + ": an import from outside"
    assert not re.search(r"""url\(\s*['"]?(?:https?:)?//""", src, re.I), \
        name + ": a resource from outside"


@pytest.mark.parametrize("name", sorted(PAGES))
def test_the_page_says_it_fits_the_screen(name):
    """Without the viewport tag a phone shows the wide page scaled down:
    the narrow rules of the stylesheet would never apply."""
    html = PAGES[name].read_text(encoding="utf-8")
    tag = re.search(r"""<meta[^>]+name=["']viewport["'][^>]*>""", html, re.I)
    assert tag, name + ": no viewport tag"
    content = re.search(r"""content=["']([^"']+)["']""", tag.group(0), re.I)
    assert content, name + ": the viewport tag says nothing"
    assert "width=device-width" in content.group(1), \
        name + ": the viewport tag does not say device-width"


def test_the_pages_are_served_with_the_strict_policy():
    """The pages are served with the policy that allows no inline style:
    that is why the narrow rules live in a stylesheet."""
    from ops_dashboard.routes_agents import PAGE_CSP as AGENTS_CSP
    from ops_dashboard.routes_leads import PAGE_CSP as LEADS_CSP
    from ops_dashboard.routes_learning import PAGE_CSP as LEARNING_CSP
    from ops_dashboard.routes_mobile import PAGE_CSP as MOBILE_CSP
    from ops_dashboard.routes_sessions import PAGE_CSP as SESSIONS_CSP
    from ops_dashboard.routes_workflows import PAGE_CSP as WORKFLOWS_CSP

    policies = {
        "agents": AGENTS_CSP,
        "leads": LEADS_CSP,
        "learning": LEARNING_CSP,
        "sessions": SESSIONS_CSP,
        "workflows": WORKFLOWS_CSP,
        "mobile": MOBILE_CSP,
    }
    for name, policy in policies.items():
        assert "style-src 'self'" in policy, \
            name + ": the policy does not keep the styles in the stylesheet"
        assert "'unsafe-inline'" not in policy, \
            name + ": the policy allows an inline style"

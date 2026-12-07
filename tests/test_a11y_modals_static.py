"""The sheets of /leads and /workflows: the keyboard and the screen reader.

Two pages of the app put a sheet over the page: the editor of a draft of a
lead (``/leads``) and the drawer of a workflow (``/workflows``). A sheet
that only the mouse can use is a sheet half the people cannot use, and a
sheet a screen reader does not know is a sheet that is read as a part of
the page behind it.

What is checked here:

* every sheet of the two pages is a dialog for the screen reader
  (``role="dialog"`` and ``aria-modal="true"``) and says what it is
  (``aria-labelledby`` or ``aria-label``);
* the name of the dialog points at something that is really in the page;
* the sheets start closed, so nothing is announced before it opens;
* Escape closes the sheet that is open, and a click on the dark space
  around it closes it too;
* the focus goes into the sheet when it opens and comes back to the button
  that opened it when it closes, and Tab never leaves the sheet;
* the buttons of a sheet have a name a screen reader can read out;
* the two pages and their two scripts ship no inline code: the strict
  policy of the server (``script-src 'self'``, ``style-src 'self'``)
  allows none of it.

The checks above read the source. The last one runs the Escape key of
each page in node, against a page that is only a dictionary of elements:
the sheet has to close, and a key that is not Escape has to leave it
alone.

The samples are made up on purpose: no real name, no real path.

    pytest tests/test_a11y_modals_static.py -v
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"

# The two pages with a sheet over them, and the script of each one.
PAGES = {
    "leads": WEB / "leads.html",
    "workflows": WEB / "workflows.html",
}
SCRIPTS = {
    "leads": WEB / "leads.js",
    "workflows": WEB / "workflows.js",
}

# The functions of the two scripts that open and close the sheet.
OPENERS = {"leads": "openDraftEditor", "workflows": "openDrawer"}
CLOSERS = {"leads": "closeDraftEditor", "workflows": "closeDrawer"}

# The words of a sheet: an element with one of them in its name is a modal
# (a drawer, a sheet, a scrim...) and has to be a dialog for the screen
# reader.
MODAL_WORDS = ("modal", "dialog", "drawer", "sheet", "scrim", "overlay", "lightbox")

# A button whose text is only a sign (a cross) has no name of its own: it
# needs an aria-label (or the data-i18n-label that becomes one).
SYMBOL_ONLY = re.compile(r"^[^\w]+$", re.UNICODE)

NODE = shutil.which("node")


# -- reading the source ------------------------------------------------------

class _Node:
    """One element of a page: its attributes and its text."""

    def __init__(self, tag: str, attrs: dict[str, str]) -> None:
        self.tag = tag
        self.attrs = attrs
        self.children: list[_Node] = []
        self.parts: list[str] = []
        self.parent: _Node | None = None

    def get(self, name: str, default: str = "") -> str:
        return self.attrs.get(name, default)

    def has(self, name: str) -> bool:
        return name in self.attrs

    @property
    def text(self) -> str:
        return "".join(self.parts).strip()

    def walk(self):
        for child in self.children:
            yield child
            yield from child.walk()


_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input",
         "link", "meta", "param", "source", "track", "wbr"}


class _Tree(HTMLParser):
    """The elements of a page, as a tree (the sheets are nested)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("root", {})
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, {k.lower(): (v or "") for k, v in attrs})
        node.parent = self.stack[-1]
        self.stack[-1].children.append(node)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        node = _Node(tag, {k.lower(): (v or "") for k, v in attrs})
        node.parent = self.stack[-1]
        self.stack[-1].children.append(node)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        self.stack[-1].parts.append(data)


def _parse(path: Path) -> _Tree:
    tree = _Tree()
    tree.feed(path.read_text(encoding="utf-8"))
    tree.close()
    return tree


def _elements(path: Path) -> list[_Node]:
    return list(_parse(path).root.walk())


def _where(node: _Node) -> str:
    """A short name for an element, for the messages of the tests."""
    return node.get("id") or (node.get("class") or node.tag)


def _is_sheet(node: _Node) -> bool:
    """Is this element a sheet (a modal, a drawer, a scrim...)? The name
    of the element says it: the class or the id of the thing. The name of
    the sheet ends with the word (``draft-modal``, ``wf-drawer``): the
    title of a sheet is not a sheet."""
    for name in (node.get("class"), node.get("id")):
        for token in name.lower().replace("_", "-").split():
            for word in MODAL_WORDS:
                if token == word or token.endswith("-" + word):
                    return True
    return False


def _dialogs(node: _Node) -> list[_Node]:
    """The dialogs of an element: itself and the ones inside it."""
    found = [node] if node.get("role") == "dialog" else []
    return found + [child for child in node.walk() if child.get("role") == "dialog"]


def _balanced(src: str, start: int) -> int | None:
    """The index after the brace that closes the one at ``start``.

    The strings are skipped: a brace inside a sentence is not a brace.
    """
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
        if char in "\"'`":
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None


def _function(src: str, name: str) -> str:
    """The source of one function of a script, braces balanced."""
    match = re.search(r"(?:async\s+)?function\s+" + re.escape(name) + r"\s*\(", src)
    assert match, name + ": the function is not there"
    start = src.index("{", match.end())
    end = _balanced(src, start)
    assert end, name + ": the braces are not balanced"
    return src[match.start():end]


def _listeners(src: str, event: str) -> list[str]:
    """Every listener of an event, with the line it is written on.

    The line matters: the listener of the click on the backdrop is written
    with the element it belongs to, and a test wants to see it.
    """
    out: list[str] = []
    for match in re.finditer(r"addEventListener\(\s*['\"]" + event + r"['\"]", src):
        start = src.index("{", match.end())
        end = _balanced(src, start)
        if end is None:
            continue
        line = src.rfind("\n", 0, match.start()) + 1
        out.append(src[line:end])
    return out


def _document_listeners(src: str, event: str) -> list[str]:
    """The listeners of an event that the page itself listens to.

    A listener of an element of the page (the field of the search) is
    not one of them: it only sees the keys of its own element.
    """
    out: list[str] = []
    for handler in _listeners(src, event):
        registration = handler[:handler.index("addEventListener")]
        if registration.strip().rstrip(".").endswith("document"):
            out.append(handler)
    return out


def _script(name: str) -> str:
    return SCRIPTS[name].read_text(encoding="utf-8")


# -- the sheets are dialogs for the screen reader -----------------------------

def test_every_dialog_of_the_two_pages_is_a_modal_dialog_with_a_name():
    """A dialog says what it is (``role`` and ``aria-modal``) and what it
    is called (``aria-labelledby`` or ``aria-label``). Without the name a
    screen reader reads "dialog" and nothing else."""
    for name, page in PAGES.items():
        dialogs = [el for el in _elements(page) if el.get("role") == "dialog"]
        assert dialogs, name + ": the page has no dialog at all"
        for dialog in dialogs:
            where = _where(dialog)
            assert dialog.get("aria-modal") == "true", f"{name}: {where} is not a modal dialog"
            assert dialog.get("aria-labelledby") or dialog.get("aria-label"), \
                f"{name}: {where} has no name"


def test_the_name_of_a_dialog_points_at_something_that_is_there():
    """``aria-labelledby`` names an element of the page: a name that
    points at nothing is a dialog with no name."""
    for name, page in PAGES.items():
        ids = {el.get("id") for el in _elements(page) if el.get("id")}
        for dialog in [el for el in _elements(page) if el.get("role") == "dialog"]:
            for attribute in ("aria-labelledby", "aria-describedby"):
                reference = dialog.get(attribute)
                if not reference:
                    continue
                for token in reference.split():
                    assert token in ids, \
                        f"{name}: {attribute} of {_where(dialog)} points at {token}, which is not in the page"


def test_every_sheet_of_the_two_pages_carries_a_dialog():
    """Every sheet (the modal of /leads, the drawer of /workflows) is a
    dialog: either it is one, or it holds one."""
    for name, page in PAGES.items():
        sheets = [el for el in _elements(page) if _is_sheet(el)]
        assert sheets, name + ": no sheet found in the page"
        for sheet in sheets:
            dialogs = _dialogs(sheet)
            assert dialogs, f"{name}: {_where(sheet)} holds no dialog"
            for dialog in dialogs:
                assert dialog.get("aria-modal") == "true", \
                    f"{name}: {_where(dialog)} is not a modal dialog"
                assert dialog.get("aria-labelledby") or dialog.get("aria-label"), \
                    f"{name}: {_where(dialog)} has no name"


def test_the_sheets_start_closed():
    """A sheet that is open in the markup is a sheet that a screen reader
    reads before anybody opened it."""
    for name, page in PAGES.items():
        for sheet in [el for el in _elements(page) if _is_sheet(el)]:
            assert sheet.has("hidden"), f"{name}: {_where(sheet)} starts open"


def test_every_button_of_a_sheet_has_a_name():
    """A button with only a sign on it (a cross) has no name of its own:
    it needs an aria-label, or the data-i18n-label that becomes one."""
    for name, page in PAGES.items():
        for sheet in [el for el in _elements(page) if _is_sheet(el)]:
            for button in sheet.walk():
                if button.tag != "button":
                    continue
                label = button.get("aria-label") or button.get("data-i18n-label")
                assert label or button.text, f"{name}: {_where(button)} has no name"
                if not label:
                    assert not SYMBOL_ONLY.match(button.text), \
                        f"{name}: {_where(button)} shows only a sign and has no name"


# -- the keyboard ------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(PAGES))
def test_escape_closes_the_sheet(name):
    """Escape is the way out for the people who type: the key closes the
    sheet that is open."""
    script = _script(name)
    closer = _function(script, CLOSERS[name])
    assert "hidden = true" in closer, f"{name}: the sheet is not closed"
    escapes = [h for h in _document_listeners(script, "keydown") if "Escape" in h]
    assert escapes, name + ": no listener for the Escape key"
    assert any(CLOSERS[name] in h for h in escapes), \
        name + ": the Escape key does not close the sheet"


@pytest.mark.parametrize("name", sorted(PAGES))
def test_escape_only_closes_a_sheet_that_is_open(name):
    """The Escape key belongs to the sheet that is open: with no sheet
    open, the key does nothing (and it is not swallowed either)."""
    script = _script(name)
    escapes = [h for h in _document_listeners(script, "keydown") if "Escape" in h]
    assert escapes, name + ": no listener for the Escape key"
    for handler in escapes:
        assert "hidden" in handler, \
            name + ": the Escape key closes the sheet even when it is closed"


@pytest.mark.parametrize("name", sorted(PAGES))
def test_a_click_outside_the_sheet_closes_it(name):
    """The dark space around the sheet is a way out too: a click there
    closes it, and a click inside it does not."""
    script = _script(name)
    clicks = [h for h in _listeners(script, "click") if CLOSERS[name] in h]
    assert clicks, name + ": no click closes the sheet"
    assert any(("target" in h or "backdrop" in h) for h in clicks), \
        name + ": the sheet closes with a click anywhere inside it"


@pytest.mark.parametrize("name", sorted(PAGES))
def test_the_focus_goes_into_the_sheet_when_it_opens(name):
    """The sheet opens with the focus inside it: the person does not have
    to hunt for the field to write in."""
    script = _script(name)
    opener = _function(script, OPENERS[name])
    assert "hidden = false" in opener, f"{name}: the sheet is not opened"
    assert ".focus()" in opener, f"{name}: the focus does not go into the sheet"


@pytest.mark.parametrize("name", sorted(PAGES))
def test_the_focus_comes_back_when_the_sheet_closes(name):
    """The sheet remembers the button that opened it and gives the focus
    back to it: the keyboard does not fall back to the top of the page."""
    script = _script(name)
    opener = _function(script, OPENERS[name])
    assert re.search(r"function\s+" + re.escape(OPENERS[name]) + r"\s*\([^)]*,", opener), \
        name + ": the sheet does not remember what opened it"
    closer = _function(script, CLOSERS[name])
    assert ".focus()" in closer, f"{name}: the focus does not come back"


@pytest.mark.parametrize("name", sorted(PAGES))
def test_the_keyboard_cannot_leave_the_sheet(name):
    """Tab walks inside the sheet and comes back to its first control:
    the person never writes in the page behind the sheet."""
    script = _script(name)
    tabs = [h for h in _document_listeners(script, "keydown") if "Tab" in h]
    assert tabs, name + ": no listener for the Tab key"
    assert any("preventDefault" in h and "focus" in h for h in tabs), \
        name + ": the keyboard walks out of the sheet"


@pytest.mark.parametrize("name", sorted(PAGES))
def test_the_search_field_leaves_the_escape_key_to_the_sheet(name):
    """The field of the search empties itself with Escape, but not while
    a sheet is open: the key then belongs to the sheet."""
    script = _script(name)
    field = re.search(r"getElementById\(['\"][^'\"]*search[^'\"]*['\"]\)\s*"
                      r"\.addEventListener\(\s*['\"]keydown['\"]", script, re.I)
    assert field, name + ": the search field does not answer the keyboard"
    start = script.index(field.group(0))
    end = _balanced(script, script.index("{", start + len(field.group(0))))
    body = script[start:end]
    assert "hidden" in body, name + ": the search field takes the Escape key from the sheet"


# -- the policy of the server: no inline code --------------------------------

class _Scan(HTMLParser):
    """What a strict page may not carry: an inline script, an inline style
    or an event handler."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.inline_scripts = 0
        self.style_attrs = 0
        self.handlers: list[str] = []
        self.javascript_urls = 0

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "script" and "src" not in a:
            self.inline_scripts += 1
        for key, value in a.items():
            if key.startswith("on"):
                self.handlers.append(key)
            elif key == "style":
                self.style_attrs += 1
            if value.strip().lower().startswith("javascript:"):
                self.javascript_urls += 1


@pytest.mark.parametrize("name", sorted(PAGES))
def test_the_pages_ship_no_inline_code(name):
    """The strict policy of the server (``script-src 'self'``,
    ``style-src 'self'``) allows none of it: the script of the page is a
    file of its own and the styles live in the stylesheet."""
    scanner = _Scan()
    scanner.feed(PAGES[name].read_text(encoding="utf-8"))
    assert scanner.inline_scripts == 0, f"{name}: an inline script"
    assert scanner.style_attrs == 0, f"{name}: an inline style"
    assert scanner.handlers == [], f"{name}: an event handler"
    assert scanner.javascript_urls == 0, f"{name}: a javascript: URL"


@pytest.mark.parametrize("name", sorted(PAGES))
def test_the_scripts_ship_no_inline_code(name):
    """The script must not write an inline style, an inline handler or a
    javascript: URL either."""
    script = _script(name)
    assert not re.search(r"""\sstyle\s*=\s*["']""", script), f"{name}: an inline style"
    assert not re.search(r"""setAttribute\(\s*["'](?:style|on)""", script, re.I), \
        f"{name}: an inline style or handler written by the script"
    assert not re.search(r"\.style\b\s*(?:\.|\[|=)", script), \
        f"{name}: the script writes a style of its own"
    assert not re.search(r"""\bon[a-z]{3,}\s*=\s*["']""", script), f"{name}: an event handler"
    assert not re.search(r"javascript:", script, re.I), f"{name}: a javascript: URL"
    assert not re.search(r"<script\b", script, re.I), f"{name}: a script written by the script"
    assert "eval(" not in script, f"{name}: eval"


def test_the_two_pages_are_served_with_the_strict_policy():
    """The pages are served with the policy that allows no inline code:
    that is why they may not have any."""
    from ops_dashboard import routes_leads, routes_workflows
    from ops_dashboard.routes_learning import PAGE_CSP

    assert "'unsafe-inline'" not in PAGE_CSP
    assert "script-src 'self'" in PAGE_CSP
    assert "style-src 'self'" in PAGE_CSP
    for module, page in ((routes_leads, "leads.html"), (routes_workflows, "workflows.html")):
        source = Path(module.__file__).read_text(encoding="utf-8")
        assert page in source, page + ": the page is not served"
        assert "PAGE_CSP" in source, page + ": the page is not served with the strict policy"


# -- the sheets, run in a browser ---------------------------------------------
# The checks above read the source. These run the Escape key of each page
# in node, against a page that is only a dictionary of elements: the sheet
# has to close, and a key that is not Escape has to leave it alone.

HARNESS = """
const els = {
  '%(sheet)s': {hidden: false},
  '%(extra)s': {hidden: true}
};
global.document = {
  getElementById: function (id) { return els[id] || null; },
  activeElement: null
};
%(globals)s
%(functions)s
const handler = function (ev) %(block)s;
let prevented = 0;
const key = function (name) {
  handler({key: name, preventDefault: function () { prevented += 1; }});
};
const out = {};
// The sheet is open: the key closes it.
key('Escape');
out.open = {hidden: els['%(sheet)s'].hidden, prevented: prevented};
// The sheet is closed: the key does nothing.
els['%(sheet)s'].hidden = true;
prevented = 0;
key('Escape');
out.closed = {hidden: els['%(sheet)s'].hidden, prevented: prevented};
// A key that is not Escape leaves the sheet alone.
els['%(sheet)s'].hidden = false;
prevented = 0;
key('Enter');
out.other = {hidden: els['%(sheet)s'].hidden, prevented: prevented};
console.log(JSON.stringify(out));
"""

# The elements, the variables and the functions each page needs to run its
# Escape key.
RUNTIME = {
    "leads": {
        "sheet": "draft-modal",
        "extra": "draft-modal-body",
        "globals": "let draftLeadId = null;\nlet draftReturnFocus = null;",
        "functions": ("draftModal", "closeDraftEditor"),
    },
    "workflows": {
        "sheet": "wf-drawer",
        "extra": "wf-live",
        "globals": "let current = null;\nlet liveState = null;\nlet drawerReturnFocus = null;",
        "functions": ("closeDrawer",),
    },
}


def _escape_handler(script: str) -> str:
    """The body of the listener of the Escape key of a script."""
    for handler in _document_listeners(script, "keydown"):
        if "Escape" in handler:
            start = handler.index("{", handler.index("=>"))
            return handler[start:handler.rindex("}") + 1]
    raise AssertionError("no listener for the Escape key")


def _run_escape(name: str) -> dict:
    """The Escape key of a page, run in node against a page of elements."""
    script = _script(name)
    runtime = RUNTIME[name]
    functions = "\n".join(_function(script, function) for function in runtime["functions"])
    code = HARNESS % {
        "sheet": runtime["sheet"],
        "extra": runtime["extra"],
        "globals": runtime["globals"],
        "functions": functions,
        "block": _escape_handler(script),
    }
    done = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("name", sorted(PAGES))
def test_the_escape_key_closes_the_sheet_in_the_browser(name):
    """The key closes the sheet that is open, does nothing when there is
    none, and leaves the sheet alone for any other key."""
    out = _run_escape(name)
    assert out["open"] == {"hidden": True, "prevented": 1}, out["open"]
    assert out["closed"] == {"hidden": True, "prevented": 0}, out["closed"]
    assert out["other"] == {"hidden": False, "prevented": 0}, out["other"]


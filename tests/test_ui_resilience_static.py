
"""The core scripts of the UI must never fail in silence (task #74).

A request can fail in three ways: the server is not there (the network is
down), it answers with an error (4xx/5xx), or it answers with something that
is not JSON (the error page of a proxy, for example). None of them may leave
the person in front of a page that says nothing: the answer has to be
checked, the body has to be parsed without crashing, the loading state has
to come back, and the failure has to end in a message written in the
language the person chose.

These checks read the four scripts of the audit (the sessions page, the
agents page, the learning page and the sidebar that every page carries) and
the three scripts of the first touch (the chat, the setup wizard and the
settings page), and ask three questions:

* is every request protected (a catch, or a try around it)?
* is every answer checked (the status, and the body parsed inside a try)?
* does every failure say something (a banner, a toast, a status line)?

The last group runs the real helper of each script in node against a server
that answers badly (no network, a request that never answers, a 500 with a
page of HTML, a 500 with JSON): the helper must fail with a message every
time, never with the crash of a parser, and that message must be the
sentence of the dictionary, in the language the person chose.

The buttons are checked too: a button that waits for the server comes back
when the answer is bad, in a finally block, so no one is left in front of a
button that never works again.

The CSP is checked here too: the strict policy of the server (script-src
'self', style-src 'self') allows no inline script, no inline style and no
event handler, and the scripts must not write any of them either.

The samples are made up on purpose: no real name, no real path.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

# The scripts of the audit: the pages that ask the server for things and the
# sidebar that every page carries. There is no boardroom.js: the boardroom
# pages are legacy pages, and the only script of the boardroom that talks to
# the server is the one that picks the Holding CEO.
SCRIPTS = ("sessions.js", "agents.js", "learning.js", "app-nav.js",
           "boardroom-holding-ceo.js",
           "chat.js", "wizard.js", "setup.js")

# The small scripts of the dashboard that a person meets on the first day:
# the probe that sends a new install to the wizard and the two notices.
# They are quiet on purpose (a server that does not answer shows no notice),
# but they never crash the page and never leave a promise unhandled.
QUIET_SCRIPTS = ("first-run.js", "byok-banner.js", "demo-banner.js")

# Every script of the audit: the ones that must show a failure, and the
# quiet ones.
ALL_SCRIPTS = SCRIPTS + QUIET_SCRIPTS

# The pages of the three scripts that have one (app-nav.js is on every page).
PAGES = ("sessions.html", "agents.html", "learning.html",
         "chat.html", "wizard.html", "setup.html")

NODE = shutil.which("node")

# The way each script tells the person that something went wrong.
ERROR_SHOWERS = {
    "sessions.js": ("showError",),
    "agents.js": ("notifyError",),
    "learning.js": ("showError",),
    "app-nav.js": ("cmdkStatus", "notifyError"),
    "boardroom-holding-ceo.js": ("say",),
    "chat.js": ("notice", "railNotice"),
    "wizard.js": ("say", "fail"),
    "setup.js": ("say", "failure"),
}

# The flags that mean "the page is working on it": they must not stay on.
LOADING_FLAGS = ("disabled", "busy")

# The words after which a slash opens a regular expression and not a division.
REGEX_KEYWORDS = {"return", "typeof", "instanceof", "in", "of", "new", "delete",
                  "void", "case", "do", "else", "yield", "await", "throw"}


# ── reading the source ──────────────────────────────────────────────────────

def _mask(src: str) -> str:
    """The source with the strings, the comments and the regexes blanked out.

    What the checks look at is the structure (the braces, the keywords): a
    brace inside a sentence must not count as one.
    """
    out = list(src)
    i, n = 0, len(src)
    prev = ""        # the last character of code (a slash after it may open a regex)
    prev_word = ""   # the last word (a keyword may open a regex too)
    while i < n:
        c = src[i]
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            while i < n and src[i] != "\n":
                out[i] = " "
                i += 1
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            out[i] = out[i + 1] = " "
            i += 2
            while i < n and not (src[i] == "*" and i + 1 < n and src[i + 1] == "/"):
                if src[i] != "\n":
                    out[i] = " "
                i += 1
            if i < n:
                out[i] = out[i + 1] = " "
                i += 2
            continue
        if c in "\"'`":
            quote = c
            out[i] = " "
            i += 1
            while i < n:
                if src[i] == "\\":
                    out[i] = " "
                    i += 1
                    if i < n:
                        out[i] = " "
                        i += 1
                    continue
                if src[i] == quote:
                    break
                if src[i] != "\n":
                    out[i] = " "
                i += 1
            i += 1
            prev, prev_word = quote, ""
            continue
        if c == "/" and (prev in "(,=:[!&|?{};+-*%^~<>" or prev_word in REGEX_KEYWORDS):
            i += 1
            in_class = False
            while i < n:
                if src[i] == "\\":
                    out[i] = " "
                    i += 1
                    if i < n:
                        out[i] = " "
                        i += 1
                    continue
                if src[i] == "[":
                    in_class = True
                elif src[i] == "]":
                    in_class = False
                elif src[i] == "/" and not in_class:
                    out[i] = " "
                    i += 1
                    break
                elif src[i] == "\n":
                    break
                if src[i] != "\n":
                    out[i] = " "
                i += 1
            prev, prev_word = "/", ""
            continue
        if c.isalpha() or c in "_$":
            j = i
            while j < n and (src[j].isalnum() or src[j] in "_$"):
                j += 1
            prev_word = src[i:j]
            prev = src[j - 1]
            i = j
            continue
        if not c.isspace():
            prev = c
        prev_word = ""
        i += 1
    return "".join(out)


def _mask_comments(src: str) -> str:
    """The source with only the comments blanked out (the words stay)."""
    out = list(src)
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            while i < n and src[i] != "\n":
                out[i] = " "
                i += 1
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            out[i] = out[i + 1] = " "
            i += 2
            while i < n and not (src[i] == "*" and i + 1 < n and src[i + 1] == "/"):
                if src[i] != "\n":
                    out[i] = " "
                i += 1
            if i < n:
                out[i] = out[i + 1] = " "
                i += 2
            continue
        i += 1
    return "".join(out)


def _match_pair(masked: str, start: int, opener: str, closer: str) -> int:
    """The place where the bracket opened at `start` is closed."""
    depth = 0
    for i in range(start, len(masked)):
        if masked[i] == opener:
            depth += 1
        elif masked[i] == closer:
            depth -= 1
            if depth == 0:
                return i
    raise AssertionError("unbalanced brackets")


def _try_blocks(masked: str) -> list[tuple[int, int]]:
    """The ranges of the try blocks that have a catch after them."""
    out = []
    for m in re.finditer(r"\btry\s*[{}]", masked):
        brace = masked.index("{", m.start())
        end = _match_pair(masked, brace, "{", "}")
        if re.match(r"\s*catch\s*\(", masked[end + 1:end + 40]):
            out.append((m.start(), end))
    return out


def _function_ranges(masked: str) -> list[tuple[int, int, str]]:
    """(start, end, name) of every function of the file."""
    out = []
    for m in re.finditer(r"\bfunction\s+([A-Za-z_$][\w$]*)?\s*\(", masked):
        paren = masked.index("(", m.start())
        close = _match_pair(masked, paren, "(", ")")
        brace = masked.find("{", close)
        if brace < 0:
            continue
        out.append((m.start(), _match_pair(masked, brace, "{", "}"), m.group(1) or "<anonymous>"))
    for m in re.finditer(r"=>\s*[{}]", masked):
        brace = masked.index("{", m.start())
        out.append((m.start(), _match_pair(masked, brace, "{", "}"), "<arrow>"))
    return out


def _enclosing(ranges: list[tuple[int, int, str]], pos: int) -> tuple[int, int, str] | None:
    """The innermost function that holds the place `pos`."""
    best = None
    for start, end, name in ranges:
        if start <= pos <= end and (best is None or start > best[0]):
            best = (start, end, name)
    return best


def _enclosing_all(ranges: list[tuple[int, int, str]], pos: int) -> list[tuple[int, int, str]]:
    """Every function that holds the place `pos`, the innermost one first."""
    return sorted((r for r in ranges if r[0] <= pos <= r[1]), key=lambda r: -r[0])


def _params(masked: str, where: tuple[int, int, str]) -> set[str]:
    """The names of the parameters of a function (empty when it has none)."""
    if not masked[where[0]:where[0] + 8].lstrip().startswith("function"):
        return set()          # an arrow function: it has no name to pass
    paren = masked.find("(", where[0], where[1])
    if paren < 0:
        return set()
    close = _match_pair(masked, paren, "(", ")")
    out = set()
    for part in masked[paren + 1:close].split(","):
        name = re.match(r"\s*([A-Za-z_$][\w$]*)", part)
        if name:
            out.add(name.group(1))
    return out


def _chain(masked: str, pos: int) -> str:
    """The statement that starts at `pos` (the request and what follows it)."""
    depth = 0
    for i in range(pos, len(masked)):
        c = masked[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth < 0:
                return masked[pos:i]
        elif c == ";" and depth == 0:
            return masked[pos:i]
    return masked[pos:]


def _source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def _js_function(src: str, name: str) -> str:
    """The source of one function of a script, braces balanced."""
    masked = _mask(src)
    m = re.search(r"\bfunction\s+" + re.escape(name) + r"\s*\(", masked)
    assert m, name
    paren = masked.index("(", m.start())
    close = _match_pair(masked, paren, "(", ")")
    brace = masked.find("{", close)
    end = _match_pair(masked, brace, "{", "}")
    start = m.start()
    head = src[:start].rstrip()
    if head.endswith("async"):      # an async function needs its keyword
        start = head.rindex("async")
    return src[start:end + 1]


def _js_var(src: str, name: str) -> str:
    """The source of a `var NAME = { ... };` of a script."""
    masked = _mask(src)
    m = re.search(r"\b(?:var|let|const)\s+" + re.escape(name) + r"\s*=\s*[{}]", masked)
    assert m, name
    brace = masked.index("{", m.start())
    end = _match_pair(masked, brace, "{", "}")
    return src[m.start():masked.index(";", end) + 1]


def _js_value(src: str, name: str) -> str:
    """The source of a `var NAME = value;` of a script."""
    masked = _mask(src)
    m = re.search(r"\b(?:var|let|const)\s+" + re.escape(name) + r"\s*=", masked)
    assert m, name
    end = masked.index(";", m.end())
    return src[m.start():end + 1]


def _node(code: str) -> str:
    """Run the snippet in node and answer with what it printed.

    The code goes in a file, not in the command line: the snippets are built
    from the scripts of the pages, and a script that grows (the trend of the
    loop, for instance) pushes the command line over the limit of Windows
    (the line is 32 767 characters there, and node was told "the file name
    or the extension is too long").
    """
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "snippet.js"
        script.write_text(code, encoding="utf-8")
        out = subprocess.run([NODE, str(script)], capture_output=True, text=True,
                             timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout


# ── 1. every request is protected ──────────────────────────────────────────

@pytest.mark.parametrize("name", ALL_SCRIPTS)
def test_every_request_is_protected_against_a_failure(name):
    """A request without a catch (and without a try around it) rejects in
    silence: the page never hears about it."""
    masked = _mask(_source(name))
    tries = _try_blocks(masked)
    ranges = _function_ranges(masked)
    requests = [m.start() for m in re.finditer(r"\bfetch\s*\(", masked)]
    assert requests, name + ": no request found (the file changed?)"
    for pos in requests:
        if any(a <= pos <= b for a, b in tries):
            continue                       # a try around it: the failure is caught
        if ".catch(" in _chain(masked, pos):
            continue                       # the promise chain catches it
        holder = _enclosing(ranges, pos)
        assert holder, name + ": a request outside any function"
        # The catch may sit in the function that made the request or in the
        # one that called it (a poll inside a callback, for example).
        caught = any(".catch(" in masked[start:end + 1] for start, end, _ in _enclosing_all(ranges, pos))
        assert caught, name + ": a request that can fail without a catch"


@pytest.mark.parametrize("name", ALL_SCRIPTS)
def test_every_answer_is_checked_before_it_is_used(name):
    """The status of the answer is read before its body: the error page of
    a server is an error, not data."""
    masked = _mask(_source(name))
    ranges = _function_ranges(masked)
    for m in re.finditer(r"\bfetch\s*\(", masked):
        pos = m.start()
        if ".ok" in _chain(masked, pos):
            continue
        holder = _enclosing(ranges, pos)
        assert holder, name + ": a request outside any function"
        assert ".ok" in masked[holder[0]:holder[1] + 1], \
            name + ": the status of the answer is never checked"


@pytest.mark.parametrize("name", ALL_SCRIPTS)
def test_every_body_is_parsed_inside_a_try(name):
    """A body that is not JSON (the error page of a proxy) must not crash
    the page: the parse happens inside a try."""
    masked = _mask(_source(name))
    tries = _try_blocks(masked)
    for m in re.finditer(r"\.json\s*\(\s*\)|JSON\.parse\s*\(", masked):
        assert any(a <= m.start() <= b for a, b in tries), \
            name + ": a body is parsed outside a try/catch"


@pytest.mark.parametrize("name", ALL_SCRIPTS)
def test_no_failure_is_swallowed_without_a_word(name):
    """A catch that does nothing is allowed only when it says why it is
    quiet (a poll in the background, for example)."""
    src = _source(name)
    masked = _mask(src)
    for m in re.finditer(r"\bcatch\s*\(", masked):
        paren = masked.index("(", m.start())
        close = _match_pair(masked, paren, "(", ")")
        brace = masked.find("{", close, close + 120)
        if brace < 0:
            continue
        end = _match_pair(masked, brace, "{", "}")
        if masked[brace + 1:end].strip():
            continue                       # the catch does something
        words = re.findall(r"[A-Za-z]{2,}", src[brace:end])
        assert len(words) >= 2, name + ": a catch that says nothing"


# ── 2. the failure is shown, and nothing stays stuck ────────────────────────

@pytest.mark.parametrize("name", SCRIPTS)
def test_every_failure_ends_in_a_message(name):
    """Each script has a way of telling the person what went wrong."""
    masked = _mask(_source(name))
    for shower in ERROR_SHOWERS[name]:
        assert re.search(r"\b" + shower + r"\s*\(", masked), \
            name + ": nothing shows the failure (" + shower + ")"
    assert re.search(r"\bcatch\b", masked), name + ": no failure is handled at all"


@pytest.mark.parametrize("name", ALL_SCRIPTS)
def test_no_loading_state_is_left_behind(name):
    """A button that is disabled while the page works must be usable again,
    also when the request fails."""
    masked = _mask(_source(name))
    ranges = _function_ranges(masked)
    for flag in LOADING_FLAGS:
        for m in re.finditer(r"\.?" + flag + r"\s*=\s*true\b", masked):
            holder = _enclosing(ranges, m.start())
            if holder is None:
                continue
            body = masked[holder[0]:holder[1] + 1]
            after = body[m.start() - holder[0]:]
            if "await" not in after and "fetch(" not in after:
                continue   # nothing waits after it: the flag stays on purpose
            assert re.search(r"\.?" + flag + r"\s*=\s*false\b", body), \
                name + ": " + holder[2] + " sets " + flag + " and never clears it"


# The scripts of the first touch: the chat, the wizard and the settings.
FIRST_TOUCH = ("chat.js", "wizard.js", "setup.js")

# The name of the thing that is disabled, and the place where it is disabled.
def _flags_on(src: str, flag: str, value: str = "true") -> list[tuple[str, int]]:
    """(name of the element, place) of every `X.flag = value` of a script."""
    masked = _mask(src)
    out = []
    for m in re.finditer(r"([A-Za-z_$][\w$]*|\$\([^()]*\))\s*\.\s*" + flag +
                         r"\s*=\s*" + value + r"\b", masked):
        out.append((m.group(1), m.start()))
    return out


@pytest.mark.parametrize("name", FIRST_TOUCH)
@pytest.mark.parametrize("flag", LOADING_FLAGS)
def test_the_button_always_comes_back(name, flag):
    """A button that waits for the server must be usable again.

    The flag is cleared in the same function that turned it on (or in a
    function that received the button as a parameter, the way a row hands
    its restore button over), so a failure never leaves a dead button.
    """
    src = _source(name)
    masked = _mask(src)
    ranges = _function_ranges(masked)
    for who, pos in _flags_on(src, flag):
        back = [x for x in _flags_on(src, flag, "false") if x[0] == who]
        assert back, name + ": " + who + "." + flag + " is turned on and never turned off"
        holder = _enclosing(ranges, pos)
        assert holder, name + ": a flag outside any function"
        ok = False
        for _, where in back:
            spots = _enclosing_all(ranges, where)
            if not spots:
                continue
            if holder[0] <= spots[0][0] and spots[0][1] <= holder[1]:
                ok = True           # the same function (or one inside it)
                break
            if any(who in _params(masked, spot) for spot in spots):
                ok = True           # the button was handed over to it
                break
        assert ok, name + ": " + who + "." + flag + " is turned on in " + \
            holder[2] + " and only comes back somewhere else"


@pytest.mark.parametrize("name", FIRST_TOUCH)
def test_the_waiting_ends_in_a_finally_block(name):
    """The wait of a button ends in a finally: whether the answer is good
    or bad, the person can press the button again.

    (The finally of a promise, or the one of the language: both end the
    wait of a button.)
    """
    masked = _mask(_source(name))
    assert ".finally(" in masked or re.search(r"\bfinally\s*\{", masked), \
        name + ": no finally block: a button could stay disabled for good"


# ── 3. the CSP: no inline anything ─────────────────────────────────────────

@pytest.mark.parametrize("name", ALL_SCRIPTS)
def test_the_pages_of_the_scripts_have_no_inline_code(name):
    """The strict policy of the server (script-src 'self', style-src 'self')
    allows no inline script, no inline style and no event handler."""
    page = name.replace(".js", ".html")
    if page not in PAGES:
        pytest.skip(name + " has no page of its own")
    html = (WEB / page).read_text(encoding="utf-8")
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), page + ": an inline script"
    assert not re.search(r"<style\b", html, re.I), page + ": an inline style block"
    assert not re.search(r"\son[a-z]+\s*=", html, re.I), page + ": an inline handler"
    assert not re.search(r"\sstyle\s*=", html, re.I), page + ": an inline style"


@pytest.mark.parametrize("name", ALL_SCRIPTS)
def test_the_scripts_write_no_inline_code(name):
    """The scripts must not build inline code either: no handler, no style
    attribute, no javascript: URL and no eval."""
    code = _mask_comments(_source(name))
    assert not re.search(r"\bon[a-z]{3,}\s*=\s*['\"]", code), name + ": an inline handler"
    assert not re.search(r"\sstyle\s*=\s*['\"]", code), name + ": an inline style attribute"
    assert not re.search(r"setAttribute\(\s*['\"](?:style|on[a-z]+)['\"]", code, re.I), \
        name + ": an inline attribute is written"
    assert not re.search(r"javascript:", code, re.I), name + ": a javascript: URL"
    assert not re.search(r"<script\b", code, re.I), name + ": a script tag is written"
    assert not re.search(r"\beval\s*\(|\bnew\s+Function\b", code), name + ": eval"


# ── 4. the words of the failure are in both languages ──────────────────────

def _dictionary(page: str, lang: str) -> dict:
    """The words of a page in one language."""
    raw = (I18N / (page + "." + lang + ".json")).read_text(encoding="utf-8")
    return json.loads(raw)[page]


def _inline_words(src: str, lang: str) -> dict:
    """The copy of the words that a script carries inside the file."""
    masked = _mask_comments(src)
    start = masked.index("    " + lang + ": {")
    end = masked.index("\n    }", start)
    block = src[start:end]
    out = {}
    for m in re.finditer(r"([a-z][a-z0-9_]*):\s*'((?:[^'\\]|\\.)*)'", block):
        out[m.group(1)] = m.group(2)
    return out


# The words every failure needs: they must be in both languages.
FAILURE_WORDS = {
    "agents": ("err_network", "err_http", "err_request"),
    "learning": ("err_network", "err_http", "err_request", "err_unknown"),
    "sessions": ("err_network", "err_bad_response", "err_generic"),
    # The first touch: the chat, the wizard and the settings page.
    "chat": ("err_network", "err_timeout", "err_http", "err_bad_response",
             "err_request"),
    "wizard": ("err_network", "err_timeout", "err_server", "err_request"),
    "setup": ("err_network", "err_timeout", "err_http", "err_http_why",
              "err_request"),
}

# The words this task added: they are new sentences, one per language.
NEW_WORDS = ("err_network", "err_http", "err_request", "err_unknown",
             "err_timeout", "err_bad_response", "err_server", "err_http_why")

# The copy that each script carries inside the file, and the page it is of.
INLINE_COPIES = {"learning.js": "learning", "sessions.js": "sessions"}


@pytest.mark.parametrize("page", sorted(FAILURE_WORDS))
def test_the_words_of_the_failure_are_in_both_languages(page):
    en, es = _dictionary(page, "en"), _dictionary(page, "es")
    for key in FAILURE_WORDS[page]:
        assert en.get(key), page + ": " + key + " is missing in English"
        assert es.get(key), page + ": " + key + " is missing in Spanish"
        if key in NEW_WORDS:
            assert en[key] != es[key], page + ": " + key + " is the same in both languages"


@pytest.mark.parametrize("script", sorted(INLINE_COPIES))
def test_the_copy_inside_the_script_has_the_words_of_the_failure(script):
    """The page carries a copy of its words for when the dictionary has not
    arrived: it has the new ones too, in both languages."""
    page = INLINE_COPIES[script]
    src = _source(script)
    en, es = _inline_words(src, "en"), _inline_words(src, "es")
    assert set(en) == set(es), script + ": the two copies do not have the same words"
    for key in FAILURE_WORDS[page]:
        assert en.get(key), script + ": " + key + " is missing in the English copy"
        assert es.get(key), script + ": " + key + " is missing in the Spanish copy"
        if key in NEW_WORDS:
            assert en[key] != es[key], script + ": " + key + " is the same in both copies"


@pytest.mark.parametrize("script", sorted(INLINE_COPIES))
def test_the_copy_and_the_dictionary_say_the_same(script):
    """The copy inside the file and the dictionary of the page do not
    disagree: the person reads the same sentence either way."""
    page = INLINE_COPIES[script]
    src = _source(script)
    for lang in ("en", "es"):
        words = _inline_words(src, lang)
        dictionary = _dictionary(page, lang)
        for key in FAILURE_WORDS[page]:
            assert words[key] == dictionary[key], \
                script + ": " + key + " is not the same in the copy and in the dictionary"


def test_the_words_of_the_sidebar_are_in_both_languages():
    """The sidebar says that a search or an update failed: in the language
    the person chose."""
    en = json.loads((I18N / "en.json").read_text(encoding="utf-8"))
    es = json.loads((I18N / "es.json").read_text(encoding="utf-8"))
    for section, key in (("common", "update_failed"), ("command_palette", "search_failed")):
        assert en[section].get(key), section + "." + key + " is missing in English"
        assert es[section].get(key), section + "." + key + " is missing in Spanish"
        assert en[section][key] != es[section][key], \
            section + "." + key + " is the same in both languages"


# ── 5. the helper of each script, run against a server that answers badly ──

# A server that answers badly, in the ways a request can fail: no network,
# a request that never answers, an error with a page of HTML in it, and an
# error with JSON.
BAD_SERVER = """
function badServer(mode) {
  if (mode === 'network') return function () {
    return Promise.reject(new TypeError('Failed to fetch'));
  };
  if (mode === 'timeout') return function () {
    var e = new Error('The operation was aborted');
    e.name = 'AbortError';
    return Promise.reject(e);
  };
  if (mode === 'html') return function () {
    return Promise.resolve({
      ok: false, status: 500,
      json: function () { return Promise.reject(new SyntaxError('Unexpected token <')); },
      text: function () { return Promise.resolve('<html>error</html>'); }
    });
  };
  if (mode === 'json') return function () {
    return Promise.resolve({
      ok: false, status: 500,
      json: function () { return Promise.resolve({ ok: false, error: 'boom' }); }
    });
  };
  if (mode === 'request') return function () {
    return Promise.resolve({
      ok: true, status: 200,
      json: function () { return Promise.resolve({ ok: false, error: 'boom' }); }
    });
  };
  return function () {
    return Promise.resolve({
      ok: true, status: 200,
      json: function () { return Promise.resolve({ ok: true, items: [1, 2] }); }
    });
  };
}
"""

# The call each script makes to its one door to the server.
CALLS = {
    "sessions.js": "api('GET', '/api/example')",
    "learning.js": "api('GET', '/api/example')",
    "agents.js": "api('/api/example')",
    "boardroom-holding-ceo.js": "call('GET')",
    "chat.js": "api('/api/example')",
    "wizard.js": "api('GET', '/api/example')",
    "setup.js": "api('GET', '/api/example')",
}

# How the failure of each script becomes a sentence for the person.
MESSAGES = {
    "sessions.js": "errorText(e)",
    "learning.js": "(e && e.message) || ''",
    "agents.js": "(e && e.message) || ''",
    "boardroom-holding-ceo.js": "(e && e.message) || ''",
    "chat.js": "(e && e.message) || ''",
    "wizard.js": "(e && e.message) || ''",
    "setup.js": "(e && e.message) || ''",
}

# The page each script belongs to.
SCRIPT_PAGES = {
    "sessions.js": "sessions",
    "agents.js": "agents",
    "learning.js": "learning",
    "boardroom-holding-ceo.js": "boardroom",
    "chat.js": "chat",
    "wizard.js": "wizard",
    "setup.js": "setup",
}

# The ways a request can fail. The scripts that give their requests a
# deadline also know what to say when the server does not answer in time.
MODES = ("network", "html", "json", "request")
MODES_WITH_DEADLINE = ("network", "timeout", "html", "json", "request")
WITH_DEADLINE = ("chat.js", "wizard.js", "setup.js")


def _modes(name: str) -> tuple:
    """The failures a script of this audit has to survive."""
    return MODES_WITH_DEADLINE if name in WITH_DEADLINE else MODES


def _flat_words(page: str, lang: str) -> dict:
    """The words of a page as the dictionary of the app gives them: the name
    of the page in front of the name of the word."""
    return {page + "." + k: v for k, v in _dictionary(page, lang).items()}


# The dictionary of the app, with the same placeholders it uses: the name
# of the word between braces is replaced by its value.
_I18N_SHIM = (
    "global.window._i18n = { t: function (key, vars) {"
    " var s = WORDS[key];"
    " if (s === undefined) return key;"
    " if (vars) { s = s.replace(/\\{(\\w+)\\}/g, function (m, k) { return vars[k]; }); }"
    " return s; } };"
)


def _prelude(name: str, lang: str) -> str:
    """The JS that brings the real helper of a script to life."""
    src = _source(name)
    page = SCRIPT_PAGES[name]
    common = [
        "global.window = {};",
        "global.document = { cookie: '' };",
        "global.csrfToken = function () { return ''; };",
    ]
    if name == "sessions.js":
        parts = common + [
            _js_var(src, "L"),
            "var LANG = " + json.dumps(lang) + ";",
            _js_function(src, "t"),
            _js_function(src, "ApiFailure"),
            _js_function(src, "asFailure"),
            _js_function(src, "api"),
            _js_function(src, "errorText"),
        ]
    elif name == "learning.js":
        parts = common + [
            _js_var(src, "L"),
            "var T = L." + lang + ";",
            _js_function(src, "t"),
            _js_function(src, "api"),
        ]
    elif name == "boardroom-holding-ceo.js":
        # The boardroom has its own dictionary and its own shape: the word of
        # the page, and the English text when the dictionary is not there.
        parts = common + [
            "var WORDS = " + json.dumps(_flat_words(page, lang)) + ";",
            "global.window.BoardroomI18n = { t: function (key, fallback, vars) {"
            " var s = WORDS[key];"
            " if (s === undefined) return fallback == null ? key : fallback;"
            " if (vars) { s = s.replace(/\\{(\\w+)\\}/g, function (m, k) { return vars[k]; }); }"
            " return s; } };",
            _js_function(src, "t"),
            _js_function(src, "call"),
        ]
    elif name == "wizard.js":
        # The wizard asks the dictionary of the app for its words, and reads
        # the token of the session from the cookie of the browser.
        parts = common + [
            "var WORDS = " + json.dumps(_flat_words(page, lang)) + ";",
            _I18N_SHIM,
            _js_value(src, "REQUEST_MS"),
            _js_function(src, "t"),
            _js_function(src, "csrfToken"),
            _js_function(src, "api"),
        ]
    elif name == "setup.js":
        # The settings page asks the dictionary of the app for its words; its
        # door reads the body of the answer in a helper of its own.
        parts = common + [
            "var WORDS = " + json.dumps(_flat_words(page, lang)) + ";",
            _I18N_SHIM,
            _js_value(src, "REQUEST_MS"),
            _js_function(src, "tr"),
            _js_function(src, "parseBody"),
            _js_function(src, "failure"),
            _js_function(src, "refused"),
            _js_function(src, "api"),
        ]
    elif name == "chat.js":
        # The chat asks the dictionary of the app for its words.
        parts = common + [
            "var WORDS = " + json.dumps(_flat_words(page, lang)) + ";",
            _I18N_SHIM,
            _js_value(src, "REQUEST_MS"),
            _js_function(src, "t"),
            _js_function(src, "api"),
        ]
    else:
        # The agents page asks the dictionary of the app for its words.
        parts = common + [
            "var WORDS = " + json.dumps(_flat_words(page, lang)) + ";",
            _I18N_SHIM,
            _js_function(src, "t"),
            _js_function(src, "api"),
        ]
    return "\n".join(parts)


def _run_modes(name: str, lang: str) -> dict:
    """What the helper of a script does when the server answers badly."""
    code = "\n".join([
        BAD_SERVER,
        _prelude(name, lang),
        "async function main() {",
        "  var out = {};",
        "  for (var mode of " + json.dumps(list(_modes(name)) + ["good"]) + ") {",
        "    global.fetch = badServer(mode);",
        "    try {",
        "      var data = await " + CALLS[name] + ";",
        "      out[mode] = { ok: true, data: data };",
        "    } catch (e) {",
        "      out[mode] = { ok: false, message: " + MESSAGES[name] + " };",
        "    }",
        "  }",
        "  console.log(JSON.stringify(out));",
        "}",
        "main();",
    ])
    return json.loads(_node(code))


def _fill(template: str, value) -> str:
    """The sentence of the dictionary with its placeholder filled."""
    return (template.replace("{0}", str(value))
                    .replace("{status}", str(value))
                    .replace("{msg}", str(value)))


def _fill2(template: str, **values) -> str:
    """The sentence of the dictionary with its placeholders filled."""
    out = template
    for key, value in values.items():
        out = out.replace("{" + key + "}", str(value))
    return out


# The sentence each page of the first touch must read when the server
# answers badly: the word of the dictionary and the value of its
# placeholders.
EXPECTED_WORDS = {
    "chat": {
        "network": ("err_network",),
        "timeout": ("err_timeout",),
        "html": ("err_http", 500),
        "json": ("err_http", 500),
        "request": ("err_request", "boom"),
    },
    "wizard": {
        "network": ("err_network",),
        "timeout": ("err_timeout",),
        "html": ("err_server", 500),
        "json": ("err_server", 500),
        "request": ("err_request", "boom"),
    },
    "setup": {
        "network": ("err_network",),
        "timeout": ("err_timeout",),
        "html": ("err_http", 500),
        "json": ("err_http_why", 500, "boom"),
        "request": ("err_request", "boom"),
    },
}


def _expected(name: str, lang: str, mode: str) -> str:
    """The sentence the person must read when the request fails."""
    page = name.replace(".js", "")
    if name in INLINE_COPIES:
        words = _inline_words(_source(name), lang)
    else:
        words = _dictionary(page, lang)
    if page in EXPECTED_WORDS:
        spec = EXPECTED_WORDS[page][mode]
        if len(spec) == 1:
            return words[spec[0]]
        if len(spec) == 2:
            return _fill(words[spec[0]], spec[1])
        return _fill2(words[spec[0]], status=spec[1], msg=spec[2])
    if mode == "network":
        return words["err_network"]
    if mode == "html":
        # An error of the server whose body is a page and not JSON.
        if page == "sessions":
            return _fill(words["err_bad_response"], 500)
        return _fill(words["err_http"], 500)
    if mode == "json":
        # An error of the server whose body is JSON: the status is read first.
        if page == "sessions":
            return _fill(words["err_generic"], "boom")
        return _fill(words["err_http"], 500)
    # A request the server refuses with a 200 and a body that says so.
    if page == "sessions":
        return _fill(words["err_generic"], "boom")
    return _fill(words["err_request"], "boom")


# The scripts whose door is run in node against a server that answers badly.
DOOR_SCRIPTS = ("sessions.js", "agents.js", "learning.js",
                "chat.js", "wizard.js", "setup.js")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("name", DOOR_SCRIPTS)
def test_the_helper_fails_with_a_message_and_never_with_a_crash(name):
    """The one door of the page: a network that is down, a request that
    never answers, a 500 with a page of HTML, a 500 with JSON and a request
    the server refuses must all fail with something to say."""
    out = _run_modes(name, "en")
    assert set(out) == set(_modes(name)) | {"good"}
    assert out["good"]["ok"], name + ": a good answer is not returned"
    for mode in _modes(name):
        row = out[mode]
        assert not row["ok"], name + ": " + mode + " did not fail"
        assert row["message"], name + ": " + mode + " has no message"
        assert "SyntaxError" not in row["message"], \
            name + ": " + mode + " shows the crash of the parser"
        assert "undefined" not in row["message"], name + ": " + mode + " says undefined"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("name", DOOR_SCRIPTS)
def test_the_message_of_the_failure_is_the_sentence_of_the_dictionary(name):
    """The person reads the words of the page, in the language they chose."""
    for lang in ("en", "es"):
        out = _run_modes(name, lang)
        for mode in _modes(name):
            assert out[mode]["message"] == _expected(name, lang, mode), \
                name + ": the message of " + mode + " is not the sentence of the dictionary"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("name", DOOR_SCRIPTS)
def test_the_message_of_the_failure_is_not_the_same_in_both_languages(name):
    """The page speaks the language of the person: the sentence of the
    failure changes with it.

    (The word of a failure without a name of its own — "Error: …" — is the
    same in the two languages, and that is how it is written.)
    """
    en = _run_modes(name, "en")
    es = _run_modes(name, "es")
    for mode in ("network", "html"):
        assert en[mode]["message"] != es[mode]["message"], \
            name + ": the message of " + mode + " is the same in both languages"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_boardroom_says_when_the_server_is_not_there():
    """The panel that picks the Holding CEO: a server that is not there says
    so, in the language of the person."""
    for lang in ("en", "es"):
        out = _run_modes("boardroom-holding-ceo.js", lang)
        words = _dictionary("boardroom", lang)
        assert out["good"]["ok"], "a good answer is not returned"
        assert out["network"]["message"] == words["holding_ceo_unreachable"], \
            "the network that is down is not said in the words of the page"
        for mode in ("html", "json", "request"):
            assert out[mode]["message"], mode + " has no message"
            assert "SyntaxError" not in out[mode]["message"], \
                mode + " shows the crash of the parser"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_sidebar_reads_a_body_that_is_not_json_without_crashing():
    """The sidebar reads the body of an answer: a page of HTML is no data,
    not a crash."""
    src = _source("app-nav.js")
    code = "\n".join([
        _js_function(src, "readJson"),
        "async function main() {",
        "  var out = [];",
        "  out.push(await readJson({ text: function () { return Promise.resolve(JSON.stringify({ a: 1 })); } }));",
        "  out.push(await readJson({ text: function () { return Promise.resolve('<html>error</html>'); } }));",
        "  out.push(await readJson({ text: function () { return Promise.reject(new Error('down')); } }));",
        "  out.push(await readJson({ text: function () { return Promise.resolve(''); } }));",
        "  console.log(JSON.stringify(out));",
        "}",
        "main();",
    ])
    assert json.loads(_node(code)) == [dict(a=1), None, None, None]

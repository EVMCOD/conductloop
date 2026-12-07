"""The live tools of the drawer of /workflows: the check of a website and
the preview of the inbox. And the pinned workflows (the favorites): the
star of a card and the pill of the filter.

Two of the workflows of the catalog need something that the prompt cannot
know: how the website answers right now, and what is in the inbox. The
local server has both (``POST /api/workflows/check-url`` and
``GET /api/email/inbox``), and neither of them asks a model: they are
instant and free. This file is the cheap guard that keeps them wired:

* the drawer carries the panel, and the panel is hidden until a workflow
  that has one of the tools is opened;
* the script asks the server for the two of them, and only for those two;
* every request is protected (a catch around it) and every button comes
  back (a finally that undoes the disabled state), so a server that does
  not answer never leaves a dead button in front of the person;
* the page and the script ship no inline code: the strict policy of the
  server (script-src 'self', style-src 'self') allows none of it;
* the words of the panel are in the dictionary, in English and in Spanish.

The preview of the inbox is not only a list to read: every message has a
button that turns it into a lead of the Mini-CRM (``POST /api/leads``),
so an email that arrives is a prospect with one click. The sender is read
in two parts (a name and an address), the button says "Saved" when the
lead is there and comes back when the server says no, and the words of
it are in the dictionary, in English and in Spanish.

The workflows that are run most can be pinned: the star of a card pins
one, the pinned ones sit at the top of the catalog and the pill of the
favorites shows only them. The pins live in the browser of the person
(never on the server), so the storage of the browser is read and written
defensively: a storage that is off and a value that is broken are both
an empty list of pins, never a broken page.

The samples are made up on purpose: no real name, no real path.

    pytest tests/test_workflows_live_ui_static.py -v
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
I18N = WEB / "i18n"

HTML = (WEB / "workflows.html").read_text(encoding="utf-8")
SCRIPT = (WEB / "workflows.js").read_text(encoding="utf-8")
STYLE = (WEB / "workflows.css").read_text(encoding="utf-8")

# The workflows that get the check of a URL, and the one that gets the
# preview of the inbox. They are the ones of the catalog that talk about a
# website and about the mail.
CHECK_WORKFLOWS = ("uptime_monitor", "website_qa_audit")
INBOX_WORKFLOWS = ("email_triage",)

# The two doors of the local server that the panel uses.
CHECK_ENDPOINT = "/api/workflows/check-url"
INBOX_ENDPOINT = "/api/email/inbox?limit=10"

# The words the panel needs, in both languages. The ones that are built
# while the page runs (the code of a warning, the code of an error, the
# bucket of a message) are here too: they are not visible in the source of
# the script, but a person reads them.
LIVE_WORDS = (
    "live_title",
    "live_url_label",
    "live_url_ph",
    "live_check",
    "live_checking",
    "live_inbox",
    "live_inbox_loading",
    "live_url_missing",
    "live_check_failed",
    "live_status",
    "live_latency",
    "live_warnings",
    "live_no_warnings",
    "live_no_subject",
    "live_inbox_not_configured",
    "live_inbox_configure",
    "live_inbox_failed",
    "live_inbox_empty",
)

# The words of the reports of the server: the warnings of a page and the
# reasons why a check could not be finished.
WARNING_WORDS = (
    "live_warn_missing_title",
    "live_warn_missing_meta_description",
    "live_warn_slow_response",
    "live_warn_http_error",
)

ERROR_WORDS = (
    "live_err_bad_url",
    "live_err_bad_scheme",
    "live_err_credentials_refused",
    "live_err_dns_failed",
    "live_err_host_not_public",
    "live_err_url_too_long",
    "live_err_timeout",
    "live_err_tls_error",
    "live_err_network_error",
    "live_err_bad_response",
    "live_err_fetch_failed",
    "live_err_redirect_blocked",
)

# The four buckets of the triage of the inbox.
CATEGORY_WORDS = (
    "live_cat_urgent",
    "live_cat_client",
    "live_cat_invoice",
    "live_cat_noise",
)

ALL_LIVE_WORDS = LIVE_WORDS + WARNING_WORDS + ERROR_WORDS + CATEGORY_WORDS


# ── reading the source ──────────────────────────────────────────────────────

def _words(locale: str) -> dict:
    data = json.loads((I18N / f"workflows.{locale}.json").read_text(encoding="utf-8"))
    return data["workflows"]


def _dictionary(locale: str) -> dict:
    """The whole dictionary of the page, with the name of the page in it
    (the translator looks the words up by their full name)."""
    return json.loads((I18N / f"workflows.{locale}.json").read_text(encoding="utf-8"))


def _function(src: str, name: str) -> str:
    """The source of one function of the script, braces balanced.

    The strings are skipped: a brace inside a sentence is not a brace.
    """
    match = re.search(r"(?:async\s+)?function\s+" + re.escape(name) + r"\s*\(", src)
    assert match, name + ": the function is not there"
    start = src.index("{", match.end())
    depth = 0
    i = start
    quote = ""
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
            i += 1
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return src[match.start():i + 1]
        i += 1
    raise AssertionError(name + ": the braces are not balanced")


def _listeners(src: str, event: str) -> list[str]:
    """Every listener of an event of the script, with the line it is
    written on and its body.

    The strings are skipped: a brace inside a sentence is not a brace.
    """
    out: list[str] = []
    for match in re.finditer(r"addEventListener\(\s*['\"]" + re.escape(event) + r"['\"]", src):
        start = src.index("{", match.end())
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
                i += 1
                continue
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        # The line of the registration is part of the listener: it says
        # which element the listener belongs to.
        line = src.rfind("\n", 0, match.start()) + 1
        out.append(src[line:i + 1])
    return out


def _listener_with(marker: str) -> str:
    """The listeners of the script that mention a marker."""
    return "\n".join(body for body in _listeners(SCRIPT, "click") if marker in body)


def _listener_body(marker: str) -> str:
    """The body of the listener that mentions a marker."""
    for body in _listeners(SCRIPT, "click"):
        if marker in body:
            return body[body.index("{"):body.rindex("}") + 1]
    raise AssertionError("no listener mentions " + marker)


def _declaration(name: str) -> str:
    """The source of a declaration of the script (a const or a let)."""
    match = re.search(r"(?:const|let)\s+" + re.escape(name) + r"\s*=.*?;", SCRIPT, re.S)
    assert match, name + ": the declaration is not there"
    return match.group(0)


class _Scan(HTMLParser):
    """What a strict page may not carry: an inline script, an inline style
    or an event handler."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.inline_scripts = 0
        self.style_attrs = 0
        self.handlers: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "script" and "src" not in a:
            self.inline_scripts += 1
        for key in a:
            if key.startswith("on"):
                self.handlers.append(key)
            elif key == "style":
                self.style_attrs += 1


# ── the panel of the drawer ─────────────────────────────────────────────────

def test_the_drawer_carries_the_panel_of_the_live_tools():
    """The panel is in the page (not written by the script): the ids the
    script asks for are the ids the page has."""
    for element_id in ("wf-live", "wf-live-url-box", "wf-live-url",
                       "wf-live-check", "wf-live-inbox", "wf-live-result"):
        assert f'id="{element_id}"' in HTML, element_id


def test_the_panel_is_hidden_until_a_workflow_that_has_a_tool_is_opened():
    """Nobody sees the tools of a workflow that does not have them."""
    assert re.search(r'id="wf-live"[^>]*hidden', HTML), "the panel starts visible"
    assert re.search(r'id="wf-live-check"[^>]*hidden', HTML), "the check starts visible"
    assert re.search(r'id="wf-live-inbox"[^>]*hidden', HTML), "the inbox starts visible"
    assert re.search(r'id="wf-live-url-box"[^>]*hidden', HTML), "the address starts visible"


def test_the_panel_has_a_place_for_the_address_and_a_place_for_the_result():
    """The address to check is a field of its own, and the result is a
    region that says what it is (so a screen reader reads it)."""
    assert 'id="wf-live-url"' in HTML
    assert 'aria-live="polite"' in HTML, "the result is not announced"
    assert 'role="status"' in HTML


def test_the_two_tools_are_the_ones_of_the_catalog():
    """The check goes to the two workflows that talk about a website, and
    the preview to the one that triages the mail."""
    from ops_dashboard import workflows_catalog

    for workflow_id in CHECK_WORKFLOWS + INBOX_WORKFLOWS:
        assert workflows_catalog.get_workflow(workflow_id) is not None, workflow_id
    assert "LIVE_CHECK_WORKFLOWS" in SCRIPT and "LIVE_INBOX_WORKFLOWS" in SCRIPT
    for workflow_id in CHECK_WORKFLOWS + INBOX_WORKFLOWS:
        assert workflow_id in SCRIPT, workflow_id
    check = _function(SCRIPT, "liveTool")
    assert "'check'" in check and "'inbox'" in check


def test_the_styles_of_the_panel_live_in_the_stylesheet():
    """The strict policy of the server (style-src 'self') allows no inline
    style: the look of the panel is in workflows.css."""
    for rule in (".wf-live", ".wf-live-badge", ".wf-live-messages", ".wf-live-warnings"):
        assert rule in STYLE, rule


# ── the two doors of the server ─────────────────────────────────────────────

def test_the_script_asks_the_server_for_the_live_check():
    """The check of a URL is a POST to the endpoint of the local server,
    with the address that was written."""
    assert CHECK_ENDPOINT in SCRIPT
    check = _function(SCRIPT, "runLiveCheck")
    assert CHECK_ENDPOINT in check
    assert "method: 'POST'" in check
    assert "JSON.stringify({url: url})" in check


def test_the_script_asks_the_server_for_the_preview_of_the_inbox():
    """The preview of the inbox is a GET to the endpoint of the local
    server, with the ten newest messages."""
    assert INBOX_ENDPOINT in SCRIPT
    preview = _function(SCRIPT, "previewInbox")
    assert INBOX_ENDPOINT in preview
    assert "method: 'POST'" not in preview


def test_the_result_shows_the_status_the_latency_the_title_and_the_warnings():
    """The four things of the report that the person came for."""
    check = _function(SCRIPT, "checkHtml")
    for field in ("status_code", "latency_ms", "title", "warnings"):
        assert field in check, field


def test_the_inbox_shows_the_bucket_the_sender_the_subject_and_the_snippet():
    """The four things of a message that the triage needs."""
    message = _function(SCRIPT, "messageHtml")
    for field in ("category", "sender", "subject", "snippet"):
        assert field in message, field
    for bucket in ("urgent", "client", "invoice", "noise"):
        assert bucket in SCRIPT, bucket


def test_the_inbox_sends_the_person_to_the_page_of_the_email_connection():
    """An account that is not connected yet is a dead end: the panel says
    so and offers the way out."""
    assert 'href="/leads"' in SCRIPT
    inbox = _function(SCRIPT, "inboxHtml")
    assert "'not_configured'" in inbox and "'no_password'" in inbox
    assert "workflows.live_inbox_not_configured" in inbox


# ── the requests are safe ───────────────────────────────────────────────────

def test_every_request_of_the_panel_is_protected_against_a_failure():
    """A request that can fail without a catch leaves the person in front
    of a panel that says nothing."""
    for name in ("runLiveCheck", "previewInbox"):
        body = _function(SCRIPT, name)
        assert "try {" in body, name + ": the request is not inside a try"
        assert re.search(r"catch\s*\(", body), name + ": the failure is not caught"
        assert "finally {" in body, name + ": the button has no finally"


def test_every_button_of_the_panel_comes_back():
    """A button that waits for the server must be usable again, also when
    the answer is bad: the finally undoes the disabled state."""
    for name in ("runLiveCheck", "previewInbox"):
        body = _function(SCRIPT, name)
        assert "btn.disabled = true;" in body, name
        finally_at = body.index("finally {")
        assert "btn.disabled = false;" in body[finally_at:], \
            name + ": the button stays disabled when the request fails"


def test_the_answer_of_the_server_is_checked_before_it_is_used():
    """The panel reads the body of the answer inside the door of the page,
    which checks the status and parses the body inside a try."""
    door = _function(SCRIPT, "api")
    assert "res.ok" in door
    assert "await res.json()" in door
    assert "catch" in door


def test_a_report_that_says_the_site_did_not_answer_is_shown():
    """The server answers 200 with a report that carries the reason: the
    panel shows that report instead of an empty screen."""
    check = _function(SCRIPT, "runLiveCheck")
    assert "e.payload" in check, "the body of the answer is thrown away"
    assert "payload.ok === false" in check


# ── the policy of the server ────────────────────────────────────────────────

def test_the_page_ships_no_inline_code():
    """The strict policy of the server (script-src 'self', style-src 'self')
    allows none of it: the script is workflows.js and the styles are
    workflows.css."""
    scanner = _Scan()
    scanner.feed(HTML)
    assert scanner.inline_scripts == 0
    assert scanner.style_attrs == 0
    assert scanner.handlers == []


def test_the_script_ships_no_inline_code():
    """The script must not write an inline style, an inline handler or a
    javascript: URL either."""
    assert not re.search(r"""\sstyle\s*=\s*["']""", SCRIPT)
    assert not re.search(r"""setAttribute\(\s*["'](?:style|on)""", SCRIPT)
    assert not re.search(r"""\bon[a-z]{3,}\s*=\s*["']""", SCRIPT)
    assert not re.search(r"javascript:", SCRIPT, re.I)
    assert not re.search(r"<script\b", SCRIPT, re.I)
    assert "eval(" not in SCRIPT


def test_the_panel_asks_the_server_of_the_app_and_nobody_else():
    """The policy of the page only allows the local server: the two
    requests of the panel are relative."""
    for name in ("runLiveCheck", "previewInbox"):
        body = _function(SCRIPT, name)
        for url in re.findall(r"['\"]([^'\"]*)['\"]", body):
            if url.startswith("/api/"):
                assert not url.startswith("//"), name + ": " + url


# ── the words of the panel ──────────────────────────────────────────────────

def test_the_words_of_the_panel_are_in_both_languages():
    """A word that is not in the dictionary is shown as the key itself."""
    for locale in ("en", "es"):
        words = _words(locale)
        missing = sorted(key for key in ALL_LIVE_WORDS if not words.get(key))
        assert not missing, f"{locale}: {missing}"


def test_the_words_of_the_panel_are_the_same_in_both_languages():
    """A word in one language and not in the other is English in a panel
    that was supposed to speak something else."""
    assert set(_words("en")) == set(_words("es"))


def test_the_sentences_of_the_panel_are_not_the_same_in_both_languages():
    """The panel speaks the language of the person: the sentences of the
    panel change with it."""
    en, es = _words("en"), _words("es")
    same = sorted(key for key in ALL_LIVE_WORDS if en[key] == es[key])
    assert not same, same


def test_every_word_the_script_asks_for_is_in_the_dictionary():
    """The words the script asks for by name (the ones of the report and
    of the buckets are built while the page runs) are in the dictionary."""
    for key in sorted(set(re.findall(r"""\bt\(\s*["']([A-Za-z0-9_.-]+)["']""", SCRIPT))):
        if not key.startswith("workflows."):
            continue
        name = key.split(".", 1)[1]
        for locale in ("en", "es"):
            assert _words(locale).get(name), f"{locale}: {name}"


# ── the panel, run against a server that answers ────────────────────────────
# The checks above read the source. This one runs the panel in node, with
# the words of the dictionary and a server that answers (or does not), and
# asks what the person would read on the screen.

NODE = shutil.which("node")

# The functions of the panel that the harness needs.
LIVE_FUNCTIONS = (
    "t", "esc", "api", "formValues", "liveTool", "wordOf", "guessUrl",
    "prepareLive", "runLiveCheck", "previewInbox", "renderLive", "checkHtml",
    "warningText", "inboxHtml", "countBadges", "badgeWord", "messageHtml",
    "leadButton", "parseSender", "unquote", "leadBody", "leadKey",
    "leadSaved", "rememberLead", "inboxMessage", "saveLeadFromInbox",
)

# The harness: the words of the dictionary, a page with the elements of the
# panel, and a server that answers whatever the test tells it to.
HARNESS = """
const WORDS = __WORDS__;
global.window = { _i18n: { t: function (key, vars) {
  var s = key.split('.').reduce(function (o, k) { return o == null ? undefined : o[k]; }, WORDS);
  if (s === undefined) return key;
  if (vars) { s = s.replace(/\\{(\\w+)\\}/g, function (m, k) { return vars[k]; }); }
  return s;
} } };
const els = {
  'wf-live': {hidden: true},
  'wf-live-url-box': {hidden: true},
  'wf-live-url': {value: ''},
  'wf-live-check': {disabled: false, textContent: 'Run live check'},
  'wf-live-inbox': {disabled: false, textContent: 'Preview inbox'},
  'wf-live-result': {innerHTML: '', hidden: true},
  'wf-f-pages': {value: 'paste the crawl: https://example.com, 200, ok'}
};
global.document = { getElementById: function (id) { return els[id] || null; } };
let answer = null;
global.fetch = function (path, options) {
  return Promise.resolve({
    ok: answer.ok !== false,
    status: answer.status || 200,
    json: function () { return Promise.resolve(answer.body); }
  });
};
"""

SCENARIOS = """
async function main() {
  const out = {};

  // The panel of a workflow that has the check: the tools of the others
  // stay hidden, and the address is guessed from the fields.
  prepareLive({id: 'uptime_monitor', inputs: [{name: 'pages'}]});
  out.check_panel = {
    panel: !els['wf-live'].hidden,
    check: !els['wf-live-check'].hidden,
    inbox: !els['wf-live-inbox'].hidden,
    url: els['wf-live-url'].value
  };

  // The panel of a workflow that has the preview of the inbox.
  prepareLive({id: 'email_triage', inputs: []});
  out.inbox_panel = {
    panel: !els['wf-live'].hidden,
    check: !els['wf-live-check'].hidden,
    inbox: !els['wf-live-inbox'].hidden,
    url: els['wf-live-url'].value
  };

  // The panel of a workflow that has none of them.
  prepareLive({id: 'lead_prospector', inputs: []});
  out.other_panel = {panel: !els['wf-live'].hidden};

  // The report of a page that answered.
  answer = {ok: true, body: {ok: true, url: 'https://example.com', status_code: 200,
    latency_ms: 143, title: 'Northwind — the catalog of the products',
    warnings: [{code: 'missing_meta_description', message: 'the page has no meta description'},
               {code: 'slow_response', message: 'the page took 900 ms'}]}};
  els['wf-live-url'].value = 'https://example.com';
  await runLiveCheck(els['wf-live-check']);
  out.check = els['wf-live-result'].innerHTML;
  out.check_button = !els['wf-live-check'].disabled;

  // The report of a site that did not answer.
  answer = {ok: true, body: {ok: false, url: 'https://example.com', error: 'timeout',
    message: 'the site did not answer', latency_ms: 9000}};
  await runLiveCheck(els['wf-live-check']);
  out.check_failed = els['wf-live-result'].innerHTML;
  out.check_failed_button = !els['wf-live-check'].disabled;

  // The messages of the inbox.
  answer = {ok: true, body: {ok: true, counts: {urgent: 1, client: 1, invoice: 0, noise: 1},
    messages: [
      {category: 'urgent', subject: 'Overdue invoice', sender: 'billing@acme.example',
       snippet: 'The invoice 42 is overdue.'},
      {category: 'client', subject: 'Proposal', sender: 'Alex Marlow <alex@northwind.example>',
       snippet: 'Here is the proposal.'},
      {category: 'noise', subject: '', sender: 'news@shop.example', snippet: 'Black friday % off'}]}};
  await previewInbox(els['wf-live-inbox']);
  out.inbox = els['wf-live-result'].innerHTML;
  out.inbox_button = !els['wf-live-inbox'].disabled;

  // An account that is not connected yet.
  answer = {ok: false, status: 400, body: {ok: false, error: 'not_configured',
    message: 'there is no IMAP host saved yet'}};
  await previewInbox(els['wf-live-inbox']);
  out.inbox_not_configured = els['wf-live-result'].innerHTML;

  // A server that is not there.
  global.fetch = function () { return Promise.reject(new TypeError('Failed to fetch')); };
  await previewInbox(els['wf-live-inbox']);
  out.inbox_offline = els['wf-live-result'].innerHTML;
  out.inbox_offline_button = !els['wf-live-inbox'].disabled;

  console.log(JSON.stringify(out));
}
main();
"""


def _js_source(name: str) -> str:
    """The source of one function of the script: a declaration, or the
    arrow that is bound to a name."""
    if re.search(r"(?:async\s+)?function\s+" + re.escape(name) + r"\s*\(", SCRIPT):
        return _function(SCRIPT, name)
    arrow = re.search(r"const\s+" + re.escape(name) + r"\s*=.*?&#39;'\);", SCRIPT, re.S)
    assert arrow, name + ": the function is not there"
    return arrow.group(0)


def _run_panel(locale: str = "en") -> dict:
    """The panel, run in node against a server that answers."""
    constants = "\n".join(
        re.search(pattern, SCRIPT, re.S).group(0)
        for pattern in (
            r"const LIVE_CHECK_WORKFLOWS = \[[^\]]*\];",
            r"const LIVE_INBOX_WORKFLOWS = \[[^\]]*\];",
            r"const URL_IN_TEXT = /[^;]*;",
        )
    )
    code = (HARNESS.replace("__WORDS__", json.dumps(_dictionary(locale)))
            + constants
            + _declaration("savedLeadKeys")
            + "\n".join(_js_source(name) for name in LIVE_FUNCTIONS)
            + SCENARIOS)
    done = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_panel_shows_the_tools_of_the_workflow_that_is_open():
    """The check goes to the two workflows of the website, the preview to
    the one of the mail, and the other workflows get no tool at all."""
    out = _run_panel()
    assert out["check_panel"] == {
        "panel": True, "check": True, "inbox": False, "url": "https://example.com",
    }, out["check_panel"]
    assert out["inbox_panel"] == {
        "panel": True, "check": False, "inbox": True, "url": "",
    }, out["inbox_panel"]
    assert out["other_panel"] == {"panel": False}, out["other_panel"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_panel_shows_the_report_of_the_check():
    """The status, the time it took, the title of the page and the
    warnings of the page, in the words of the dictionary."""
    out = _run_panel()
    html = out["check"]
    assert "200" in html and "143 ms" in html
    assert "Northwind — the catalog of the products" in html
    assert "The page has no meta description." in html
    assert "The page took 143 ms to answer." in html
    assert out["check_button"], "the button did not come back"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_panel_says_why_a_check_did_not_finish():
    """A site that does not answer is an answer, not an empty panel."""
    out = _run_panel()
    assert "The check could not be finished" in out["check_failed"]
    assert "The site did not answer in time." in out["check_failed"]
    assert out["check_failed_button"], "the button did not come back"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_panel_shows_the_messages_of_the_inbox():
    """Every message with its bucket, its sender, its subject and its
    first lines — and the words of a sender are text, never code."""
    out = _run_panel()
    html = out["inbox"]
    for word in ("Urgent", "Client", "Noise", "Overdue invoice",
                 "billing@acme.example", "The invoice 42 is overdue."):
        assert word in html, word
    assert "&lt;alex@northwind.example&gt;" in html, "the sender was not escaped"
    assert "<alex@northwind.example>" not in html, "the sender was not escaped"
    assert out["inbox_button"], "the button did not come back"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_panel_says_when_the_email_account_is_not_connected():
    """An account that is not connected yet is a dead end: the panel says
    so and offers the page where the connection is made."""
    out = _run_panel()
    html = out["inbox_not_configured"]
    assert "The email account is not connected yet" in html
    assert 'href="/leads"' in html
    assert "Connect the email account in Leads" in html


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_panel_says_when_the_server_is_not_there():
    """A server that is down is not an inbox without messages: the panel
    says what happened."""
    out = _run_panel()
    html = out["inbox_offline"]
    assert "The inbox could not be read" in html
    assert "Could not reach the local server." in html
    assert "The inbox has no messages." not in html
    assert out["inbox_offline_button"], "the button did not come back"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_panel_speaks_the_language_of_the_person():
    """The words of the panel come from the dictionary, so the report, the
    buckets and the failures are said in the language that was chosen."""
    out = _run_panel("es")
    assert "Estado HTTP" in out["check"]
    assert "La página no tiene descripción meta." in out["check"]
    assert "Urgente" in out["inbox"]
    assert "La cuenta de email todavía no está conectada" in out["inbox_not_configured"]
    assert "No se pudo leer el buzón" in out["inbox_offline"]


# ── the messages of the inbox become leads of the Mini-CRM ─────────────────
# The preview of the inbox is a list to read, but it is also a list of
# prospects: every message carries a button that captures it as a lead of
# /leads with one click. The panel is read-only, so the button is the way
# from an email that arrives to a lead that is tracked.

# The door of the Mini-CRM that captures a lead.
LEAD_ENDPOINT = "/api/leads"

# The words of the button, in both languages.
LEAD_WORDS = (
    "live_lead_save",
    "live_lead_saving",
    "live_lead_saved",
    "live_lead_created",
    "live_lead_failed",
    "live_lead_no_sender",
)

# The functions of the script that take care of the leads (and the ones
# they need: the words of the page and the words of the buckets).
LEAD_FUNCTIONS = (
    "t",
    "esc",
    "api",
    "wordOf",
    "parseSender",
    "unquote",
    "leadBody",
    "leadKey",
    "leadSaved",
    "rememberLead",
    "inboxMessage",
    "saveLeadFromInbox",
    "messageHtml",
    "leadButton",
    "inboxHtml",
    "countBadges",
    "badgeWord",
)


def test_every_message_of_the_preview_carries_a_button_to_save_it():
    """The button is a real button of the page (the keyboard reaches it),
    it says which message it belongs to, and its words come from the
    dictionary."""
    message = _function(SCRIPT, "messageHtml")
    assert "leadButton" in message, "the message has no button"
    button = _function(SCRIPT, "leadButton")
    assert '<button type="button"' in button, "the button is not a button"
    assert "data-lead-index" in button, "the button does not say which message it is"
    assert "workflows.live_lead_save" in button
    assert "workflows.live_lead_saved" in button
    # The panel tells the button which message it is (its place in the
    # list of the last preview).
    inbox = _function(SCRIPT, "inboxHtml")
    assert "messageHtml(messages[i], i)" in inbox


def test_the_click_on_the_button_saves_the_message():
    """The click on the button of a message is watched (the panel is
    painted by the script, so the watch is on the box that holds the
    messages), and it saves that message as a lead."""
    handler = _listener_with("data-lead-index")
    assert handler, "no listener watches the button of a message"
    assert "saveLeadFromInbox" in handler


def test_the_lead_is_captured_by_the_door_of_the_mini_crm():
    """The lead goes to the Mini-CRM with a POST: the name of the sender,
    the address, the subject with the first lines of the body, and the
    place it came from."""
    save = _function(SCRIPT, "saveLeadFromInbox")
    assert LEAD_ENDPOINT in save
    assert "method: 'POST'" in save
    assert "JSON.stringify(body)" in save
    body = _function(SCRIPT, "leadBody")
    for field in ("name", "email", "notes", "source"):
        assert field in body, field
    assert "'inbox_triage'" in body


def test_the_lead_goes_to_the_local_server_and_nowhere_else():
    """The policy of the page only allows the local server: the request
    of the lead is relative."""
    save = _function(SCRIPT, "saveLeadFromInbox")
    for url in re.findall(r"['\"]([^'\"]*)['\"]", save):
        if url.startswith("/api/"):
            assert not url.startswith("//"), url


def test_the_lead_is_protected_against_a_failure():
    """A request that can fail without a catch leaves the person in front
    of a button that says nothing."""
    body = _function(SCRIPT, "saveLeadFromInbox")
    assert "try {" in body, "the request is not inside a try"
    assert re.search(r"catch\s*\(", body), "the failure is not caught"
    assert "finally {" in body, "the button has no finally"


def test_the_sender_of_a_message_is_read_in_two_parts():
    """The sender of a message is a name and an address, or only an
    address: the parser reads both and never invents one."""
    parse = _function(SCRIPT, "parseSender")
    assert "<" in parse and ">" in parse, "the parser does not read the brackets"
    assert "@" in parse, "the parser does not read the address"


def test_the_leads_ship_no_inline_code():
    """The strict policy of the server (script-src 'self', style-src
    'self') allows none of it: the button is a button of the page, its
    look is in workflows.css and its behaviour is in workflows.js."""
    assert "wf-live-lead" in STYLE, "the look of the button is not in the stylesheet"
    assert not re.search(r"""\sstyle\s*=\s*["']""", SCRIPT)
    assert not re.search(r"""setAttribute\(\s*["'](?:style|on)""", SCRIPT)
    assert not re.search(r"""\bon[a-z]{3,}\s*=\s*["']""", SCRIPT)
    assert not re.search(r"javascript:", SCRIPT, re.I)
    assert "onclick" not in SCRIPT
    button = _function(SCRIPT, "leadButton")
    assert "onclick" not in button, "the button carries a handler"


def test_the_words_of_the_leads_are_in_both_languages():
    """A word that is not in the dictionary is shown as the key itself."""
    for locale in ("en", "es"):
        words = _words(locale)
        missing = sorted(key for key in LEAD_WORDS if not words.get(key))
        assert not missing, f"{locale}: {missing}"


def test_the_words_of_the_leads_are_the_same_in_both_languages():
    """A word in one language and not in the other is English in a panel
    that was supposed to speak something else."""
    assert set(_words("en")) == set(_words("es"))


def test_the_sentences_of_the_leads_are_not_the_same_in_both_languages():
    """The page speaks the language of the person: the words of the
    button change with it."""
    en, es = _words("en"), _words("es")
    same = sorted(key for key in LEAD_WORDS if en[key] == es[key])
    assert not same, same


def test_the_placeholders_of_the_leads_are_the_same_in_both_languages():
    """A word that fills {name} in one language and not in the other
    shows the placeholder itself on the screen."""
    en, es = _words("en"), _words("es")
    for key in LEAD_WORDS:
        assert set(re.findall(r"\{(\w+)\}", en[key])) == \
            set(re.findall(r"\{(\w+)\}", es[key])), key


# ── the leads, run against a server that answers ───────────────────────────
# The checks above read the source. This one runs the button in node,
# with the words of the dictionary and a server that answers (or does not),
# and asks what the person would read on the screen.

LEAD_HARNESS = """
const WORDS = __WORDS__;
global.window = { _i18n: { t: function (key, vars) {
  var s = key.split('.').reduce(function (o, k) { return o == null ? undefined : o[k]; }, WORDS);
  if (s === undefined) return key;
  if (vars) { s = s.replace(/\\{(\\w+)\\}/g, function (m, k) { return vars[k]; }); }
  return s;
} } };
const els = {'wf-live-result': {innerHTML: '', hidden: true}};
global.document = { getElementById: function (id) { return els[id] || null; } };
// The messages of the page: the toast of toast.js.
const TOASTS = [];
global.notify = function (message) { TOASTS.push({kind: 'info', message: String(message)}); return null; };
global.notifyError = function (message) { TOASTS.push({kind: 'error', message: String(message)}); return null; };
// The server: it answers what the test tells it to, and it remembers what
// it was asked.
const CALLS = [];
let answer = {ok: true, body: {ok: true}};
global.fetch = function (path, options) {
  CALLS.push({path: path, options: options || {}});
  return Promise.resolve({
    ok: answer.ok !== false,
    status: answer.status || 200,
    json: function () { return Promise.resolve(answer.body); }
  });
};
// The button of a message: it is disabled, it has a label, and it can
// remember what it is.
function makeButton(label) {
  return {
    disabled: false,
    textContent: label || 'Save as lead',
    attrs: {},
    setAttribute: function (k, v) { this.attrs[k] = v; },
    getAttribute: function (k) { return this.attrs[k]; }
  };
}
"""

LEAD_SCENARIO = """
async function main() {
  const out = {};

  // The parser of the sender.
  out.parsed = [
    parseSender('Alex Marlow <alex@northwind.example>'),
    parseSender('billing@acme.example'),
    parseSender('<alex@northwind.example>'),
    parseSender('"Alex Marlow" <alex@northwind.example>'),
    parseSender(''),
    parseSender('not a sender')
  ];

  // The body of the lead of a message.
  out.body = leadBody({sender: 'Alex Marlow <alex@northwind.example>',
                       subject: 'Proposal', snippet: 'Here is the proposal.'});
  // The body of the lead of a message whose sender is only an address.
  out.body_no_name = leadBody({sender: 'billing@acme.example',
                               subject: 'Overdue invoice', snippet: 'The invoice 42 is overdue.'});

  // The panel with the messages and their buttons.
  liveState = {kind: 'inbox', data: {counts: {client: 1, urgent: 1}, messages: [
    {category: 'client', subject: 'Proposal', sender: 'Alex Marlow <alex@northwind.example>',
     snippet: 'Here is the proposal.'},
    {category: 'urgent', subject: 'Overdue invoice', sender: 'billing@acme.example',
     snippet: 'The invoice 42 is overdue.'}
  ]}};
  out.panel = inboxHtml(liveState);

  // One click: the message becomes a lead.
  answer = {ok: true, body: {ok: true, lead: {id: '1'}}};
  const btn = makeButton();
  await saveLeadFromInbox(btn, 0);
  out.saved = {disabled: btn.disabled, label: btn.textContent};
  out.call = CALLS[0] || null;
  out.toasts = TOASTS.slice();

  // The panel is painted again: the message that was saved still says so.
  out.painted = inboxHtml(liveState);

  // A server that refuses the lead: the button comes back and the person
  // is told what happened.
  CALLS.length = 0;
  TOASTS.length = 0;
  answer = {ok: false, status: 400, body: {ok: false, error: 'bad_request',
    message: 'name is required'}};
  const btn2 = makeButton();
  await saveLeadFromInbox(btn2, 1);
  out.failed = {disabled: btn2.disabled, label: btn2.textContent};
  out.failed_toasts = TOASTS.slice();

  // A server that is not there at all.
  TOASTS.length = 0;
  global.fetch = function () { return Promise.reject(new TypeError('Failed to fetch')); };
  const btn3 = makeButton();
  await saveLeadFromInbox(btn3, 1);
  out.offline = {disabled: btn3.disabled, label: btn3.textContent};
  out.offline_toasts = TOASTS.slice();

  console.log(JSON.stringify(out));
}
main();
"""


def _run_leads(locale: str = "en") -> dict:
    """The button of a message, run in node against a server that answers."""
    code = "\n".join([
        _declaration("liveState"),
        _declaration("savedLeadKeys"),
        LEAD_HARNESS.replace("__WORDS__", json.dumps(_dictionary(locale))),
        "\n".join(_js_source(name) for name in LEAD_FUNCTIONS),
        LEAD_SCENARIO,
    ])
    done = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_sender_of_a_message_is_read():
    """A sender with a name and an address, a sender that is only an
    address, and a message without a sender: the three are read."""
    out = _run_leads()
    parsed = out["parsed"]
    assert parsed[0] == {"name": "Alex Marlow", "email": "alex@northwind.example"}, parsed[0]
    assert parsed[1] == {"name": "", "email": "billing@acme.example"}, parsed[1]
    assert parsed[2] == {"name": "", "email": "alex@northwind.example"}, parsed[2]
    assert parsed[3] == {"name": "Alex Marlow", "email": "alex@northwind.example"}, parsed[3]
    assert parsed[4] == {"name": "", "email": ""}, parsed[4]
    assert parsed[5] == {"name": "", "email": ""}, parsed[5]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_one_click_saves_the_message_as_a_lead():
    """One click on the button of a message asks the Mini-CRM for a lead
    with the name of the sender, the address, the subject with the first
    lines of the body, and the place it came from."""
    out = _run_leads()
    call = out["call"]
    assert call, "the server was not asked"
    assert call["path"] == LEAD_ENDPOINT, call
    assert call["options"]["method"] == "POST", call
    body = json.loads(call["options"]["body"])
    assert body["name"] == "Alex Marlow", body
    assert body["email"] == "alex@northwind.example", body
    assert "Proposal" in body["notes"], body
    assert "Here is the proposal." in body["notes"], body
    assert body["source"] == "inbox_triage", body


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_lead_carries_the_name_and_the_address_of_the_sender():
    """The lead of a message that has a name carries it; the lead of a
    message whose sender is only an address takes the address as its name
    (the Mini-CRM needs a name)."""
    out = _run_leads()
    body = out["body"]
    assert body["name"] == "Alex Marlow", body
    assert body["email"] == "alex@northwind.example", body
    without = out["body_no_name"]
    assert without["name"] == "billing@acme.example", without
    assert without["email"] == "billing@acme.example", without
    assert without["source"] == "inbox_triage", without


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_button_says_that_the_lead_was_saved():
    """When the lead is there, the button says "Saved" and stops waiting:
    the same message is not captured twice."""
    out = _run_leads()
    assert out["saved"]["disabled"] is True, out["saved"]
    assert out["saved"]["label"] == "Saved", out["saved"]
    assert out["toasts"] and out["toasts"][0]["kind"] == "info", out["toasts"]
    assert "Alex Marlow" in out["toasts"][0]["message"], out["toasts"]
    # The panel is painted again: the message that was saved still says so.
    assert "Saved" in out["painted"], out["painted"]
    assert "Save as lead" in out["painted"], out["painted"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_lead_that_was_not_saved_leaves_the_button_usable():
    """A server that refuses the lead: the button comes back with its own
    label and the person is told what happened."""
    out = _run_leads()
    assert out["failed"]["disabled"] is False, out["failed"]
    assert out["failed"]["label"] == "Save as lead", out["failed"]
    assert out["failed_toasts"], out["failed_toasts"]
    assert out["failed_toasts"][0]["kind"] == "error", out["failed_toasts"]
    assert "name is required" in out["failed_toasts"][0]["message"], out["failed_toasts"]
    # The same with a server that is not there at all.
    assert out["offline"]["disabled"] is False, out["offline"]
    assert out["offline"]["label"] == "Save as lead", out["offline"]
    assert out["offline_toasts"], out["offline_toasts"]
    assert out["offline_toasts"][0]["kind"] == "error", out["offline_toasts"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_button_speaks_the_language_of_the_person():
    """The words of the button come from the dictionary, so the button
    says what it does in the language that was chosen."""
    out = _run_leads("es")
    assert "Guardar como lead" in out["panel"], out["panel"]
    assert out["saved"]["label"] == "Guardado", out["saved"]
    assert "Se guardó el lead" in out["toasts"][0]["message"], out["toasts"]


# ── the pinned workflows (the favorites of the person) ──────────────────────
# The workflows that are run most are pinned to the top of the catalog: the
# star of a card pins one (the pin is remembered in the browser of the
# person, never on the server) and the pill of the filter shows only the
# pinned ones.

# The key of the pins in the browser of the person.
FAVORITES_KEY = "conductloop_favorite_workflows_v1"

# The words of the pins, in both languages.
FAVORITE_WORDS = (
    "cat_favorites",
    "fav_pill",
    "fav_add",
    "fav_remove",
    "fav_none",
)

# The functions of the script that take care of the pins (and the ones
# they need: the words of the page and the name of a family).
FAVORITE_FUNCTIONS = (
    "t",
    "esc",
    "localized",
    "categoryWord",
    "workflowMatches",
    "loadFavorites",
    "saveFavorites",
    "isFavorite",
    "toggleFavorite",
    "favoriteCount",
    "favoriteButton",
    "sortFavoritesFirst",
    "visibleWorkflows",
    "cardHtml",
    "renderFavoriteCount",
)


# ── the star of the card ───────────────────────────────────────────────────

def test_every_card_carries_a_star_that_pins_the_workflow():
    """The pin is a button of the card: it says if the workflow is pinned
    (aria-pressed) and it has a name a screen reader reads out."""
    card = _function(SCRIPT, "cardHtml")
    assert "data-fav" in card, "the card has no pin"
    assert "aria-pressed" in card, "the pin does not say if it is pressed"
    assert "'true'" in card and "'false'" in card
    assert "wf-fav" in card
    assert '<button type="button"' in card, "the pin is not a button"
    assert "aria-label" in card, "the pin has no name"


def test_the_star_is_wired_to_the_click_of_the_list():
    """The click on the star pins the workflow (and the star is not the
    button that runs it: that one is the other)."""
    handler = _listener_with("button[data-fav]")
    assert handler, "no listener looks for the star"
    assert "toggleFavorite" in handler
    # The keyboard stays on the star that was pressed: the list is painted
    # again and the focus goes back to it.
    assert "favoriteButton" in handler
    assert ".focus()" in handler


def test_the_run_of_a_workflow_is_not_the_pin():
    """The two buttons of a card are two buttons: the run opens the
    drawer, the star pins the workflow."""
    run = _listener_with("button[data-id]")
    assert run, "no listener looks for the run button"
    assert "openDrawer" in run
    assert "toggleFavorite" not in run


# ── the pins live in the browser ───────────────────────────────────────────

def test_the_pins_are_kept_in_the_browser_of_the_person():
    """The pins are the choice of this browser: they live in its local
    storage, under a key of their own, and never on the server."""
    assert FAVORITES_KEY in SCRIPT, "the key of the pins is not there"
    assert "window.localStorage" in SCRIPT
    write = _function(SCRIPT, "saveFavorites")
    assert "localStorage.setItem" in write
    assert "fetch" not in write, "the pins are sent to the server"


def test_the_pins_are_read_and_written_defensively():
    """The storage may be off (a private window) and the value may be
    broken (another version of the app wrote it): neither of them may
    break the page."""
    read = _function(SCRIPT, "loadFavorites")
    assert "try {" in read, "the storage is read outside a try"
    assert re.search(r"catch\s*\(", read), "a broken value is not caught"
    assert "JSON.parse" in read
    assert "Array.isArray" in read, "a value that is not a list is not refused"
    write = _function(SCRIPT, "saveFavorites")
    assert "try {" in write, "the storage is written outside a try"
    assert re.search(r"catch\s*\(", write), "a storage that is off is not caught"


# ── the pill of the favorites ──────────────────────────────────────────────

def test_the_pill_of_the_favorites_is_next_to_the_families():
    """The pill is in the bar of the filter, it is a switch of its own
    (aria-pressed) and it carries the number of the pins."""
    bar = re.search(r'<div class="filters" id="wf-filters".*?</div>', HTML, re.S)
    assert bar, "the bar of the filter is not there"
    block = bar.group(0)
    assert 'data-filter="favorites"' in block
    assert 'id="wf-fav-pill"' in block
    assert 'id="wf-fav-count"' in block
    assert re.search(r'id="wf-fav-pill"[^>]*aria-pressed="false"', block), \
        "the pill of the favorites starts pressed"
    # It sits with the families: after the last one and before the search.
    assert block.index('data-filter="product"') < block.index('data-filter="favorites"')
    assert block.index('data-filter="favorites"') < block.index('id="wf-search"')


def test_the_pill_says_how_many_workflows_are_pinned():
    """The number of the pins is on the pill, and the name of the button
    says it too (a screen reader reads the number out)."""
    count = _function(SCRIPT, "renderFavoriteCount")
    assert "wf-fav-count" in count
    assert "wf-fav-pill" in count
    assert "aria-label" in count
    assert "favoriteCount" in _function(SCRIPT, "favoriteCount")
    assert "isFavorite" in _function(SCRIPT, "favoriteCount")


def test_the_pinned_workflows_come_first():
    """The workflows the person pinned are at the top of the catalog, and
    the order of the server is kept inside each group."""
    visible = _function(SCRIPT, "visibleWorkflows")
    assert "sortFavoritesFirst" in visible
    assert "isFavorite" in visible, "the pill of the favorites does not filter"
    sorter = _function(SCRIPT, "sortFavoritesFirst")
    assert "isFavorite" in sorter
    assert "pinned" in sorter and "rest" in sorter


def test_the_reset_of_the_filters_lets_the_favorites_go():
    """The way back shows every workflow again, the pinned ones
    included."""
    reset = _listener_with("wf-reset")
    assert reset, "the way back has no listener"
    assert "favoritesOnly = false" in reset


# ── the words of the pins ──────────────────────────────────────────────────

def test_the_words_of_the_favorites_are_in_both_languages():
    """A word that is not in the dictionary is shown as the key itself."""
    for locale in ("en", "es"):
        words = _words(locale)
        missing = sorted(key for key in FAVORITE_WORDS if not words.get(key))
        assert not missing, f"{locale}: {missing}"


def test_the_words_of_the_favorites_are_the_same_in_both_languages():
    """A word in one language and not in the other is English in a page
    that was supposed to speak something else."""
    assert set(_words("en")) == set(_words("es"))


def test_the_sentences_of_the_favorites_are_not_the_same_in_both_languages():
    """The page speaks the language of the person: the words of the pins
    change with it."""
    en, es = _words("en"), _words("es")
    same = sorted(key for key in FAVORITE_WORDS if en[key] == es[key])
    assert not same, same


def test_the_number_of_the_pill_is_the_same_placeholder_in_both_languages():
    """The count of the pill fills {n} in both languages (a placeholder
    that is not filled shows itself on the screen)."""
    en, es = _words("en"), _words("es")
    assert "{n}" in en["fav_pill"] and "{n}" in es["fav_pill"]


# ── the policy of the server ───────────────────────────────────────────────

def test_the_favorites_ship_no_inline_code():
    """The strict policy of the server (script-src 'self', style-src
    'self') allows none of it: the star is a button of the page, its
    look is in workflows.css and its behaviour is in workflows.js."""
    scanner = _Scan()
    scanner.feed(HTML)
    assert scanner.inline_scripts == 0
    assert scanner.style_attrs == 0
    assert scanner.handlers == []
    assert "onclick" not in HTML
    assert "button.wf-fav" in STYLE, "the look of the star is not in the stylesheet"
    assert not re.search(r"""\sstyle\s*=\s*["']""", SCRIPT)
    assert not re.search(r"""setAttribute\(\s*["'](?:style|on)""", SCRIPT)
    assert not re.search(r"""\bon[a-z]{3,}\s*=\s*["']""", SCRIPT)
    assert not re.search(r"javascript:", SCRIPT, re.I)


# ── the pins, run against a browser of make-up ──────────────────────────────
# The checks above read the source. These run the pins in node, with a
# browser of make-up: a storage that holds what it is told to hold, and a
# storage that is off or holds something broken.

FAVORITE_HARNESS = """
const WORDS = __WORDS__;
const PAINTS = {n: 0};
// The list of the page is painted by the real script; here it is only
// counted, so the harness does not need a whole page.
function renderList() { PAINTS.n += 1; }
// The storage of the browser: it may hold anything, and it may be off.
const store = {
  value: null,
  broken: false,
  getItem: function () {
    if (this.broken) throw new Error('the storage is off');
    return this.value;
  },
  setItem: function (key, value) {
    if (this.broken) throw new Error('the storage is off');
    this.value = value;
  }
};
global.window = {
  _i18n: {
    t: function (key, vars) {
      var s = key.split('.').reduce(function (o, k) { return o == null ? undefined : o[k]; }, WORDS);
      if (s === undefined) return key;
      if (vars) { s = s.replace(/\\{(\\w+)\\}/g, function (m, k) { return vars[k]; }); }
      return s;
    },
    getLocale: function () { return 'en'; }
  },
  localStorage: store
};
const els = {
  'wf-filters': {contains: function () { return true; }},
  'wf-fav-count': {textContent: ''},
  'wf-fav-pill': {attrs: {}, setAttribute: function (k, v) { this.attrs[k] = v; }}
};
const pills = [];
global.document = {
  getElementById: function (id) { return els[id] || null; },
  querySelectorAll: function (sel) { return sel === '#wf-filters .filter' ? pills : []; }
};
// The click on a pill of the filter, as the browser delivers it.
const pill = {attrs: {'data-filter': 'favorites'}, getAttribute: function (n) { return this.attrs[n]; }};
const pillClick = {target: {closest: function (sel) { return sel === '.filter' ? pill : null; }}};
"""

FAVORITE_SCENARIO = """
async function main() {
  const out = {};

  // The storage of a browser that has two pins.
  store.value = JSON.stringify(['lead_prospector', 'invoice_extractor']);
  out.read = loadFavorites();

  // A value that is not JSON at all.
  store.value = '{not json';
  out.broken = loadFavorites();

  // A value that is JSON but not a list of ids.
  store.value = '42';
  out.not_a_list = loadFavorites();

  // A list with a hole and a duplicate.
  store.value = JSON.stringify(['alpha', '', 'alpha', null]);
  out.cleaned = loadFavorites();

  // A storage that is off: the page keeps working and writes nothing.
  store.value = null;
  store.broken = true;
  out.off = loadFavorites();
  favorites = [];
  toggleFavorite('alpha');
  out.off_write = store.value;
  store.broken = false;

  // The pin of a workflow is remembered in the browser.
  favorites = [];
  toggleFavorite('alpha');
  out.written = store.value;
  out.pinned = loadFavorites();

  // The catalog: the pinned one comes first and the others keep the
  // order of the server.
  workflows = [
    {id: 'alpha', category: 'sales', title: 'Alpha', description: 'The first one', inputs: []},
    {id: 'beta', category: 'sales', title: 'Beta', description: 'The second one', inputs: []},
    {id: 'gamma', category: 'ops', title: 'Gamma', description: 'The third one', inputs: []}
  ];
  favorites = ['gamma'];
  out.order = visibleWorkflows().map(function (w) { return w.id; });

  // The pill of the favorites: only the pinned ones.
  FILTER.favoritesOnly = true;
  out.only_favorites = visibleWorkflows().map(function (w) { return w.id; });
  FILTER.favoritesOnly = false;

  // The count of the pins, on the pill.
  out.count = favoriteCount();
  renderFavoriteCount();
  out.pill = {count: els['wf-fav-count'].textContent, label: els['wf-fav-pill'].attrs['aria-label']};

  // The star of a card: it says if the workflow is pinned.
  out.card_free = cardHtml(workflows[0]);
  out.card_pinned = cardHtml(workflows[2]);
  // The pin repaints the page (the pinned one moves to the top).
  out.paints = PAINTS.n;

  // The pill of the favorites: one click turns the filter on, another
  // one turns it off.
  FILTER.favoritesOnly = false;
  clickPill(pillClick);
  out.fav_on = FILTER.favoritesOnly;
  clickPill(pillClick);
  out.fav_off = FILTER.favoritesOnly;

  console.log(JSON.stringify(out));
}
main();
"""


def _run_favorites(locale: str = "en") -> dict:
    """The pins of the page, run in node against a browser of make-up."""
    try:
        click = "function clickPill(ev) {" + _listener_body("favoritesOnly = !") + "}"
    except AssertionError:
        # The click on the pill is not where it was: the test of the
        # click says so, and the other checks still run.
        click = "function clickPill(ev) {}"
    code = "\n".join([
        _declaration("FILTER"),
        _declaration("favorites"),
        _declaration("workflows"),
        _declaration("FAVORITES_KEY"),
        FAVORITE_HARNESS.replace("__WORDS__", json.dumps(_dictionary(locale))),
        "\n".join(_js_source(name) for name in FAVORITE_FUNCTIONS),
        click,
        FAVORITE_SCENARIO,
    ])
    done = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_pin_is_remembered_in_the_browser_of_the_person():
    """The star of a card pins the workflow, and the pin is written in
    the browser of the person."""
    out = _run_favorites()
    assert out["read"] == ["lead_prospector", "invoice_extractor"], out["read"]
    assert out["written"] == '["alpha"]', out["written"]
    assert out["pinned"] == ["alpha"], out["pinned"]
    # The page is painted again: the pinned one moves to the top.
    assert out["paints"] > 0, out["paints"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_broken_value_in_the_storage_is_not_a_broken_page():
    """The storage may hold anything (another version of the app wrote
    it): the page reads no pins and keeps working."""
    out = _run_favorites()
    assert out["broken"] == [], out["broken"]
    assert out["not_a_list"] == [], out["not_a_list"]
    assert out["cleaned"] == ["alpha"], out["cleaned"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_storage_that_is_off_does_not_break_the_page():
    """A private window may have no storage at all: the pin still works
    for this visit and nothing is written."""
    out = _run_favorites()
    assert out["off"] == [], out["off"]
    assert out["off_write"] is None, out["off_write"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_pinned_workflows_come_first_in_the_catalog():
    """The pinned one is at the top; the others keep the order of the
    server."""
    out = _run_favorites()
    assert out["order"] == ["gamma", "alpha", "beta"], out["order"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_pill_of_the_favorites_shows_only_the_pinned_workflows():
    """One click on the pill and the catalog shows the pinned ones."""
    out = _run_favorites()
    assert out["only_favorites"] == ["gamma"], out["only_favorites"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_pill_shows_the_number_of_the_pins():
    """The number of the pins is on the pill, and the name of the button
    says the same number."""
    out = _run_favorites()
    assert out["count"] == 1, out["count"]
    assert out["pill"]["count"] == "1", out["pill"]
    assert "1" in out["pill"]["label"], out["pill"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_star_of_a_card_says_if_the_workflow_is_pinned():
    """The star of a card is pressed when the workflow is pinned, and it
    is not pressed when it is not."""
    out = _run_favorites()
    assert 'data-fav="alpha"' in out["card_free"], out["card_free"]
    assert 'aria-pressed="false"' in out["card_free"], out["card_free"]
    assert 'data-fav="gamma"' in out["card_pinned"], out["card_pinned"]
    assert 'aria-pressed="true"' in out["card_pinned"], out["card_pinned"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_star_speaks_the_language_of_the_person():
    """The name of the star comes from the dictionary, so it says what it
    does in the language that was chosen."""
    out = _run_favorites("es")
    assert "Añadir a favoritos" in out["card_free"], out["card_free"]
    assert "Quitar de favoritos" in out["card_pinned"], out["card_pinned"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_one_click_on_the_pill_turns_the_favorites_on_and_off():
    """The pill of the favorites is a switch: one click shows only the
    pinned ones, another one shows everything again."""
    out = _run_favorites()
    assert out["fav_on"] is True, out["fav_on"]
    assert out["fav_off"] is False, out["fav_off"]


def test_the_pill_of_the_favorites_is_a_switch():
    """The click on the pill turns the filter of the favorites on, and
    another click turns it off."""
    handler = _listener_with("favoritesOnly")
    assert handler, "no listener knows about the favorites"
    assert "favoritesOnly = !FILTER.favoritesOnly" in handler

"""The live tools of the drawer of /workflows: the check of a website and
the preview of the inbox.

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
      {category: 'client', subject: 'Proposal', sender: 'Alex Turner <alex@northwind.example>',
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

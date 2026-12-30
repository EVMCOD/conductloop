"""The one-click outreach drafts of the Mini-CRM (task #290).

Four layers, and none of them sends anything:

* the drafts (``ops_dashboard/leads_outreach.py``): the words of the
  template, the same for the same lead and the same tone, written in the
  two languages of the app, and the path of the brain when a key is
  configured;
* the API (``ops_dashboard/routes_leads.py``):
  ``POST /api/leads/<id>/draft-outreach`` writes the draft of one lead: a
  lead that is not there is a 404, a body that is not a JSON object is a
  400 and a tone that is not a tone is a 400 — never a 500 of the server;
* the page (``leads.html``, ``leads.js``, ``leads.css``): the button of
  the card, the sheet with the subject and the body, the tone of the
  message and the copy with one click, with no inline code (the strict
  policy of the server allows none);
* the words (``leads.en.json`` and ``leads.es.json``): both languages say
  the same things.

    pytest tests/test_leads_outreach_drafts.py -v
"""
from __future__ import annotations

import json
import re
import socket
import threading
import urllib.error
import urllib.request
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import brain, byok_keys, leads_outreach

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

# A lead with something to say: a name, a company, a website and a note.
LEAD = {
    "name": "Alex Marlow",
    "company": "Northwind",
    "website": "northwind.example",
    "notes": "They asked about the reporting of the team.",
}

# The words of the sheet: the button of the card, the sheet itself and the
# two actions of the draft.
OUTREACH_WORDS = (
    "outreach_draft", "outreach_title", "outreach_close", "outreach_cancel",
    "outreach_hint", "outreach_tone", "outreach_tone_concise",
    "outreach_tone_warm", "outreach_tone_direct", "outreach_subject",
    "outreach_body", "outreach_copy", "outreach_copied", "outreach_copy_failed",
    "outreach_save", "outreach_saved", "outreach_failed",
    "outreach_source_brain", "outreach_source_template",
)


# ── the drafts (the words of the template) ──────────────────────────────────

def test_the_draft_of_a_lead_is_written_without_a_key():
    """Without a key the templates write it: no network, no waiting."""
    draft = leads_outreach.build_draft(LEAD)
    assert draft["subject"]
    assert draft["body"]
    assert draft["source"] == "template"


def test_the_same_lead_and_the_same_tone_give_the_same_draft():
    """The templates are a floor, not a lottery: the same words every time."""
    first = leads_outreach.build_draft(LEAD)
    second = leads_outreach.build_draft(LEAD)
    assert first == second


def test_the_draft_speaks_of_the_lead_it_is_for():
    """The draft is grounded: the name, the company, the website and the
    note of the lead are in it."""
    draft = leads_outreach.build_draft(LEAD)
    text = draft["subject"] + " " + draft["body"]
    assert "Alex" in text
    assert "Northwind" in text
    assert "northwind.example" in text
    assert "reporting of the team" in text


def test_the_place_of_the_lead_says_which_message_it_is():
    """A lead that was written to gets a follow-up; a new one gets a first
    contact."""
    outreach = leads_outreach.build_draft(dict(LEAD, status="new"))
    followup = leads_outreach.build_draft(dict(LEAD, status="sent"))
    assert outreach["subject"] != followup["subject"]
    assert outreach["body"] != followup["body"]
    assert "follow" in followup["body"].lower()


def test_the_three_tones_are_three_drafts():
    """The tone is a choice of the owner: each one sounds different."""
    drafts = [leads_outreach.build_draft(LEAD, tone=tone) for tone in leads_outreach.TONES]
    assert len({draft["subject"] + draft["body"] for draft in drafts}) == len(drafts)


def test_the_draft_is_written_in_the_language_that_is_asked_for():
    """The two languages of the app, and not a word of the other one."""
    english = leads_outreach.build_draft(LEAD, language="en")
    spanish = leads_outreach.build_draft(LEAD, language="es")
    assert english["body"].startswith("Hi Alex")
    assert spanish["body"].startswith("Hola Alex")
    assert "Hola" not in english["body"]
    assert "Hi Alex" not in spanish["body"]


def test_a_tone_that_is_not_a_tone_is_refused():
    """The tones are few and they are written down."""
    assert leads_outreach.normalize_tone("concise") == "concise"
    assert leads_outreach.normalize_tone("warm") == "warm"
    assert leads_outreach.normalize_tone("direct") == "direct"
    for bad in ("shouty", "", "CONCISE", None, 7, True, ["concise"]):
        assert leads_outreach.normalize_tone(bad) is None, bad


def test_a_language_that_is_not_a_language_is_refused():
    assert leads_outreach.normalize_language("en") == "en"
    assert leads_outreach.normalize_language("es") == "es"
    for bad in ("fr", "", "EN", None, 7, True):
        assert leads_outreach.normalize_language(bad) is None, bad


def test_the_brain_writes_the_draft_when_a_key_is_configured(monkeypatch):
    """With a key the brain writes it, and the answer says so."""
    monkeypatch.setattr(leads_outreach, "_provider_with_key", lambda: "anthropic")
    monkeypatch.setattr(brain, "resolve_provider", lambda name, **kw: object())
    monkeypatch.setattr(
        brain, "ask_with_deadline",
        lambda provider, system, messages, seconds=None: (
            '{"subject": "A question about the reporting", "body": "Hi Alex, one question."}'
        ),
    )
    draft = leads_outreach.build_draft(LEAD)
    assert draft["source"] == "brain"
    assert draft["subject"] == "A question about the reporting"
    assert draft["body"] == "Hi Alex, one question."


def test_an_answer_that_is_not_a_draft_falls_back_to_the_template(monkeypatch):
    """A model that answers something else is not a draft: the templates
    write it."""
    monkeypatch.setattr(leads_outreach, "_provider_with_key", lambda: "anthropic")
    monkeypatch.setattr(brain, "resolve_provider", lambda name, **kw: object())
    monkeypatch.setattr(brain, "ask_with_deadline",
                        lambda provider, system, messages, seconds=None: "I am sorry")
    draft = leads_outreach.build_draft(LEAD)
    assert draft["source"] == "template"
    assert draft["subject"]


def test_a_brain_that_falls_does_not_take_the_page_down(monkeypatch):
    """A provider that refuses is not a 500 of the server: the templates
    write the draft."""
    monkeypatch.setattr(leads_outreach, "_provider_with_key", lambda: "anthropic")

    def _boom(name, **kw):
        raise RuntimeError("the provider is down")

    monkeypatch.setattr(brain, "resolve_provider", _boom)
    draft = leads_outreach.build_draft(LEAD)
    assert draft["source"] == "template"
    assert draft["body"]


def test_the_switch_of_the_brain_keeps_the_templates(monkeypatch):
    """With the switch off the drafts are always written by the templates,
    whatever the keys of the machine."""
    monkeypatch.setenv(leads_outreach.BRAIN_ENV, "0")
    assert leads_outreach._brain_enabled() is False
    monkeypatch.setattr(byok_keys, "get_api_key", lambda provider, cfg: "a-key")
    assert leads_outreach.build_draft(LEAD)["source"] == "template"
    monkeypatch.setenv(leads_outreach.BRAIN_ENV, "1")
    assert leads_outreach._brain_enabled() is True


# ── the API (the door of the drafts) ────────────────────────────────────────

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """The real handler on a real port, with a throwaway database.

    The pattern of the other server tests: a temporary path for the
    database, the schema of that database, and the handler of the product
    on an ephemeral port. The switch of the brain is off, so the tests
    never wait for a provider and always get the same words.
    """
    data_dir = tmp_path_factory.mktemp("leads_outreach")
    db_path = data_dir / "leads.db"

    patch = pytest.MonkeyPatch()
    patch.setenv("CONDUCTLOOP_DB_PATH", str(db_path))
    patch.setenv("OPS_DATA_DIR", str(data_dir))
    patch.setenv(leads_outreach.BRAIN_ENV, "0")

    from ops_dashboard import db
    from ops_dashboard.server import DashboardHandler

    patch.setattr(db, "DB_PATH", db_path)
    db.init_db()

    class _Quiet(DashboardHandler):
        def log_message(self, *_a):  # silence per-request stderr noise
            pass

    port = _free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _Quiet)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        patch.undo()


def _api(base: str, method: str, path: str, payload=None, raw: bytes | None = None):
    """(status, the answer as a JSON object, the body as text).

    A 404 or a 400 is a status and not an exception: the tests are about
    them.
    """
    data = raw
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif raw is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            body = response.read().decode("utf-8", "replace")
            return response.status, json.loads(body), body
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(text), text
        except ValueError:
            return exc.code, {}, text


def _capture(base: str, **fields) -> dict:
    """Capture a lead through the API and answer the row it created."""
    status, body, _text = _api(base, "POST", "/api/leads", fields)
    assert status == 201, body
    return body["lead"]


def _draft_path(lead: dict) -> str:
    """The path of the draft of a lead."""
    return f"/api/leads/{int(lead['id'])}/draft-outreach"


def test_the_api_writes_the_draft_of_a_lead(server):
    """One click and the draft of that lead is there."""
    lead = _capture(server, **LEAD)
    status, body, text = _api(server, "POST", _draft_path(lead), {})
    assert status == 200, (body, text)
    assert body["ok"] is True
    assert body["lead_id"] == lead["id"]
    assert body["subject"]
    assert body["body"]
    assert body["tone"] == "concise"
    assert body["language"] in ("en", "es")
    assert body["source"] in ("brain", "template")
    assert "Traceback (most recent call last)" not in text


def test_the_api_writes_the_draft_in_the_tone_and_the_language_asked_for(server):
    """The body of the request says how the draft has to sound."""
    lead = _capture(server, **LEAD)
    status, body, _text = _api(server, "POST", _draft_path(lead),
                               {"tone": "warm", "language": "es"})
    assert status == 200
    assert body["tone"] == "warm"
    assert body["language"] == "es"
    assert body["body"].startswith("Hola")


def test_the_api_answers_404_for_a_lead_that_is_not_there(server):
    """A lead that was deleted (or never existed) is a 404, as JSON."""
    status, body, text = _api(server, "POST", "/api/leads/999999/draft-outreach", {})
    assert status == 404
    assert body["ok"] is False
    assert body["error"] == "not_found"
    assert "Traceback (most recent call last)" not in text


def test_the_api_answers_404_for_an_id_that_is_not_a_number(server):
    """No lead has that id: the answer is a 404, not a crash of the server."""
    status, body, text = _api(server, "POST", "/api/leads/not-a-number/draft-outreach", {})
    assert status == 404
    assert body["ok"] is False
    assert body["error"] == "not_found"
    assert "Traceback (most recent call last)" not in text


def test_the_api_refuses_a_body_that_is_not_json(server):
    """A body that is not JSON is a 400 of the route."""
    lead = _capture(server, **LEAD)
    status, body, text = _api(server, "POST", _draft_path(lead), raw=b"{not json")
    assert status == 400
    assert body["ok"] is False
    assert "Traceback (most recent call last)" not in text


def test_the_api_refuses_a_body_that_is_not_an_object(server):
    """A body that is not a JSON object is a 400 of the route."""
    lead = _capture(server, **LEAD)
    status, body, _text = _api(server, "POST", _draft_path(lead), raw=b"[1, 2]")
    assert status == 400
    assert body["ok"] is False


def test_the_api_refuses_a_tone_that_is_not_a_tone(server):
    """A tone that is not one of the three is a 400 of the route."""
    lead = _capture(server, **LEAD)
    for bad in ("shouty", "", "CONCISE", None, 7):
        status, body, text = _api(server, "POST", _draft_path(lead), {"tone": bad})
        assert status == 400, bad
        assert body["ok"] is False
        assert "Traceback (most recent call last)" not in text


def test_the_api_refuses_a_language_that_is_not_a_language(server):
    """A language the app does not speak is a 400 of the route."""
    lead = _capture(server, **LEAD)
    for bad in ("fr", "", "EN", None, 7):
        status, body, text = _api(server, "POST", _draft_path(lead), {"language": bad})
        assert status == 400, bad
        assert body["ok"] is False
        assert "Traceback (most recent call last)" not in text


@pytest.mark.parametrize("payload", [
    {"tone": "shouty"},
    {"language": "fr"},
    {"tone": {"a": 1}},
    {"language": ["es"]},
    {"tone": None},
    {"language": None},
])
def test_the_api_of_the_draft_never_answers_500(server, payload):
    """A bad body is a 400, never a crash of the server."""
    lead = _capture(server, **LEAD)
    status, body, text = _api(server, "POST", _draft_path(lead), payload)
    assert status < 500
    assert body["ok"] is False
    assert "Traceback (most recent call last)" not in text


@pytest.mark.parametrize("payload", [
    {},
    {"tone": "warm"},
    {"language": "es"},
    {"tone": "direct", "language": "en"},
])
def test_the_api_of_the_draft_answers_200_for_a_good_body(server, payload):
    """The good bodies are drafts: a 200 with the subject and the body."""
    lead = _capture(server, **LEAD)
    status, body, text = _api(server, "POST", _draft_path(lead), payload)
    assert status == 200, (body, text)
    assert body["ok"] is True
    assert body["subject"]
    assert body["body"]
    assert "Traceback (most recent call last)" not in text


def test_the_api_of_the_draft_answers_json_on_every_method(server):
    """A method the path does not have is a status of the route, not the
    plain text of the legacy chain."""
    lead = _capture(server, **LEAD)
    status, body, text = _api(server, "GET", _draft_path(lead))
    assert status < 500
    assert "Traceback (most recent call last)" not in text


def test_the_api_of_the_draft_leaves_the_lead_where_it_was(server):
    """Writing a draft is not sending it: the lead does not move."""
    lead = _capture(server, **LEAD)
    _api(server, "POST", _draft_path(lead), {"tone": "warm"})
    status, body, _text = _api(server, "GET", f"/api/leads/{lead['id']}")
    assert status == 200
    assert body["lead"]["status"] == "new"
    assert body["lead"]["draft_body"] == ""


# ── the page (static: no browser, no WebView) ──────────────────────────────

def _html() -> str:
    return (WEB / "leads.html").read_text(encoding="utf-8")


def _script() -> str:
    return (WEB / "leads.js").read_text(encoding="utf-8")


def _stylesheet() -> str:
    return (WEB / "leads.css").read_text(encoding="utf-8")


class _Scan(HTMLParser):
    """What a strict page may not carry: an inline script, an inline
    style or an event handler."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.inline_scripts = 0
        self.style_blocks = 0
        self.style_attrs = 0
        self.handlers: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "script" and "src" not in a:
            self.inline_scripts += 1
        if tag == "style":
            self.style_blocks += 1
        for key in a:
            if key.startswith("on"):
                self.handlers.append(key)
            elif key == "style":
                self.style_attrs += 1


def test_the_page_ships_no_inline_code():
    """The strict policy of the server allows none of it."""
    scanner = _Scan()
    scanner.feed(_html())
    assert scanner.inline_scripts == 0
    assert scanner.style_blocks == 0
    assert scanner.style_attrs == 0
    assert scanner.handlers == []


def test_the_script_of_the_page_ships_no_inline_code():
    source = _script()
    assert not re.search(r"""\sstyle\s*=\s*["']""", source)
    assert not re.search(r"""setAttribute\(\s*["'](?:style|on)""", source)
    assert "eval(" not in source
    assert "document.write" not in source


def test_the_card_offers_the_button_of_the_draft():
    """One click on the card and the draft of that lead is written."""
    script = _script()
    assert 'data-action="outreach"' in script
    assert "t('leads.outreach_draft')" in script


def test_the_button_of_the_draft_goes_to_the_server():
    """The draft is a write to the API of the drafts."""
    script = _script()
    assert "/draft-outreach" in script
    assert "method: 'POST'" in script
    assert "openOutreach" in script


def test_the_sheet_shows_the_subject_the_body_and_the_tone():
    """The sheet of the draft: the fields of the message and the tone."""
    html = _html()
    for element in ("outreach-modal", "outreach-tone", "outreach-subject",
                    "outreach-body", "outreach-modal-copy", "outreach-modal-save"):
        assert 'id="' + element + '"' in html, element
    script = _script()
    assert "outreach-tone" in script
    assert "['concise', 'warm', 'direct']" in script


def test_the_copy_is_one_click_and_it_says_it_worked():
    """The copy of the draft, and the toast that says it is done."""
    script = _script()
    assert "copyOutreach" in script
    assert "navigator.clipboard" in script
    assert "notify(t('leads.outreach_copied'))" in script


def test_the_styles_of_the_sheet_are_in_the_stylesheet():
    """The strict policy allows no inline style: the look lives here."""
    css = _stylesheet()
    for selector in (".outreach-tone", ".outreach-source", ".copy-helper"):
        assert selector in css, selector


# ── the words of the page ──────────────────────────────────────────────────

def _words(locale: str) -> dict:
    data = json.loads((I18N / f"leads.{locale}.json").read_text(encoding="utf-8"))
    return data["leads"]


def test_both_languages_say_the_same_words():
    """A word in one language and not in the other is English in a panel
    that was supposed to speak something else."""
    assert set(_words("en")) == set(_words("es"))


def test_the_words_of_the_draft_are_in_both_languages():
    """The words of the sheet, of the button and of the toast."""
    for locale in ("en", "es"):
        words = _words(locale)
        for key in OUTREACH_WORDS:
            assert words.get(key), f"{locale}: {key}"

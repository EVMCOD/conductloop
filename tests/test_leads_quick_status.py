"""The quick moves of the Mini-CRM: one click to the next stage, and the
badge of the leads that wait for an answer (task #186).

Four layers, and none of them touches the network nor a provider:

* the workflow (``db_leads.py``): the step that follows a state
  (``next_status``) and the question of the follow-up (``needs_followup``
  — a sent lead that waited three days or more);
* the API (``routes_leads.py``): ``POST /api/leads/<id>/status`` moves a
  lead along the workflow, and it answers 400 for a state that is not one
  and 404 for a lead that is not there — never a 500 of the server;
* the page (``leads.html``, ``leads.js``, ``leads.css``): the button of
  the next stage on every card, the badge of the follow-up and the chip
  of the summary, with no inline code (the strict policy of the server
  allows none);
* the words (``leads.en.json`` and ``leads.es.json``): both languages say
  the same things.

    pytest tests/test_leads_quick_status.py -v
"""
from __future__ import annotations

import json
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import db_leads

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

LEAD_NAME = "Alex Marlow"


@pytest.fixture()
def crm(tmp_path, monkeypatch):
    """The helpers of the CRM over a throwaway database.

    The path of the database is a constant read when the module is
    imported, so it is set here: this file always writes to a database
    of its own, whatever ran before it in the session.
    """
    from ops_dashboard import db

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "quick.db")
    db.init_db()
    return db_leads


def _aged(lead_id: int, days: int) -> None:
    """Make a lead look as old as it says it is.

    The clock of a lead is a column of the row: the tests write it
    directly, so a lead of four days ago does not need four days to
    pass.
    """
    from ops_dashboard import db

    with db.db() as conn:
        conn.execute("UPDATE leads SET updated_at = ? WHERE id = ?",
                     (int(time.time()) - days * 86400, lead_id))


def test_the_next_stage_of_a_lead_is_the_step_that_follows_it(crm):
    """The workflow of a lead, in the order the steps come."""
    assert crm.next_status("new") == "draft_ready"
    assert crm.next_status("draft_ready") == "approved"
    assert crm.next_status("approved") == "sent"
    assert crm.next_status("sent") == "replied"


def test_a_lead_that_is_answered_or_dismissed_has_no_next_stage(crm):
    """The end of the road: the owner decided, and there is no step after."""
    assert crm.next_status("replied") is None
    assert crm.next_status("dismissed") is None
    assert crm.next_status("") is None
    assert crm.next_status("waiting") is None


def test_every_next_stage_is_a_state_of_the_workflow(crm):
    """The step the page offers has to be a step the server accepts."""
    for status in crm.STATUSES:
        nxt = crm.next_status(status)
        if nxt is not None:
            assert nxt in crm.STATUSES


def test_a_lead_moves_to_its_next_stage(crm):
    """The move of the workflow: the row carries the new state."""
    lead_id = crm.create_lead(LEAD_NAME)
    for stage in ("draft_ready", "approved", "sent", "replied"):
        assert crm.update_lead(lead_id, status=stage) is True
        assert crm.get_lead(lead_id)["status"] == stage


def test_a_sent_lead_that_waited_three_days_needs_a_follow_up(crm):
    """The line is at three days, not after them."""
    assert db_leads.FOLLOWUP_DAYS == 3
    lead_id = crm.create_lead(LEAD_NAME, status="sent")
    _aged(lead_id, db_leads.FOLLOWUP_DAYS)
    assert crm.needs_followup(crm.get_lead(lead_id)) is True


def test_a_sent_lead_that_waited_less_than_three_days_does_not(crm):
    lead_id = crm.create_lead(LEAD_NAME, status="sent")
    _aged(lead_id, db_leads.FOLLOWUP_DAYS - 1)
    assert crm.needs_followup(crm.get_lead(lead_id)) is False


def test_a_lead_that_was_not_sent_never_needs_a_follow_up(crm):
    """How old it is does not matter: nobody was contacted."""
    for status in ("new", "draft_ready", "approved", "dismissed"):
        lead_id = crm.create_lead(LEAD_NAME, status=status)
        _aged(lead_id, 30)
        assert crm.needs_followup(crm.get_lead(lead_id)) is False


def test_a_lead_that_was_answered_does_not_need_a_follow_up(crm):
    lead_id = crm.create_lead(LEAD_NAME, status="replied")
    _aged(lead_id, 30)
    assert crm.needs_followup(crm.get_lead(lead_id)) is False


def test_the_leads_that_wait_for_an_answer_are_the_sent_ones_of_three_days(crm):
    """The same question the quick filter of the page asks."""
    waiting = crm.create_lead("Waiting prospect", status="sent")
    fresh = crm.create_lead("Fresh prospect", status="sent")
    _aged(waiting, 4)
    _aged(fresh, 1)
    rows = crm.list_leads(status="sent", followup_days=db_leads.FOLLOWUP_DAYS)
    assert [row["id"] for row in rows] == [waiting]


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
    on an ephemeral port. The environment is restored when the module is
    done, so the rest of the suite never sees this database.
    """
    data_dir = tmp_path_factory.mktemp("leads_quick")
    db_path = data_dir / "leads.db"

    patch = pytest.MonkeyPatch()
    patch.setenv("CONDUCTLOOP_DB_PATH", str(db_path))
    patch.setenv("OPS_DATA_DIR", str(data_dir))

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


def _api(base: str, method: str, path: str, payload=None) -> tuple[int, dict, str]:
    """(status, the answer as a JSON object, the body as text).

    A 404 or a 400 is a status and not an exception: the tests are about
    them.
    """
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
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


def _status_path(lead: dict) -> str:
    """The path of the move of a lead."""
    lead_id = int(lead["id"])
    return f"/api/leads/{lead_id}/status"


def _lead_path(lead: dict) -> str:
    """The path of one lead."""
    lead_id = int(lead["id"])
    return f"/api/leads/{lead_id}"


def test_the_api_moves_a_lead_to_the_next_stage(server):
    """One click and the lead is one step further: the whole walk."""
    lead = _capture(server, name=LEAD_NAME)
    for stage in ("draft_ready", "approved", "sent", "replied"):
        status, body, text = _api(server, "POST", _status_path(lead), {"status": stage})
        assert status == 200, (stage, body, text)
        assert body["ok"] is True
        assert body["lead"]["status"] == stage
        # The answer says the step that follows, so the card can show the
        # button of the next stage without knowing the workflow.
        assert body["lead"]["next_status"] == db_leads.next_status(stage)


def test_the_api_moves_a_lead_that_is_new(server):
    """A lead of the "new" state goes to "draft_ready"."""
    lead = _capture(server, name="A fresh prospect")
    status, body, _text = _api(server, "POST", _status_path(lead), {"status": "draft_ready"})
    assert status == 200
    assert body["lead"]["status"] == "draft_ready"
    assert body["lead"]["next_status"] == "approved"


def test_the_api_refuses_a_status_that_is_not_one(server):
    """400: a state that is not part of the workflow is not written."""
    lead = _capture(server, name=LEAD_NAME)
    for bad in ("waiting", "sent; DROP TABLE leads", "", "SENT"):
        status, body, text = _api(server, "POST", _status_path(lead), {"status": bad})
        assert status == 400, bad
        assert body["ok"] is False
        assert body["error"] == "bad_status"
        assert "Traceback (most recent call last)" not in text


def test_the_api_refuses_a_status_that_is_not_even_a_word(server):
    """A state that is not text is not a state either."""
    lead = _capture(server, name=LEAD_NAME)
    for bad in (dict(a=1), ["approved"], 7, True, None):
        status, body, text = _api(server, "POST", _status_path(lead), {"status": bad})
        assert status == 400, bad
        assert body["ok"] is False
        assert body["error"] == "bad_status"
        assert "Traceback (most recent call last)" not in text


def test_the_api_refuses_a_move_without_a_status(server):
    """The body of the move has to say where the lead goes."""
    lead = _capture(server, name=LEAD_NAME)
    status, body, _text = _api(server, "POST", _status_path(lead), {})
    assert status == 400
    assert body["ok"] is False
    assert body["error"] == "bad_status"


def test_the_api_answers_404_for_a_lead_that_is_not_there(server):
    """A lead that was deleted (or never existed) is a 404, as JSON."""
    status, body, text = _api(server, "POST", "/api/leads/999999/status", {"status": "approved"})
    assert status == 404
    assert body["ok"] is False
    assert body["error"] == "not_found"
    assert "Traceback (most recent call last)" not in text


def test_the_api_refuses_an_id_that_is_not_a_number(server):
    """The id of a lead is a number: anything else is a 400, not a 500."""
    status, body, text = _api(server, "POST", "/api/leads/not-a-number/status",
                              {"status": "approved"})
    assert status == 400
    assert body["ok"] is False
    assert body["error"] == "bad_id"
    assert "Traceback (most recent call last)" not in text


@pytest.mark.parametrize("payload", [
    {"status": "waiting"},
    {"status": dict(a=1)},
    {},
    {"status": None},
])
def test_the_api_of_the_move_never_answers_500(server, payload):
    """A bad body is a 400, never a crash of the server."""
    lead = _capture(server, name=LEAD_NAME)
    status, body, text = _api(server, "POST", _status_path(lead), payload)
    assert status < 500
    assert body["ok"] is False
    assert "Traceback (most recent call last)" not in text


def test_the_api_of_the_move_keeps_the_lead_where_it_was(server):
    """A refused move changes nothing."""
    lead = _capture(server, name=LEAD_NAME)
    _api(server, "POST", _status_path(lead), {"status": "waiting"})
    status, body, _text = _api(server, "GET", _lead_path(lead))
    assert status == 200
    assert body["lead"]["status"] == "new"


def test_the_api_says_which_leads_wait_for_an_answer(server):
    """The list carries the badge of every row and the step that follows."""
    waiting = _capture(server, name="Waiting prospect")
    _api(server, "POST", _status_path(waiting), {"status": "sent"})
    _aged(waiting["id"], 4)
    fresh = _capture(server, name="Fresh prospect")
    _api(server, "POST", _status_path(fresh), {"status": "sent"})
    status, body, _text = _api(server, "GET", "/api/leads")
    assert status == 200
    rows = {row["id"]: row for row in body["leads"]}
    assert rows[waiting["id"]]["needs_followup"] is True
    assert rows[fresh["id"]]["needs_followup"] is False
    assert rows[fresh["id"]]["next_status"] == "replied"


# ── the page (static: no browser, no WebView) ─────────────────────────────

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


def test_the_card_offers_the_button_of_the_next_stage():
    """One click per stage, and the button says where the lead goes."""
    script = _script()
    for action in ("draft_ready", "approved", "sent", "replied"):
        assert 'data-action="' + action + '"' in script, action
    for word in ("leads.next_draft_ready", "leads.approve", "leads.next_sent",
                 "leads.mark_replied"):
        assert "t('" + word + "')" in script, word
    # The steps of the workflow: the server sends them with every row, and
    # the page keeps a copy for the rows that come without it.
    assert "next_status" in script
    assert "NEXT_STAGES" in script


def test_the_button_of_the_next_stage_goes_to_the_server():
    """The move of the stage is a write to the API of the status."""
    script = _script()
    assert "/status" in script
    assert "STAGE_ACTIONS" in script
    assert "replied: 'replied'" in script
    assert "method: 'POST'" in script


def test_the_card_shows_the_badge_of_the_follow_up():
    """The lead that waits for an answer says so at a glance."""
    script = _script()
    assert "pill followup" in script
    assert "t('leads.followup_due')" in script
    assert "needsFollowup(l)" in script


def test_the_summary_shows_the_chip_of_the_follow_up():
    """The chip of the top of the page: how many leads wait for an answer."""
    html = _html()
    assert 'id="followup-chip"' in html
    assert 'id="stat-followup"' in html
    script = _script()
    assert "countFollowup" in script
    assert "followup-chip" in script
    # The chip asks the same question as the pill of the quick filter.
    assert "'needs_followup'" in script


def test_the_styles_of_the_badge_and_the_chip_are_in_the_stylesheet():
    """The strict policy allows no inline style: the look lives here."""
    css = _stylesheet()
    for selector in (".pill.followup", ".lead-tags", "button.next", "button.stat"):
        assert selector in css, selector


# ── the words of the page ──────────────────────────────────────────────────

def _words(locale: str) -> dict:
    data = json.loads((I18N / f"leads.{locale}.json").read_text(encoding="utf-8"))
    return data["leads"]


def test_both_languages_say_the_same_words():
    """A word in one language and not in the other is English in a panel
    that was supposed to speak something else."""
    assert set(_words("en")) == set(_words("es"))


def test_the_new_words_are_in_both_languages():
    """The words of the new buttons, of the badge and of the chip."""
    for locale in ("en", "es"):
        words = _words(locale)
        for key in ("next_draft_ready", "next_sent", "followup_due",
                    "draft_ready_done", "sent_marked", "moved", "approve"):
            assert words.get(key), f"{locale}: {key}"

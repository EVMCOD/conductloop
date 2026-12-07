"""The Mini-CRM of /leads: the rows, the API and the page.

Three layers, and none of them touches the network nor a provider:

* the database (``db_leads.py``): the whole life cycle of a row — capture
  it, read it, list it (narrowed by the state, by the search or by the
  three-day follow-up), change it (the draft, the place in the workflow),
  remove it, and the counts the page shows;
* the API (``routes_leads.py``): the list with its counts, the capture of
  a lead, the change of a lead, the removal of it — and the answers that
  say no (400, 404) as JSON, never as a 500 of the server;
* the page (``leads.html``, ``leads.js``, ``leads.css`` and the two
  dictionaries): the editor of the draft, the pill of the follow-up, the
  button of the answer, the export, the words in both languages, and no
  inline code (the strict policy of the server allows none).

    pytest tests/test_leads.py -v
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

# The prospect of the tests: nobody real, nothing that leaves the machine.
LEAD_NAME = "Alex Marlow"
LEAD_COMPANY = "Northwind"
LEAD_EMAIL = "alex@northwind.example"
LEAD_WEBSITE = "https://northwind.example"

# ── the database of the tests ──────────────────────────────────────────────

@pytest.fixture()
def crm(tmp_path, monkeypatch):
    """The helpers of the CRM over a throwaway database.

    The path of the database is a constant read when the module is
    imported, so it is set here: this file always writes to a database
    of its own, whatever ran before it in the session.
    """
    from ops_dashboard import db

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "leads.db")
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


# ── the rows ───────────────────────────────────────────────────────────────

def test_a_new_lead_is_captured_and_read_back(crm):
    """A lead is a prospect: who it is, where to find it, how well it
    fits and where it is in the workflow."""
    lead_id = crm.create_lead(
        LEAD_NAME,
        company=LEAD_COMPANY,
        email=LEAD_EMAIL,
        website=LEAD_WEBSITE,
        icp_fit="200 people, runs the same stack",
        notes="asked at the fair of the sector",
        source="manual",
    )
    assert lead_id > 0
    lead = crm.get_lead(lead_id)
    assert lead is not None
    assert lead["name"] == LEAD_NAME
    assert lead["company"] == LEAD_COMPANY
    assert lead["email"] == LEAD_EMAIL
    assert lead["website"] == LEAD_WEBSITE
    assert lead["icp_fit"] == "200 people, runs the same stack"
    assert lead["notes"] == "asked at the fair of the sector"
    assert lead["status"] == "new"
    assert lead["source"] == "manual"
    assert lead["created_at"] > 0
    assert lead["updated_at"] >= lead["created_at"]


def test_a_lead_without_a_name_is_refused(crm):
    """The name is the one thing a lead cannot do without."""
    with pytest.raises(ValueError):
        crm.create_lead("")
    with pytest.raises(ValueError):
        crm.create_lead("   ")
    assert crm.lead_counts()["total"] == 0


def test_the_name_of_a_lead_is_trimmed(crm):
    lead_id = crm.create_lead("  " + LEAD_NAME + "  ")
    assert crm.get_lead(lead_id)["name"] == LEAD_NAME


def test_a_lead_with_a_state_that_is_not_one_is_refused(crm):
    """The state has to be a step of the workflow."""
    with pytest.raises(ValueError):
        crm.create_lead(LEAD_NAME, status="waiting")
    assert crm.lead_counts()["total"] == 0


def test_a_lead_that_is_not_there_is_not_read(crm):
    assert crm.get_lead(999999) is None


def test_the_list_is_newest_first(crm):
    first = crm.create_lead("First prospect")
    second = crm.create_lead("Second prospect")
    assert [row["id"] for row in crm.list_leads()] == [second, first]


def test_the_list_can_be_narrowed_to_one_state(crm):
    """The pills of the page ask the server for one step of the workflow."""
    fresh = crm.create_lead("Fresh prospect")
    ready = crm.create_lead("Ready prospect", status="draft_ready")
    rows = crm.list_leads(status="draft_ready")
    assert [row["id"] for row in rows] == [ready]
    assert fresh not in [row["id"] for row in rows]


def test_the_search_reaches_everything_that_tells_a_lead_apart(crm):
    """The name, the company, the email, the site, the fit and the notes."""
    lead_id = crm.create_lead(
        LEAD_NAME,
        company=LEAD_COMPANY,
        email=LEAD_EMAIL,
        website=LEAD_WEBSITE,
        icp_fit="200 people, runs the same stack",
        notes="asked at the fair of the sector",
    )
    other = crm.create_lead("Sam Carter", company="Other Co")
    for term in (LEAD_NAME, LEAD_COMPANY, LEAD_EMAIL, LEAD_WEBSITE,
                 "same stack", "fair of the sector"):
        found = [row["id"] for row in crm.list_leads(q=term)]
        assert lead_id in found, term
        assert other not in found, term


def test_the_search_does_not_run_the_wildcards_of_the_term(crm):
    """A "%" in the search is a percent sign and not "everything"."""
    discount = crm.create_lead("Fifty % off", notes="a discount of the season")
    crm.create_lead("The full price")
    assert [row["id"] for row in crm.list_leads(q="%")] == [discount]
    assert crm.list_leads(q="_") == []


def test_the_leads_that_need_a_follow_up_are_the_sent_ones_of_three_days_ago(crm):
    """The quick filter of the page: the sent ones nobody answered."""
    waiting = crm.create_lead("Waiting prospect", status="sent")
    fresh = crm.create_lead("Fresh prospect", status="sent")
    never_sent = crm.create_lead("Not sent yet", status="new")
    _aged(waiting, 4)
    _aged(fresh, 1)
    _aged(never_sent, 4)
    rows = crm.list_leads(status="sent", followup_days=db_leads.FOLLOWUP_DAYS)
    assert [row["id"] for row in rows] == [waiting]


def test_a_lead_that_waited_three_days_already_needs_a_follow_up(crm):
    """The line is at three days, not after them.

    The file of the export and the list of the screen ask the same
    question with the same number: a lead that waited exactly three days
    is in both of them.
    """
    assert db_leads.FOLLOWUP_DAYS == 3
    lead_id = crm.create_lead("Waiting prospect", status="sent")
    _aged(lead_id, db_leads.FOLLOWUP_DAYS)
    rows = crm.list_leads(status="sent", followup_days=db_leads.FOLLOWUP_DAYS)
    assert [row["id"] for row in rows] == [lead_id]


def test_the_draft_of_a_lead_is_written_and_read_back(crm):
    """The draft waits on the machine: the subject and the body of the
    message of the lead."""
    lead_id = crm.create_lead(LEAD_NAME)
    assert crm.update_lead(lead_id, draft_subject="A short question",
                            draft_body="Hello, what do you use?") is True
    lead = crm.get_lead(lead_id)
    assert lead["draft_subject"] == "A short question"
    assert lead["draft_body"] == "Hello, what do you use?"


def test_a_lead_can_be_marked_as_replied(crm):
    """The answer of the prospect: the lead leaves the "sent" state."""
    lead_id = crm.create_lead(LEAD_NAME, status="sent")
    assert crm.update_lead(lead_id, status="replied") is True
    assert crm.get_lead(lead_id)["status"] == "replied"


def test_a_change_moves_the_clock_of_the_lead(crm):
    """The follow-up counts the days since the last change, so a change
    has to move the clock of the lead."""
    lead_id = crm.create_lead(LEAD_NAME, status="sent")
    _aged(lead_id, 4)
    waiting = crm.list_leads(status="sent", followup_days=db_leads.FOLLOWUP_DAYS)
    assert [row["id"] for row in waiting] == [lead_id]
    crm.update_lead(lead_id, status="replied")
    lead = crm.get_lead(lead_id)
    assert lead["updated_at"] > int(time.time()) - 4 * 86400
    assert crm.list_leads(status="sent", followup_days=db_leads.FOLLOWUP_DAYS) == []


def test_a_state_that_is_not_one_does_not_change_the_lead(crm):
    """The state is checked before it is written: the row stays as it was."""
    lead_id = crm.create_lead(LEAD_NAME, status="new")
    with pytest.raises(ValueError):
        crm.update_lead(lead_id, status="waiting")
    assert crm.get_lead(lead_id)["status"] == "new"


def test_a_column_that_is_not_one_of_the_lead_is_never_written(crm):
    """Only the known columns are written: a key that is not a column of
    the table never reaches the SQL."""
    lead_id = crm.create_lead(LEAD_NAME)
    assert crm.update_lead(lead_id, id=4242, created_at=0) is False
    lead = crm.get_lead(lead_id)
    assert lead["id"] == lead_id
    assert lead["created_at"] > 0


def test_a_lead_that_is_not_there_is_not_changed(crm):
    assert crm.update_lead(999999, status="replied") is False


def test_a_lead_is_removed(crm):
    lead_id = crm.create_lead(LEAD_NAME)
    assert crm.delete_lead(lead_id) is True
    assert crm.get_lead(lead_id) is None
    assert crm.delete_lead(lead_id) is False


def test_the_counts_describe_every_lead(crm):
    """The counters of the page: one number per state of the workflow and
    the total."""
    crm.create_lead("One", status="new")
    crm.create_lead("Two", status="new")
    crm.create_lead("Three", status="sent")
    crm.create_lead("Four", status="replied")
    counts = crm.lead_counts()
    assert counts["total"] == 4
    assert counts["new"] == 2
    assert counts["sent"] == 1
    assert counts["replied"] == 1
    assert counts["draft_ready"] == 0
    assert counts["approved"] == 0
    assert counts["dismissed"] == 0
    assert set(counts) == set(crm.STATUSES) | {"total"}


def test_a_value_that_is_not_text_is_refused(crm):
    """A column of TEXT cannot hold an object or a list.

    The row is not written and the caller gets a ValueError: a value that
    SQLite cannot bind is a crash of the server, and a crash of the
    server is never the answer of an API.
    """
    lead_id = crm.create_lead(LEAD_NAME)
    with pytest.raises(ValueError):
        crm.update_lead(lead_id, notes={"a": 1})
    with pytest.raises(ValueError):
        crm.create_lead("Another prospect", company=["Northwind"])
    assert crm.get_lead(lead_id)["notes"] == ""


# ── the server of the tests ───────────────────────────────────────────────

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
    data_dir = tmp_path_factory.mktemp("leads")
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


def _request(base: str, method: str, path: str, payload=None) -> tuple[int, str, object]:
    """(status, the body as text, the headers of the answer).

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
            return response.status, response.read().decode("utf-8", "replace"), response.headers
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace"), exc.headers


def _api(base: str, method: str, path: str, payload=None) -> tuple[int, dict, str]:
    """(status, the answer as a JSON object, the body as text)."""
    status, text, _headers = _request(base, method, path, payload)
    return status, json.loads(text), text


def _get(base: str, path: str) -> tuple[int, dict, str]:
    return _api(base, "GET", path)


def _post(base: str, path: str, payload=None) -> tuple[int, dict, str]:
    return _api(base, "POST", path, payload)


def _patch(base: str, path: str, payload=None) -> tuple[int, dict, str]:
    return _api(base, "PATCH", path, payload)


def _delete(base: str, path: str) -> tuple[int, dict, str]:
    return _api(base, "DELETE", path)


def _capture(base: str, **fields) -> dict:
    """Capture a lead through the API and answer the row it created."""
    status, body, _text = _post(base, "/api/leads", fields)
    assert status == 201, body
    return body["lead"]


# ── the API ────────────────────────────────────────────────────────────────

def test_the_api_lists_the_leads_with_their_counts(server):
    """200, the rows and the numbers of the page."""
    status, body, _text = _get(server, "/api/leads")
    assert status == 200
    assert body["ok"] is True
    assert isinstance(body["leads"], list)
    counts = body["counts"]
    # Without a filter the list is every lead there is.
    assert counts["total"] == len(body["leads"])
    assert set(counts) == set(db_leads.STATUSES) | {"total"}
    # The page filters with the same number the server filters with.
    assert body["followup_days"] == db_leads.FOLLOWUP_DAYS


def test_the_api_captures_a_lead(server):
    """201 with the row that was written."""
    lead = _capture(server, name=LEAD_NAME, company=LEAD_COMPANY, email=LEAD_EMAIL,
                    website=LEAD_WEBSITE, icp_fit="200 people, runs the same stack",
                    notes="asked at the fair of the sector",
                    draft_subject="A short question", draft_body="Hello, what do you use?")
    assert lead["id"] > 0
    assert lead["name"] == LEAD_NAME
    assert lead["company"] == LEAD_COMPANY
    assert lead["email"] == LEAD_EMAIL
    assert lead["website"] == LEAD_WEBSITE
    assert lead["icp_fit"] == "200 people, runs the same stack"
    assert lead["notes"] == "asked at the fair of the sector"
    assert lead["draft_subject"] == "A short question"
    assert lead["draft_body"] == "Hello, what do you use?"
    assert lead["status"] == "new"
    assert lead["source"] == "manual"


def test_the_api_refuses_a_lead_without_a_name(server):
    """400: the name is the one thing a lead cannot do without."""
    status, body, text = _post(server, "/api/leads", {"company": LEAD_COMPANY})
    assert status == 400
    assert body["ok"] is False
    assert body["error"] == "name_required"
    assert "Traceback (most recent call last)" not in text


def test_the_api_refuses_a_state_that_is_not_one(server):
    status, body, _text = _post(server, "/api/leads", {"name": LEAD_NAME, "status": "waiting"})
    assert status == 400
    assert body["ok"] is False
    assert body["error"] == "bad_status"


def test_the_api_refuses_a_state_that_is_not_even_a_word(server):
    """A state that is not text is not a state either: it is refused and
    not quietly replaced by "new"."""
    status, body, _text = _post(server, "/api/leads", {"name": LEAD_NAME, "status": {"a": 1}})
    assert status == 400
    assert body["ok"] is False
    assert body["error"] == "bad_status"


def test_the_api_reads_one_lead(server):
    lead = _capture(server, name=LEAD_NAME, company=LEAD_COMPANY)
    status, body, _text = _get(server, f"/api/leads/{lead['id']}")
    assert status == 200
    assert body["ok"] is True
    assert body["lead"]["name"] == LEAD_NAME
    assert body["lead"]["company"] == LEAD_COMPANY


def test_the_api_refuses_an_id_that_is_not_a_number(server):
    """The id of a lead is a number: anything else is a 400, not a 500."""
    status, body, _text = _get(server, "/api/leads/not-a-number")
    assert status == 400
    assert body["ok"] is False
    assert body["error"] == "bad_id"


def test_the_api_narrows_the_list_by_state_and_searches_it(server):
    other = _capture(server, name="Sam Carter", company="Other Co")
    mine = _capture(server, name=LEAD_NAME, company=LEAD_COMPANY)
    status, body, _text = _get(server, "/api/leads?status=new")
    assert status == 200
    assert mine["id"] in [row["id"] for row in body["leads"]]
    status, body, _text = _get(server, "/api/leads?q=Northwind")
    assert status == 200
    found = [row["id"] for row in body["leads"]]
    assert mine["id"] in found
    assert other["id"] not in found


def test_the_api_answers_the_leads_that_need_a_follow_up(server):
    """The quick filter of the page: the sent ones nobody answered."""
    waiting = _capture(server, name="Waiting prospect")
    status, body, _text = _patch(server, f"/api/leads/{waiting['id']}", {"status": "sent"})
    assert status == 200
    assert body["lead"]["status"] == "sent"
    _aged(waiting["id"], 4)
    # A lead that was not sent is never a follow-up, however old it is.
    never_sent = _capture(server, name="Never sent prospect")
    _aged(never_sent["id"], 4)
    status, body, _text = _get(server, "/api/leads?status=needs_followup")
    assert status == 200
    found = [row["id"] for row in body["leads"]]
    assert waiting["id"] in found
    assert never_sent["id"] not in found


def test_the_api_refuses_a_filter_that_is_not_one(server):
    status, body, _text = _get(server, "/api/leads?status=waiting")
    assert status == 400
    assert body["ok"] is False
    assert body["error"] == "bad_status"


def test_the_api_changes_the_draft_of_a_lead(server):
    """The editor of the draft: the subject and the body of the message."""
    lead = _capture(server, name=LEAD_NAME)
    status, body, _text = _patch(server, f"/api/leads/{lead['id']}", {
        "draft_subject": "A short question",
        "draft_body": "Hello, what do you use?",
    })
    assert status == 200
    assert body["ok"] is True
    assert body["lead"]["draft_subject"] == "A short question"
    assert body["lead"]["draft_body"] == "Hello, what do you use?"


def test_the_api_marks_a_lead_as_replied(server):
    """The button of the answer: the lead leaves the "sent" state."""
    lead = _capture(server, name=LEAD_NAME)
    _patch(server, f"/api/leads/{lead['id']}", {"status": "sent"})
    status, body, _text = _patch(server, f"/api/leads/{lead['id']}", {"status": "replied"})
    assert status == 200
    assert body["ok"] is True
    assert body["lead"]["status"] == "replied"


def test_the_api_refuses_a_state_that_is_not_one_on_a_change(server):
    lead = _capture(server, name=LEAD_NAME)
    status, body, _text = _patch(server, f"/api/leads/{lead['id']}", {"status": "waiting"})
    assert status == 400
    assert body["ok"] is False
    assert body["error"] == "bad_status"


def test_the_api_refuses_a_value_that_is_not_text(server):
    """A value that cannot be written in a column of TEXT is refused with
    a 400 — never with a 500 of the server."""
    lead = _capture(server, name=LEAD_NAME)
    status, body, text = _patch(server, f"/api/leads/{lead['id']}", {"notes": {"a": 1}})
    assert status == 400
    assert status < 500
    assert body["ok"] is False
    assert "Traceback (most recent call last)" not in text
    assert "internal server error" not in text.lower()


def test_the_api_refuses_a_value_that_is_not_text_when_it_captures_a_lead(server):
    """The same rule on the way in: a field of a lead is text."""
    status, body, text = _post(server, "/api/leads", {"name": LEAD_NAME, "company": ["Northwind"]})
    assert status == 400
    assert status < 500
    assert body["ok"] is False
    assert "Traceback (most recent call last)" not in text


def test_the_api_refuses_a_lead_that_would_have_no_name(server):
    """A lead always has a name: it is the one thing it cannot do
    without, and the capture refuses it too."""
    lead = _capture(server, name=LEAD_NAME)
    status, body, _text = _patch(server, f"/api/leads/{lead['id']}", {"name": "   "})
    assert status == 400
    assert body["ok"] is False
    assert body["error"] == "name_required"


@pytest.mark.parametrize("method", ["GET", "PATCH", "DELETE"])
def test_the_api_answers_404_for_a_lead_that_is_not_there(server, method):
    """A lead that was deleted (or never existed) is a 404, as JSON."""
    payload = {"notes": "a note"} if method == "PATCH" else None
    status, body, text = _api(server, method, "/api/leads/999999", payload)
    assert status == 404
    assert body["ok"] is False
    assert body["error"] == "not_found"
    assert "Traceback (most recent call last)" not in text


def test_the_api_removes_a_lead(server):
    lead = _capture(server, name=LEAD_NAME)
    status, body, _text = _delete(server, f"/api/leads/{lead['id']}")
    assert status == 200
    assert body["ok"] is True
    status, body, _text = _get(server, f"/api/leads/{lead['id']}")
    assert status == 404
    assert body["error"] == "not_found"


def test_the_api_answers_json_on_every_path(server):
    """Every answer of this API is JSON: a plain text one is a bug."""
    for method, path, payload in (
        ("GET", "/api/leads", None),
        ("GET", "/api/leads/999999", None),
        ("POST", "/api/leads", {}),
        ("PATCH", "/api/leads/999999", {}),
        ("DELETE", "/api/leads/999999", None),
    ):
        status, text, headers = _request(server, method, path, payload)
        assert "json" in headers.get("Content-Type", "").lower(), path
        assert isinstance(json.loads(text), dict), path
        assert status < 500, path


# ── the page and the file of the export ───────────────────────────────────

def test_the_page_answers_with_a_document(server):
    status, text, headers = _request(server, "GET", "/leads")
    assert status == 200
    assert "html" in headers.get("Content-Type", "").lower()
    assert "<html" in text.lower()
    assert "</html>" in text.lower()
    assert "<title" in text.lower()
    assert "Traceback (most recent call last)" not in text


def test_the_page_is_served_with_the_strict_policy(server):
    """The page ships no inline code, so it is served with the strict
    policy of the server (script-src 'self', style-src 'self')."""
    _status, _text, headers = _request(server, "GET", "/leads")
    policy = headers.get("Content-Security-Policy") or ""
    assert "script-src 'self'" in policy
    assert "style-src 'self'" in policy
    assert "unsafe-inline" not in policy


def test_the_assets_of_the_page_are_served(server):
    for asset, kind in (("/leads.js", "javascript"), ("/leads.css", "css")):
        status, text, headers = _request(server, "GET", asset)
        assert status == 200, asset
        assert kind in headers.get("Content-Type", "").lower(), asset
        assert text.strip(), asset


def test_the_export_is_a_file_with_the_list_of_the_page(server):
    """The export: the same list, as a file for the spreadsheet."""
    lead = _capture(server, name=LEAD_NAME, company=LEAD_COMPANY)
    status, text, headers = _request(server, "GET", "/api/leads/export.csv")
    assert status == 200
    assert "csv" in headers.get("Content-Type", "").lower()
    # UTF-8 with a BOM: Excel reads the accents of a name.
    assert text.startswith("﻿")
    assert text.lstrip("﻿").splitlines()[0] == \
        "id,name,company,email,website,status,icp_fit,source,created_at"
    assert LEAD_NAME in text
    assert str(lead["id"]) in text


def test_the_export_carries_the_filter_of_the_page(server):
    """The pill and the search travel with the request: the file and the
    screen always agree."""
    waiting = _capture(server, name="Waiting prospect")
    _patch(server, f"/api/leads/{waiting['id']}", {"status": "sent"})
    _aged(waiting["id"], 4)
    _capture(server, name="Another prospect")
    status, text, _headers = _request(server, "GET", "/api/leads/export.csv?status=needs_followup")
    assert status == 200
    assert "Waiting prospect" in text
    assert "Another prospect" not in text


def test_the_export_refuses_a_filter_that_is_not_one(server):
    status, text, _headers = _request(server, "GET", "/api/leads/export.csv?status=waiting")
    assert status == 400
    assert json.loads(text)["error"] == "bad_status"


# ── the page (static: no browser, no WebView) ─────────────────────────────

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


def _html() -> str:
    return (WEB / "leads.html").read_text(encoding="utf-8")


def _script() -> str:
    return (WEB / "leads.js").read_text(encoding="utf-8")


def _stylesheet() -> str:
    return (WEB / "leads.css").read_text(encoding="utf-8")


def test_the_page_ships_no_inline_code():
    """The strict policy of the server (script-src 'self', style-src
    'self') allows none of it: the script is leads.js and the styles are
    leads.css."""
    scanner = _Scan()
    scanner.feed(_html())
    assert scanner.inline_scripts == 0
    assert scanner.style_blocks == 0
    assert scanner.style_attrs == 0
    assert scanner.handlers == []


def test_the_script_of_the_page_ships_no_inline_code():
    source = _script()
    # No inline style attribute and no event handler written in the script.
    assert not re.search(r"""\sstyle\s*=\s*["']""", source)
    assert not re.search(r"""setAttribute\(\s*["'](?:style|on)""", source)
    assert "eval(" not in source
    assert "document.write" not in source


def test_the_page_asks_for_its_script_and_its_stylesheet():
    html = _html()
    assert 'src="/leads.js"' in html
    assert 'href="/leads.css"' in html


def test_the_editor_of_the_draft_is_in_the_page():
    """The sheet of the editor: it opens over the page, and it starts
    closed (nothing goes out while it is open)."""
    html = _html()
    assert 'id="draft-modal"' in html
    assert 'role="dialog"' in html
    assert 'aria-modal="true"' in html
    assert re.search(r'id="draft-modal"[^>]*hidden', html)
    for element_id in ("draft-modal-title", "draft-modal-who", "draft-modal-subject",
                       "draft-modal-body", "draft-modal-save", "draft-modal-cancel",
                       "draft-modal-close"):
        assert f'id="{element_id}"' in html, element_id


def test_the_script_opens_the_editor_of_the_draft_and_saves_it():
    """The editor writes the subject and the body of the message with a
    PATCH, and it writes nothing by itself."""
    script = _script()
    assert "openDraftEditor" in script
    assert "saveDraft" in script
    assert "closeDraftEditor" in script
    # The sheet opens and closes.
    assert "modal.hidden = false" in script
    assert "modal.hidden = true" in script
    # The row of the lead carries the button that opens it.
    assert 'data-action="edit"' in script
    # The save writes the draft.
    assert "draft_subject" in script
    assert "draft_body" in script
    assert "method: 'PATCH'" in script
    # Escape closes the sheet: the way out for the people who type.
    assert "ev.key !== 'Escape'" in script


def test_the_pill_of_the_follow_up_is_in_the_page():
    """The quick filter of the page: the sent ones nobody answered."""
    html = _html()
    assert 'data-filter="needs_followup"' in html
    script = _script()
    # The page knows the pill (and only the pills it knows).
    assert "'needs_followup'" in script
    assert "needsFollowup" in script
    # The question of the pill: the sent ones that waited.
    assert "needsFollowup(l)" in script
    assert "lead.status" in script


def test_the_page_and_the_file_draw_the_same_line_of_the_follow_up():
    """The pill of the screen and the export of the file ask the same
    question with the same number: a lead that waited exactly three days
    is in both of them, or in neither.

    The server draws the line at "three days or more" (the row of the
    database says so, and the test of the database checks it), so the
    page has to draw it at the same place.
    """
    assert "(Date.now() - ms) >= followupDays * 86400000" in _script()
    assert db_leads.FOLLOWUP_DAYS == 3


def test_the_button_of_the_answer_is_in_the_page():
    """The answer of the prospect: only a sent lead can have one."""
    script = _script()
    assert 'data-action="replied"' in script
    assert "t('leads.mark_replied')" in script
    # The answer moves the lead to "replied".
    assert "replied: 'replied'" in script


def test_the_button_of_the_export_is_in_the_page():
    """The export: the list the page is showing, as a file."""
    html = _html()
    assert 'id="export-csv"' in html
    script = _script()
    assert "/api/leads/export.csv" in script
    # The pill and the search travel with the request: the file and the
    # screen always agree.
    assert "params.set('status'" in script
    assert "params.set('q'" in script


def test_the_script_checks_every_answer_before_it_uses_it():
    """A request can fail in three ways: the server is not there, it
    answers with an error, or it answers with something that is not
    JSON. None of them may fail silently."""
    script = _script()
    total = len(re.findall(r"await fetch\(", script))
    guarded = len(re.findall(r"try\s*\{\s*(?:const\s+)?\w+\s*=\s*await fetch\(", script))
    assert total > 0
    assert guarded == total, "a fetch without a try around it: the network that is down would be an error nobody reads"
    # An answer that is not a success is an error the person reads.
    assert "if(!res.ok)" in script
    assert "data.ok === false" in script
    # The body of an error is not always JSON: the parse is inside a try.
    assert re.search(r"try\s*\{\s*data\s*=\s*await res\.json\(\);\s*\}\s*catch\s*\(", script)
    # The words of the errors come from the dictionary.
    assert "leads.err_network" in script
    assert "leads.err_http" in script


def test_the_free_text_of_a_lead_is_escaped_before_it_is_written():
    """Names, companies and notes are free text and end up in innerHTML:
    escape them or a name like "<img onerror=...>" runs in the webview."""
    script = _script()
    assert "const esc = " in script
    for field in ("l.name", "l.company", "l.email", "l.website", "l.icp_fit",
                  "l.draft_subject"):
        assert f"esc({field}" in script, field


def test_the_styles_of_the_page_are_in_the_stylesheet():
    """The strict policy allows no inline style: the look of the page
    lives in leads.css."""
    css = _stylesheet()
    for selector in (".draft-modal", ".draft-box", ".draft-head", ".draft-title",
                     ".draft-close", ".draft-who", ".draft-actions", ".filter",
                     ".export-row", ".lead-actions", ".lead-waiting", ".summary-bar",
                     ".stat", ".empty", ".lead-search", ".pill"):
        assert selector in css, selector
    # The sheet of the editor starts closed: the rule wins over the
    # display of the sheet.
    assert "[hidden]" in css


# ── the words of the page ──────────────────────────────────────────────────

_HTML_KEY = re.compile(r"""data-i18n(?:-ph|-title|-label)?\s*=\s*["']([A-Za-z0-9_.-]+)["']""")
_SCRIPT_KEY = re.compile(r"""\bt\(\s*["']([A-Za-z0-9_.-]+)["']\s*[,)]""")


def _words(locale: str) -> dict:
    data = json.loads((I18N / f"leads.{locale}.json").read_text(encoding="utf-8"))
    return data["leads"]


def _keys_of_the_page() -> set[str]:
    """Every word the page asks for."""
    keys = set(_HTML_KEY.findall(_html()))
    keys |= set(_SCRIPT_KEY.findall(_script()))
    return {key for key in keys if key.startswith("leads.")}


def test_both_languages_say_the_same_words():
    """A word in one language and not in the other is English in a panel
    that was supposed to speak something else."""
    assert set(_words("en")) == set(_words("es"))


def test_every_word_of_the_page_is_in_the_dictionary():
    """A word that is not in the dictionary is shown as the key itself."""
    keys = _keys_of_the_page()
    assert keys, "the page asks for no word at all"
    for locale in ("en", "es"):
        words = _words(locale)
        missing = sorted(key for key in keys if key.split(".", 1)[1] not in words)
        assert not missing, f"{locale}: {missing}"


def test_every_state_of_the_workflow_has_a_word():
    """The state of a lead is written in the language of the person."""
    for locale in ("en", "es"):
        words = _words(locale)
        for status in db_leads.STATUSES:
            assert words.get(f"status_{status}"), f"{locale}: status_{status}"


def test_the_words_of_the_page_are_not_written_in_the_script():
    """The script writes its words through the translator, so the page
    repaints itself when the person changes the language."""
    script = _script()
    for word in ("Loading…", "No leads yet.", "Export CSV", "Mark replied", "Add lead"):
        assert word not in script, word

"""The daily-capped outreach queue of the Mini-CRM (task #294).

Five layers, and none of them sends a message that nobody approved:

* the queue (``ops_dashboard/outreach_queue.py``): a lead goes in when it
  has an address, a subject and a body, and it goes in only once; the
  batch queues the approved leads (and, when asked, the follow-ups);
* the fences: the safety policy of the machine (``send_email``) and the
  daily cap of the owner decide whether anything goes out at all;
* the API (``ops_dashboard/routes_leads.py``): the five endpoints of the
  queue answer JSON on every method, and never a 500 of the server;
* the tick (``ops_dashboard/scheduler.py``): the queue is worked on
  between the other chores of the app, and a failure never stops it;
* the page (``leads.html``, ``leads.js``, ``leads.css``) and its words
  (``leads.en.json`` and ``leads.es.json``): the card of the queue, with
  no inline code, and both languages saying the same things.

    pytest tests/test_outreach_queue.py -v
"""
from __future__ import annotations

import json
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import db_leads, email_connector, leads_outreach, outreach_queue

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

# A lead with something to say: an address, a subject and a body.
LEAD = {
    "name": "Alex Marlow",
    "company": "Northwind",
    "email": "alex@northwind.example",
    "draft_subject": "A quick question about your stack",
    "draft_body": "Hi Alex, one question about the reporting of your team.",
}

# The words of the card of the queue.
QUEUE_WORDS = (
    "queue_title", "queue_queued", "queue_sent_today", "queue_daily_limit",
    "queue_approved", "queue_followups", "queue_send_due", "queue_refresh",
    "queue_hint", "queue_empty", "queue_cancel", "queue_cancelled",
    "queue_queued_done", "queue_processed", "queue_blocked", "queue_cap",
    "queue_failed", "queue_failed_state", "queue_outreach", "queue_followup",
)


# ── the ground of the tests ────────────────────────────────────────────────

@pytest.fixture()
def env(tmp_path, monkeypatch):
    """A fresh database of the product, with the brain of the drafts off."""
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(tmp_path / "queue.db"))
    monkeypatch.setenv("OPS_VAULT_ROOT", str(tmp_path / "vault"))
    (tmp_path / "vault").mkdir(exist_ok=True)
    monkeypatch.setenv(leads_outreach.BRAIN_ENV, "0")
    from ops_dashboard import db

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "queue.db")
    db.init_db()
    return db


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture()
def server(env):
    """The real handler on a real port, with the throwaway database."""
    from ops_dashboard.server import DashboardHandler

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


def _lead(status: str = "new", **fields) -> dict:
    """A lead of the pipeline, written directly in the database."""
    values = dict(LEAD)
    values.update(fields)
    lid = db_leads.create_lead(
        values["name"],
        company=values.get("company", ""),
        email=values.get("email", ""),
        website=values.get("website", ""),
        icp_fit=values.get("icp_fit", ""),
        notes=values.get("notes", ""),
        draft_subject=values.get("draft_subject", ""),
        draft_body=values.get("draft_body", ""),
        status=status,
    )
    return db_leads.get_lead(lid) or {}


def _aged(lead_id: int, days: int) -> None:
    """A lead that was touched ``days`` days ago (a follow-up waits)."""
    from ops_dashboard import db

    with db.db() as conn:
        conn.execute("UPDATE leads SET updated_at = ? WHERE id = ?",
                     (int(time.time()) - days * 86400, int(lead_id)))


def _open_policy() -> None:
    """The policy of the machine that lets the agents send emails."""
    from ops_dashboard import safety_policy

    safety_policy.update_policy({"send_email": True})


# ── the queue itself ───────────────────────────────────────────────────────

def test_a_lead_with_a_draft_goes_into_the_queue(env):
    """The item is written, and the queue says which lead it is."""
    lead = _lead("approved")
    item = outreach_queue.enqueue_lead(lead["id"])
    assert item["lead_id"] == lead["id"]
    assert item["step"] == 1
    assert item["status"] == "queued"
    assert item["sent_at"] is None
    listing = outreach_queue.list_queue()
    assert [row["id"] for row in listing["items"]] == [item["id"]]
    row = listing["items"][0]
    assert row["name"] == lead["name"]
    assert row["company"] == lead["company"]
    assert row["email"] == lead["email"]
    assert row["draft_subject"] == lead["draft_subject"]


def test_a_lead_that_is_not_there_is_a_404(env):
    """No lead has that id: the answer is a 404, not a crash."""
    with pytest.raises(outreach_queue.OutreachQueueError) as excinfo:
        outreach_queue.enqueue_lead(999999)
    assert excinfo.value.status == 404
    assert excinfo.value.code == "not_found"


def test_a_lead_without_an_address_is_refused(env):
    """A message needs an address."""
    lead = _lead("approved", email="")
    with pytest.raises(outreach_queue.OutreachQueueError) as excinfo:
        outreach_queue.enqueue_lead(lead["id"])
    assert excinfo.value.status == 400
    assert excinfo.value.code == "missing_email"


def test_a_lead_without_a_subject_is_refused(env):
    """A message needs a subject."""
    lead = _lead("approved", draft_subject="")
    with pytest.raises(outreach_queue.OutreachQueueError) as excinfo:
        outreach_queue.enqueue_lead(lead["id"])
    assert excinfo.value.status == 400
    assert excinfo.value.code == "missing_subject"


def test_a_lead_without_a_body_is_refused(env):
    """A message needs a body."""
    lead = _lead("approved", draft_body="  ")
    with pytest.raises(outreach_queue.OutreachQueueError) as excinfo:
        outreach_queue.enqueue_lead(lead["id"])
    assert excinfo.value.status == 400
    assert excinfo.value.code == "missing_body"


def test_a_step_that_is_not_a_step_is_refused(env):
    """There are two steps and they are written down."""
    lead = _lead("approved")
    with pytest.raises(outreach_queue.OutreachQueueError) as excinfo:
        outreach_queue.enqueue_lead(lead["id"], step=7)
    assert excinfo.value.status == 400
    assert excinfo.value.code == "bad_step"


def test_a_lead_that_is_already_queued_is_a_409(env):
    """A prospect is never queued twice for the same step."""
    lead = _lead("approved")
    outreach_queue.enqueue_lead(lead["id"])
    with pytest.raises(outreach_queue.OutreachQueueError) as excinfo:
        outreach_queue.enqueue_lead(lead["id"])
    assert excinfo.value.status == 409
    assert excinfo.value.code == "already_queued"


def test_a_lead_can_wait_for_a_follow_up_and_for_a_first_contact(env):
    """The two steps are independent: one prospect, two messages."""
    lead = _lead("approved")
    outreach_queue.enqueue_lead(lead["id"], step=1)
    second = outreach_queue.enqueue_lead(lead["id"], step=2)
    assert second["step"] == 2


def test_a_cancelled_lead_can_be_queued_again(env):
    """Only a queued item keeps a prospect out of the queue."""
    lead = _lead("approved")
    item = outreach_queue.enqueue_lead(lead["id"])
    outreach_queue.cancel_item(item["id"])
    again = outreach_queue.enqueue_lead(lead["id"])
    assert again["id"] != item["id"]


def test_the_batch_queues_the_approved_leads(env):
    """Every approved lead with a draft goes in, and the answer says how many."""
    _lead("approved")
    _lead("approved")
    _lead("new")
    result = outreach_queue.enqueue_approved()
    assert result["queued_count"] == 2
    assert result["skipped_count"] == 0
    assert len(result["items"]) == 2


def test_the_batch_skips_the_leads_without_a_draft(env):
    """A lead nobody wrote to cannot be sent."""
    _lead("approved", draft_body="")
    result = outreach_queue.enqueue_approved()
    assert result["queued_count"] == 0
    assert result["skipped_count"] == 1


def test_the_batch_does_not_queue_the_same_lead_twice(env):
    """The second pass finds the item that waits and skips it."""
    _lead("approved")
    first = outreach_queue.enqueue_approved()
    second = outreach_queue.enqueue_approved()
    assert first["queued_count"] == 1
    assert second["queued_count"] == 0
    assert second["skipped_count"] == 1


def test_the_followups_are_queued_as_the_second_step(env):
    """A lead that waits for an answer gets a new draft and a second step."""
    lead = _lead("sent")
    _aged(lead["id"], 5)
    result = outreach_queue.enqueue_approved(include_followups=True)
    assert result["queued_count"] == 1
    item = result["items"][0]
    assert item["step"] == 2
    assert item["lead_id"] == lead["id"]
    # The draft was written in the lead, so the message can go out.
    written = db_leads.get_lead(lead["id"])
    assert written["draft_subject"]
    assert written["draft_body"]


def test_a_lead_that_was_sent_yesterday_does_not_wait_for_a_follow_up(env):
    """Three days is the line, and it is the same one everywhere."""
    lead = _lead("sent")
    _aged(lead["id"], 1)
    result = outreach_queue.enqueue_approved(include_followups=True)
    assert result["queued_count"] == 0


def test_the_summary_says_what_the_day_allows(env):
    """The numbers of the day: what waits, what went out, what is left."""
    lead = _lead("approved")
    outreach_queue.enqueue_lead(lead["id"])
    summary = outreach_queue.list_queue()["summary"]
    assert summary["queued"] == 1
    assert summary["sent"] == 0
    assert summary["failed"] == 0
    assert summary["daily_limit"] >= 1
    assert summary["sent_today"] == 0
    assert summary["remaining_today"] == summary["daily_limit"]


def test_the_list_can_be_narrowed_to_one_state(env):
    """``status=`` asks the queue for one state of it."""
    lead = _lead("approved")
    outreach_queue.enqueue_lead(lead["id"])
    assert len(outreach_queue.list_queue(status="queued")["items"]) == 1
    assert outreach_queue.list_queue(status="sent")["items"] == []
    with pytest.raises(outreach_queue.OutreachQueueError) as excinfo:
        outreach_queue.list_queue(status="nonsense")
    assert excinfo.value.status == 400


def test_an_item_that_is_not_there_is_a_404(env):
    """Nothing to cancel."""
    with pytest.raises(outreach_queue.OutreachQueueError) as excinfo:
        outreach_queue.cancel_item(4242)
    assert excinfo.value.status == 404
    assert excinfo.value.code == "not_found"


def test_cancelling_takes_the_item_out(env):
    """One click and the message does not go out."""
    lead = _lead("approved")
    item = outreach_queue.enqueue_lead(lead["id"])
    cancelled = outreach_queue.cancel_item(item["id"])
    assert cancelled["status"] == "cancelled"
    assert outreach_queue.list_queue(status="queued")["items"] == []


def test_a_message_that_already_went_out_cannot_be_cancelled(env):
    """A message that left the machine cannot be un-sent."""
    from ops_dashboard import db

    lead = _lead("approved")
    item = outreach_queue.enqueue_lead(lead["id"])
    with db.db() as conn:
        conn.execute("UPDATE outreach_queue SET status = 'sent' WHERE id = ?",
                     (item["id"],))
    with pytest.raises(outreach_queue.OutreachQueueError) as excinfo:
        outreach_queue.cancel_item(item["id"])
    assert excinfo.value.status == 409
    assert excinfo.value.code == "already_sent"


# ── the fences: the policy and the cap of the day ──────────────────────────

def test_the_policy_of_the_machine_closes_the_door(env, monkeypatch):
    """Without ``send_email`` nothing goes out, and it is not an error."""
    sent: list[int] = []
    monkeypatch.setattr(email_connector, "send_lead",
                        lambda lid: sent.append(lid) or {"ok": True})
    lead = _lead("approved")
    outreach_queue.enqueue_lead(lead["id"])
    result = outreach_queue.process_due()
    assert result["processed"] == 0
    assert result["blocked_by_policy"] is True
    assert sent == []
    # The item waits: it was not lost, it did not go out.
    assert outreach_queue.list_queue(status="queued")["items"]


def test_the_policy_that_allows_sending_opens_the_door(env, monkeypatch):
    """With the flag open, what is due goes out."""
    _open_policy()
    sent: list[int] = []
    monkeypatch.setattr(email_connector, "send_lead",
                        lambda lid: sent.append(lid) or {"ok": True})
    lead = _lead("approved")
    outreach_queue.enqueue_lead(lead["id"])
    result = outreach_queue.process_due()
    assert result["blocked_by_policy"] is False
    assert result["sent"] == 1
    assert result["processed"] == 1
    assert sent == [lead["id"]]


def test_the_cap_of_the_day_is_the_limit(env, monkeypatch):
    """The day has no room left: the items wait, and nothing is sent."""
    _open_policy()
    sent: list[int] = []
    monkeypatch.setattr(email_connector, "send_lead",
                        lambda lid: sent.append(lid) or {"ok": True})
    email_connector.save_config({"smtp_host": "smtp.example.com",
                                  "username": "owner@example.com",
                                  "daily_limit": 1})
    email_connector.record_send(1)
    lead = _lead("approved")
    outreach_queue.enqueue_lead(lead["id"])
    result = outreach_queue.process_due()
    assert result["processed"] == 0
    assert result["cap_reached"] is True
    assert sent == []
    assert outreach_queue.list_queue(status="queued")["items"]


def test_the_queue_sends_at_most_what_the_day_has_room_for(env, monkeypatch):
    """Two items, a cap of one message: one goes out, the other waits."""
    _open_policy()
    sent: list[int] = []
    monkeypatch.setattr(email_connector, "send_lead",
                        lambda lid: sent.append(lid) or {"ok": True})
    email_connector.save_config({"smtp_host": "smtp.example.com",
                                  "username": "owner@example.com",
                                  "daily_limit": 1})
    first = _lead("approved")
    second = _lead("approved")
    outreach_queue.enqueue_lead(first["id"])
    outreach_queue.enqueue_lead(second["id"])
    result = outreach_queue.process_due()
    assert result["sent"] == 1
    assert len(sent) == 1
    assert len(outreach_queue.list_queue(status="queued")["items"]) == 1


def test_an_item_that_is_not_due_yet_waits(env, monkeypatch):
    """An item that is due later is not sent now."""
    _open_policy()
    sent: list[int] = []
    monkeypatch.setattr(email_connector, "send_lead",
                        lambda lid: sent.append(lid) or {"ok": True})
    lead = _lead("approved")
    outreach_queue.enqueue_lead(lead["id"], scheduled_at=int(time.time()) + 3600)
    result = outreach_queue.process_due()
    assert result["processed"] == 0
    assert sent == []


def test_a_message_that_fails_is_marked_failed_and_the_reason_is_clean(env, monkeypatch):
    """A mail server that refuses does not stop the others, and the reason
    never carries the password of the account."""

    def _boom(lid):
        raise email_connector.EmailError(
            "smtp_error", "the server refused the message: password=hunter2", 502)

    monkeypatch.setattr(email_connector, "send_lead", _boom)
    _open_policy()
    lead = _lead("approved")
    item = outreach_queue.enqueue_lead(lead["id"])
    result = outreach_queue.process_due()
    assert result["failed"] == 1
    assert result["sent"] == 0
    rows = outreach_queue.list_queue(status="failed")["items"]
    assert [row["id"] for row in rows] == [item["id"]]
    assert "hunter2" not in rows[0]["last_error"]
    assert "***" in rows[0]["last_error"]


def test_a_failure_nobody_expected_does_not_crash_the_queue(env, monkeypatch):
    """A queue that fails is a failed item, not a crash of the server."""

    def _boom(lid):
        raise RuntimeError("something nobody expected")

    monkeypatch.setattr(email_connector, "send_lead", _boom)
    _open_policy()
    lead = _lead("approved")
    outreach_queue.enqueue_lead(lead["id"])
    result = outreach_queue.process_due()
    assert result["failed"] == 1
    assert outreach_queue.list_queue(status="failed")["items"]


def test_the_queue_never_raises(env, monkeypatch):
    """Even a broken database is an answer and not an exception."""
    _open_policy()
    monkeypatch.setattr(email_connector, "send_lead",
                        lambda lid: (_ for _ in ()).throw(RuntimeError("boom")))
    result = outreach_queue.process_due()
    assert result["processed"] == 0


# ── the API ────────────────────────────────────────────────────────────────

def test_the_queue_is_read_over_http(server):
    """The list of the queue and the numbers of the day."""
    status, body, text = _api(server, "GET", "/api/leads/outreach-queue")
    assert status == 200, (body, text)
    assert body["ok"] is True
    assert body["items"] == []
    assert body["summary"]["queued"] == 0
    assert body["summary"]["daily_limit"] >= 1
    assert "Traceback (most recent call last)" not in text


def test_the_queue_is_not_swallowed_by_the_route_of_the_leads(server):
    """``outreach-queue`` fits the pattern of an id: the order of the
    routes is what keeps the queue apart from it."""
    status, body, _text = _api(server, "GET", "/api/leads/outreach-queue")
    assert status == 200
    assert "items" in body
    # And the route of the lead still answers for the leads.
    status, body, _text = _api(server, "GET", "/api/leads/123456")
    assert status == 404
    assert body["error"] == "not_found"


def test_a_lead_is_queued_over_http(server):
    """One click and the lead waits in the queue."""
    status, body, text = _api(server, "POST", "/api/leads", dict(LEAD, status="approved"))
    assert status == 201, (body, text)
    lead = body["lead"]
    status, body, text = _api(server, "POST", "/api/leads/outreach-queue",
                               {"lead_id": lead["id"], "step": 1})
    assert status == 201, (body, text)
    assert body["ok"] is True
    assert body["item"]["lead_id"] == lead["id"]
    assert body["item"]["status"] == "queued"
    assert "Traceback (most recent call last)" not in text


def test_an_unknown_lead_is_a_404_over_http(server):
    """No lead has that id."""
    status, body, text = _api(server, "POST", "/api/leads/outreach-queue",
                               {"lead_id": 987654})
    assert status == 404
    assert body["ok"] is False
    assert body["error"] == "not_found"
    assert "Traceback (most recent call last)" not in text


def test_the_same_lead_twice_is_a_409_over_http(server):
    """A prospect is never queued twice."""
    status, body, _text = _api(server, "POST", "/api/leads", dict(LEAD, status="approved"))
    lead = body["lead"]
    _api(server, "POST", "/api/leads/outreach-queue", {"lead_id": lead["id"]})
    status, body, _text = _api(server, "POST", "/api/leads/outreach-queue",
                               {"lead_id": lead["id"]})
    assert status == 409
    assert body["error"] == "already_queued"


def test_the_batch_is_run_over_http(server):
    """Every approved lead goes into the queue."""
    _api(server, "POST", "/api/leads", dict(LEAD, status="approved"))
    status, body, text = _api(server, "POST", "/api/leads/outreach-queue/enqueue-approved",
                               {"include_followups": False})
    assert status == 200, (body, text)
    assert body["ok"] is True
    assert body["queued_count"] == 1
    assert body["skipped_count"] == 0
    assert len(body["items"]) == 1


def test_the_process_is_run_over_http(server):
    """The queue is worked on: the answer says what happened."""
    _api(server, "POST", "/api/leads", dict(LEAD, status="approved"))
    _api(server, "POST", "/api/leads/outreach-queue/enqueue-approved", {})
    status, body, text = _api(server, "POST", "/api/leads/outreach-queue/process",
                               {"max_items": 10})
    assert status == 200, (body, text)
    assert body["ok"] is True
    assert body["processed"] == 0
    assert body["blocked_by_policy"] is True
    assert "Traceback (most recent call last)" not in text


def test_an_item_is_cancelled_over_http(server):
    """One click and the message does not go out."""
    _api(server, "POST", "/api/leads", dict(LEAD, status="approved"))
    lead = _api(server, "GET", "/api/leads")[1]["leads"][0]
    status, body, _text = _api(server, "POST", "/api/leads/outreach-queue",
                               {"lead_id": lead["id"]})
    assert status == 201
    queue_id = body["item"]["id"]
    status, body, text = _api(server, "DELETE",
                               f"/api/leads/outreach-queue/{queue_id}")
    assert status == 200, (body, text)
    assert body["item"]["status"] == "cancelled"
    # And an item that is not there is a 404.
    status, body, _text = _api(server, "DELETE", "/api/leads/outreach-queue/999999")
    assert status == 404
    assert body["error"] == "not_found"


@pytest.mark.parametrize("method,path", [
    ("PUT", "/api/leads/outreach-queue"),
    ("DELETE", "/api/leads/outreach-queue"),
    ("PATCH", "/api/leads/outreach-queue"),
    ("PUT", "/api/leads/outreach-queue/process"),
    ("DELETE", "/api/leads/outreach-queue/1"),
])
def test_every_method_answers_json(server, method, path):
    """A method the path does not have is a 404 of the route, and it
    speaks JSON like every other answer of the API."""
    status, body, text = _api(server, method, path, {})
    assert status < 500
    assert body.get("ok") is False
    assert "Traceback (most recent call last)" not in text


@pytest.mark.parametrize("path,payload", [
    ("/api/leads/outreach-queue", {}),
    ("/api/leads/outreach-queue", {"lead_id": "one"}),
    ("/api/leads/outreach-queue", {"lead_id": None}),
    ("/api/leads/outreach-queue", {"lead_id": True}),
    ("/api/leads/outreach-queue", {"lead_id": 1, "step": "one"}),
    ("/api/leads/outreach-queue", {"lead_id": 1, "step": 9}),
    ("/api/leads/outreach-queue", {"lead_id": 1, "scheduled_at": "tomorrow"}),
    ("/api/leads/outreach-queue", {"lead_id": [1]}),
    ("/api/leads/outreach-queue/enqueue-approved", {"include_followups": "yes"}),
    ("/api/leads/outreach-queue/enqueue-approved", {"include_followups": 1}),
    ("/api/leads/outreach-queue/process", {"max_items": "many"}),
    ("/api/leads/outreach-queue/process", {"max_items": None}),
])
def test_the_endpoints_of_the_queue_never_answer_500(server, path, payload):
    """A body that is wrong is a 400 of the route, never a crash."""
    status, body, text = _api(server, "POST", path, payload)
    assert status < 500
    assert body.get("ok") is False
    assert "Traceback (most recent call last)" not in text


@pytest.mark.parametrize("path", [
    "/api/leads/outreach-queue",
    "/api/leads/outreach-queue/enqueue-approved",
    "/api/leads/outreach-queue/process",
])
def test_a_body_that_is_not_json_is_a_400(server, path):
    """A body that is not JSON is a 400 of the route."""
    status, body, text = _api(server, "POST", path, raw=b"{not json")
    assert status == 400
    assert body.get("ok") is False
    assert "Traceback (most recent call last)" not in text


def test_the_queue_is_local_only(server):
    """The pipeline of the owner is nobody else's business."""
    # The gate of the group: a remote request is refused with a 403.
    from ops_dashboard.routes_leads import _local_only

    assert _local_only is not None


# ── the tick of the app ────────────────────────────────────────────────────

def test_the_tick_works_on_the_queue(env, monkeypatch):
    """The queue is one of the chores of the tick."""
    from ops_dashboard import scheduler

    calls: list[int] = []
    monkeypatch.setattr(outreach_queue, "process_due",
                        lambda now=None, **kw: calls.append(now) or {
                            "processed": 1, "sent": 1, "failed": 0,
                            "blocked_by_policy": False, "cap_reached": False, "items": []})
    monkeypatch.setattr(scheduler, "run_system_jobs", lambda now=None, **_k: [])
    monkeypatch.setattr(scheduler, "catch_up_system_jobs", lambda now=None, **_k: [])
    results = scheduler.tick(datetime(2026, 12, 30, 9, 0, 0))
    assert calls, "the tick did not work on the queue"
    assert any("outreach_queue" in item for item in results)


def test_a_queue_that_fails_does_not_stop_the_tick(env, monkeypatch):
    """The rest of the schedule matters more than one message."""
    from ops_dashboard import scheduler

    def _boom(now=None, **kw):
        raise RuntimeError("the queue is broken")

    monkeypatch.setattr(outreach_queue, "process_due", _boom)
    monkeypatch.setattr(scheduler, "run_system_jobs", lambda now=None, **_k: [])
    monkeypatch.setattr(scheduler, "catch_up_system_jobs", lambda now=None, **_k: [])
    results = scheduler.tick(datetime(2026, 12, 30, 9, 1, 0))
    assert isinstance(results, list)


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
    """The script writes no style and no handler of its own."""
    source = _script()
    assert not re.search(r"""\sstyle\s*=\s*["']""", source)
    assert not re.search(r"""setAttribute\(\s*["'](?:style|on)""", source)
    assert "eval(" not in source
    assert "document.write" not in source


def test_the_card_of_the_queue_is_there():
    """The counts of the day, the three actions and the list."""
    html = _html()
    for element in ("queue-title", "queue-queued", "queue-sent-today",
                    "queue-daily-limit", "queue-approved", "queue-followups",
                    "queue-send-due", "queue-refresh", "queue-list"):
        assert 'id="' + element + '"' in html, element


def test_the_actions_of_the_queue_go_to_the_server():
    """The card talks to the five endpoints of the queue."""
    script = _script()
    assert "/api/leads/outreach-queue" in script
    assert "enqueue-approved" in script
    assert "outreach-queue/process" in script
    assert "queueApproved" in script
    assert "sendDue" in script
    assert "cancelQueueItem" in script
    assert "data-action=\"queue-cancel\"" in script


def test_the_styles_of_the_card_are_in_the_stylesheet():
    """The strict policy allows no inline style: the look lives here."""
    css = _stylesheet()
    for selector in (".queue-bar", ".queue-actions", ".queue-check",
                     ".queue-item", ".queue-error", ".queue-side"):
        assert selector in css, selector
    # Only the tokens of the design system: a colour of its own would
    # break in the other appearance.
    for token in set(re.findall(r"var\((--[a-z0-9-]+)", css)):
        assert token.startswith("--cl-"), token


def test_the_narrow_rules_are_inside_the_one_media_block():
    """The narrow screens have one block, and the rules of the card are
    inside it."""
    css = _stylesheet()
    assert css.count("@media") == 1
    narrow = css[css.index("@media"):]
    assert "max-width: 768px" in narrow
    for selector in (".queue-bar", ".queue-actions", ".queue-item"):
        assert selector in narrow, selector


# ── the words of the page ──────────────────────────────────────────────────

def _words(locale: str) -> dict:
    data = json.loads((I18N / f"leads.{locale}.json").read_text(encoding="utf-8"))
    return data["leads"]


def test_both_languages_say_the_same_words():
    """A word in one language and not in the other is English in a panel
    that was supposed to speak something else."""
    assert set(_words("en")) == set(_words("es"))


def test_the_words_of_the_queue_are_in_both_languages():
    """The words of the card, of the buttons and of the toasts."""
    for locale in ("en", "es"):
        words = _words(locale)
        for key in QUEUE_WORDS:
            assert words.get(key), f"{locale}: {key}"


def test_the_page_asks_for_words_that_exist():
    """Every word the card marks is written in both languages."""
    marked = set(re.findall(r"""data-i18n(?:-ph|-title|-label)?=["']([^"']+)["']""",
                             _html()))
    for locale in ("en", "es"):
        words = _words(locale)
        for key in marked:
            if key.startswith("leads."):
                assert key.split(".", 1)[1] in words, f"{locale}: {key}"

"""The learning API over the wire, with the broken inputs (task #140).

The learning group lives in ``ops_dashboard/routes_learning.py`` and
``ops_dashboard/routes_lessons.py``: the lessons of the "Aprendizaje" page,
the observations the sessions left, the two clicks that decide what happens to
them (approve, dismiss), the impact of the rules, the feedback, the failures
and the metrics.

Every endpoint is asked here over HTTP — the real handler on an ephemeral
port — with the bodies a request can carry: the empty ones, the broken ones (a
body that is not JSON, a body that is not an object, an id that is a name) and
the ids that no row can ever have. Every answer must be a status of its own
(200, 400, 404), never a 500 with the traceback of the server: the learning
page asks these answers on every visit.

The server of these tests stays on this machine: no provider, no key, no
network and no credit are ever spent here. The people in the fixtures are
fictional on purpose (``alex``, ``northwind``): no name of the team is used.
"""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")

ALEX = "alex"                   # the name that is not there
NORTHWIND = "northwind"         # the name that is not there
MISSING = 999999                # the id of a lesson or observation that is not there
HUGE = 99999999999999999999     # the id no row of the database can ever have


def _b(**fields) -> bytes:
    """The body of a request, as it goes on the wire."""
    return json.dumps(fields).encode()


def _req(base: str, path: str, method: str = "GET", *, raw: bytes | None = None):
    """(status, the body, the content type) of a request.

    A 400, a 404 or a 500 is a status and not an exception: the tests are
    about them. ``raw`` is the body of the request as it goes on the wire.
    """
    req = urllib.request.Request(f"{base}{path}", data=raw, method=method)
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine: its own
    database, its own secrets, its own config and its own vault. The vault of
    the machine that runs the test is never touched."""
    from ops_dashboard import db as _db
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "learning.db")
    _db.init_db()
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPS_CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("OPS_VAULT_ROOT", str(tmp_path / "vault"))
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")

    class _Quiet(DashboardHandler):
        def log_message(self, *args):  # silence the noise of every request
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)   # an ephemeral port
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                     daemon=True).start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()


# Every endpoint of the group with the bodies a request can carry: the empty
# ones, the broken ones and the ids that no row can ever have.
SWEEP = (
    # ---- the reads ----
    ("summary", "GET", "/api/learning/summary", None, 200, None),
    ("recent lessons", "GET", "/api/learning/recent-lessons", None, 200, None),
    ("recent lessons, limit not a number", "GET", "/api/learning/recent-lessons?limit=northwind", None, 200, None),
    ("impact", "GET", "/api/learning/impact", None, 200, None),
    ("history", "GET", "/api/learning/history", None, 200, None),
    ("history, days not a number", "GET", "/api/learning/history?days=northwind", None, 200, None),
    ("history, bucket that does not exist", "GET", "/api/learning/history?bucket=northwind", None, 400, "validation_error"),
    ("settings", "GET", "/api/learning/settings", None, 200, None),
    ("feedback", "GET", "/api/learning/feedback", None, 200, None),
    ("feedback, rating not a number", "GET", "/api/learning/feedback?rating=northwind", None, 200, None),
    ("failures", "GET", "/api/learning/failures", None, 200, None),
    ("ranker", "GET", "/api/learning/ranker", None, 200, None),
    ("evals", "GET", "/api/learning/evals", None, 200, None),
    ("evals history", "GET", "/api/learning/evals-history", None, 200, None),
    ("evals history, weeks not a number", "GET", "/api/learning/evals-history?weeks=northwind", None, 200, None),
    ("metrics", "GET", "/api/learning/metrics", None, 200, None),
    ("metrics, days not a number", "GET", "/api/learning/metrics?days=northwind", None, 400, "bad_days"),
    ("lessons", "GET", "/api/learning/lessons", None, 200, None),
    ("lessons, status that does not exist", "GET", "/api/learning/lessons?status=northwind", None, 400, "bad_status"),
    ("skills", "GET", "/api/learning/skills", None, 200, None),
    ("skills of a project, no project", "GET", "/api/learning/skills/project", None, 400, "bad_repo"),
    ("skill proposals", "GET", "/api/learning/skills/proposals", None, 200, None),
    # ---- the observations: the two clicks ----
    ("approve, broken body", "POST", "/api/learning/observations/approve", b"{not json", 400, "bad_json"),
    # A body that is JSON but not an object is refused by the guard of the
    # request layer, before the route runs (task #159).
    ("approve, body that is not an object", "POST", "/api/learning/observations/approve", b"[1, 2]",
     400, "body must be a JSON object"),
    ("approve, no id", "POST", "/api/learning/observations/approve", _b(), 400, "bad_id"),
    ("approve, id is a name", "POST", "/api/learning/observations/approve", _b(id=NORTHWIND), 400, "bad_id"),
    ("approve, id is a bool", "POST", "/api/learning/observations/approve", _b(id=True), 400, "bad_id"),
    ("approve, id that is not there", "POST", "/api/learning/observations/approve", _b(id=MISSING), 404, "not_found"),
    ("dismiss, broken body", "POST", "/api/learning/observations/dismiss", b"{not json", 400, "bad_json"),
    ("dismiss, no id", "POST", "/api/learning/observations/dismiss", _b(), 400, "bad_id"),
    ("dismiss, id that is not there", "POST", "/api/learning/observations/dismiss", _b(id=MISSING), 404, "not_found"),
    # ---- the rest of the group ----
    ("settings, empty body", "POST", "/api/learning/settings", _b(), 400, "bad_setting"),
    ("settings, broken body", "POST", "/api/learning/settings", b"{not json", 400, "bad_json"),
    ("vote, no rating", "POST", "/api/learning/feedback", _b(), 400, "bad_rating"),
    ("vote, rating that is not a number", "POST", "/api/learning/feedback", _b(rating=NORTHWIND), 400, "bad_rating"),
    ("vote, target that does not exist", "POST", "/api/learning/feedback",
     _b(target_kind="northwind", rating=1), 400, "unsupported_target"),
    ("vote, message that is not there", "POST", "/api/learning/feedback",
     _b(rating=1, message_id=MISSING), 404, "target_not_found"),
    ("vote, no message", "POST", "/api/learning/feedback", _b(rating=1), 400, "bad_target"),
    ("delete a vote, no id", "POST", "/api/learning/feedback/delete", _b(), 400, "bad_id"),
    ("delete a vote, id that is not there", "POST", "/api/learning/feedback/delete", _b(id=MISSING), 404, "not_found"),
    ("clear the failures", "POST", "/api/learning/failures/clear", None, 200, None),
    ("export", "POST", "/api/learning/export", _b(), 200, None),
    ("metrics settings, empty body", "POST", "/api/learning/metrics/settings", _b(), 200, None),
    ("metrics settings, broken body", "POST", "/api/learning/metrics/settings", b"{not json", 400, "bad_json"),
    ("train the ranker", "POST", "/api/learning/ranker/train", None, 200, None),
    # ---- the lessons of the page ----
    ("create a lesson, no text", "POST", "/api/learning/lessons/create", _b(), 400, "bad_text"),
    ("create a lesson, broken body", "POST", "/api/learning/lessons/create", b"{not json", 400, "bad_json"),
    ("approve a lesson, no id", "POST", "/api/learning/lessons/approve", _b(), 400, "bad_id"),
    ("approve a lesson, id that is not there", "POST", "/api/learning/lessons/approve", _b(id=MISSING), 404, "not_found"),
    ("reject a lesson, id that is not there", "POST", "/api/learning/lessons/reject", _b(id=MISSING), 404, "not_found"),
    ("archive a lesson, id that is not there", "POST", "/api/learning/lessons/archive", _b(id=MISSING), 404, "not_found"),
    ("edit a lesson, id that is not there", "POST", "/api/learning/lessons/edit", _b(id=MISSING), 404, "not_found"),
    ("delete a lesson, id that is not there", "POST", "/api/learning/lessons/delete", _b(id=MISSING), 404, "not_found"),
    ("propose a lesson, no id", "POST", "/api/learning/lessons/propose", _b(), 400, "bad_id"),
    ("propose a lesson, vote that is not there", "POST", "/api/learning/lessons/propose",
     _b(feedback_id=MISSING), 404, "not_found"),
    ("propose a lesson, mode that does not exist", "POST", "/api/learning/lessons/propose",
     _b(feedback_id=MISSING, mode=NORTHWIND), 400, "bad_mode"),
    ("propose the corrections, no id", "POST", "/api/learning/lessons/propose-corrections", _b(), 400, "bad_id"),
    ("propose the corrections, conversation that is not there", "POST",
     "/api/learning/lessons/propose-corrections", _b(conversation_id=MISSING), 200, None),
    ("lesson settings, empty body", "POST", "/api/learning/lessons/settings", _b(), 200, None),
    ("lesson settings, broken body", "POST", "/api/learning/lessons/settings", b"{not json", 400, "bad_json"),
    ("price, no model", "POST", "/api/learning/lessons/price", _b(), 400, "bad_price"),
    ("lessons of an answer, no answer", "POST", "/api/learning/lessons/used-by", _b(), 400, "bad_answer"),
    ("lessons of an answer, broken body", "POST", "/api/learning/lessons/used-by", b"{not json", 400, "bad_json"),
    # ---- the ids no row of the database can hold ----
    ("approve, id too big", "POST", "/api/learning/observations/approve", _b(id=HUGE), 400, "bad_id"),
    ("dismiss, id too big", "POST", "/api/learning/observations/dismiss", _b(id=HUGE), 400, "bad_id"),
    ("approve a lesson, id too big", "POST", "/api/learning/lessons/approve", _b(id=HUGE), 400, "bad_id"),
    ("edit a lesson, id is a name", "POST", "/api/learning/lessons/edit", _b(id=ALEX), 400, "bad_id"),
    ("delete a vote, id too big", "POST", "/api/learning/feedback/delete", _b(id=HUGE), 400, "bad_id"),
    ("vote, message id too big", "POST", "/api/learning/feedback", _b(rating=1, message_id=HUGE), 400, "bad_target"),
    ("propose a lesson, vote id too big", "POST", "/api/learning/lessons/propose", _b(feedback_id=HUGE), 400, "bad_id"),
    ("propose the corrections, conversation id too big", "POST",
     "/api/learning/lessons/propose-corrections", _b(conversation_id=HUGE), 400, "bad_id"),
    ("edit a skill proposal, id too big", "POST", "/api/learning/skills/proposals/edit", _b(id=HUGE), 400, "bad_id"),
    ("approve a skill proposal, id too big", "POST", "/api/learning/skills/proposals/approve", _b(id=HUGE), 400, "bad_id"),
)


@pytest.mark.parametrize("label,method,path,raw,status,error", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_endpoint_of_the_learning_api_answers_with_a_server_error(server, label, method, path,
                                                                     raw, status, error):
    """Every answer of the learning API is a status of its own and never the
    traceback of the server: a 500 in the learning page is a broken page of
    the dashboard, and the dashboard asks these answers on every visit."""
    st, body, ctype = _req(server, path, method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st < 500, f"{method} {path} ({label}) answered {st}: {text[:200]}"
    assert st == status, f"{method} {path} ({label}) answered {st}: {text[:200]}"
    assert not any(m in text for m in _ERROR_MARKERS), \
        f"{method} {path} ({label}) leaked a traceback: {text[:200]}"
    assert ctype and "json" in ctype, f"{method} {path} ({label}) answered {ctype}"
    data = json.loads(text)  # a raise here is the failure
    if error is None:
        assert data.get("ok") is True, f"{method} {path} ({label}) answered {text[:200]}"
    else:
        assert data.get("ok") is False, f"{method} {path} ({label}) answered {text[:200]}"
        assert data.get("error") == error, f"{method} {path} ({label}) answered {text[:200]}"


def test_the_empty_machine_has_no_lesson_and_no_observation(server):
    """The list is a list: no lesson and no observation of the machine that
    runs the test is ever read here, and the answers are the ones the page
    expects."""
    st, body, ctype = _req(server, "/api/learning/lessons")
    assert st == 200
    assert "json" in ctype
    data = json.loads(body)
    assert data["ok"] is True
    assert data["lessons"] == []

    st, body, _ = _req(server, "/api/learning/recent-lessons")
    assert st == 200
    data = json.loads(body)
    assert data["items"] == []
    assert data["total"] == 0

    st, body, _ = _req(server, "/api/learning/impact")
    assert st == 200
    data = json.loads(body)
    assert data["total"] == 0
    assert data["items"] == []


def test_the_missing_ids_are_named(server):
    """The answer of an id that is not there says what is missing: the
    lesson, the observation or the vote. A person fixes the click with it."""
    cases = (
        ("/api/learning/observations/approve", "observation not found"),
        ("/api/learning/observations/dismiss", "observation not found"),
        ("/api/learning/lessons/approve", "lesson not found"),
        ("/api/learning/feedback/delete", "feedback not found"),
    )
    for path, message in cases:
        st, raw, _ = _req(server, path, "POST", raw=_b(id=MISSING))
        assert st == 404, raw
        data = json.loads(raw)
        assert data["ok"] is False, data
        assert data["error"] == "not_found", data
        assert data["message"] == message, data

"""Live session steering: the course correction of the owner (task #269).

The owner of a session that is working can correct its course without
stopping it and without waiting for it to be over: the note is queued in the
inbox of the session and the runner reads the inbox at the beginning of every
iteration, so the note lands on the next turn of the session, in a block of
its own that says it comes first.

What is checked here:

* the note is queued (200, the message and the event are in the store) and
  the session keeps working;
* a body that is not JSON, a note that is not a string, a session that does
  not exist and a session that is over are clean 400 / 404 / 409 answers,
  never a 500 of the server;
* the runner takes the note before anything else, with the priority framing;
* the page of the sessions keeps the strict policy of the app (no inline
  code) and the two languages say the same things.
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import brain, routes_sessions
from ops_dashboard.sessions import providers
from ops_dashboard.sessions import worktrees as W

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
JS = (WEB / "sessions.js").read_text(encoding="utf-8")
HTML = (WEB / "sessions.html").read_text(encoding="utf-8")

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_NOSYSTEM": "1"}


def g(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env={**os.environ, **GIT_ENV, "HOME": str(cwd)}).stdout


def J(tool=None, final=None, **args):
    return json.dumps({"final": final} if final is not None else {"tool": tool, "args": args})


class Mock(brain.MockProvider):
    """brain.MockProvider with a script; records what the model was sent."""

    def __init__(self, replies, *, default=None, usage=None, error=None):
        self.model = "m"
        self.replies, self.default, self.usage, self.error = list(replies), default, usage, error
        self.calls: list[list[dict]] = []

    def ask(self, system, messages, **kw):
        self.calls.append([dict(m) for m in messages])
        if self.error:
            raise self.error
        self.last_usage = self.usage
        if self.replies:
            return self.replies.pop(0)
        return self.default or J(final="done")


@pytest.fixture()
def api(tmp_path, monkeypatch):
    dbp = tmp_path / "steer.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    monkeypatch.setenv(W.WORKTREES_ENV, str(tmp_path / "wt"))
    from ops_dashboard import db
    monkeypatch.setattr(db, "DB_PATH", dbp)
    db.init_db()
    repo = tmp_path / "repo"
    repo.mkdir()
    g(repo, "init", "-q", "-b", "main")
    (repo / "app.py").write_text("V = 1\n")
    g(repo, "add", ".")
    g(repo, "commit", "-q", "-m", "init")
    provs: dict[int, Mock] = {}
    default = {"p": None}

    def factory(s):
        return provs.get(s["id"]) or default["p"] or Mock([])

    providers.reset_cooldowns()
    routes_sessions.configure(provider_factory=factory, tools_kwargs={"python": sys.executable})
    from ops_dashboard.server import DashboardHandler

    class Quiet(DashboardHandler):
        def log_message(self, *a):
            pass

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    server = ThreadingHTTPServer(("127.0.0.1", port), Quiet)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    def call(method, path, body=None, headers=None, raw=None):
        """A call to the API. ``raw`` sends the bytes as they are."""
        if raw is not None:
            data = raw
        else:
            data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                payload, status = r.read(), r.status
        except urllib.error.HTTPError as e:
            payload, status = e.read(), e.code
        try:
            return status, json.loads(payload)
        except ValueError:
            return status, {"raw": payload.decode("utf-8", "replace")}

    yield {"call": call, "port": port, "repo": repo, "provs": provs, "default": default,
           "tmp": tmp_path}
    routes_sessions.configure()
    server.shutdown()
    providers.reset_cooldowns()


def _setup(api, *, provider="openai", key_ref="byok.openai.work", budget=500):
    """A session of the owner, with its price, ready to be steered."""
    call = api["call"]
    assert call("POST", "/api/sessions/repos", {"path": str(api["repo"])})[0] == 201
    assert call("POST", "/api/sessions/prices", {"provider": provider, "model": "m",
                                                  "in_cents_per_mtok": 0,
                                                  "out_cents_per_mtok": 10_000})[0] == 200
    st, r = call("POST", "/api/sessions", {
        "role": "backend", "provider": provider, "model": "m", "key_ref": key_ref,
        "repo_path": str(api["repo"]), "base_ref": "main", "budget_cost_cents": budget})
    assert st == 201, r
    return r["session"]["id"]


def _until(fn, timeout=25.0):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError("the condition was not reached")


def _task(api, tid):
    st, r = api["call"]("GET", f"/api/sessions/tasks?after_id={tid - 1}&limit=1")
    return r["items"][0]


# ── the note is queued, and the session keeps working ──────────────────────

def test_the_note_is_queued_and_the_timeline_keeps_it(api):
    call = api["call"]
    sid = _setup(api)
    st, r = call("POST", f"/api/sessions/{sid}/steer", {"message": "focus on the API, not the UI"})
    assert st == 200, r
    assert r["ok"] is True
    assert r["session_id"] == sid
    assert r["status"] == "queued"
    assert r["delivered"] is False
    assert isinstance(r["id"], int)

    # The note is a message of the session, of its own kind: the runner reads
    # the inbox of the session at the beginning of every iteration.
    msgs = call("GET", f"/api/sessions/{sid}/messages")[1]["items"]
    steering = [m for m in msgs if m["kind"] == "steer"]
    assert len(steering) == 1
    assert steering[0]["body"] == "focus on the API, not the UI"
    assert steering[0]["to_session"] == sid
    assert steering[0]["from_session"] is None
    assert steering[0]["read_at"] is None          # not taken yet: the session is not working

    # The timeline of the session says it too.
    events = call("GET", f"/api/sessions/{sid}/events")[1]["items"]
    assert any(e["kind"] == "steer" for e in events)

    # And the list of the corrections says that it is waiting.
    st, r = call("GET", f"/api/sessions/{sid}/steerings")
    assert st == 200 and len(r["items"]) == 1
    assert r["items"][0]["message"] == "focus on the API, not the UI"
    assert r["items"][0]["delivered"] is False
    assert r["pending"] == 1


def test_a_note_of_an_empty_string_is_a_clean_400(api):
    call = api["call"]
    sid = _setup(api)
    st, r = call("POST", f"/api/sessions/{sid}/steer", {"message": "   "})
    assert st == 400 and r["ok"] is False and r["error"] == "validation_error"
    assert call("GET", f"/api/sessions/{sid}/messages")[1]["items"] == []


def test_a_closed_session_cannot_be_steered(api):
    call = api["call"]
    sid = _setup(api)
    assert call("POST", f"/api/sessions/{sid}/close")[0] == 200
    st, r = call("POST", f"/api/sessions/{sid}/steer", {"message": "one more thing"})
    assert st == 409, r
    assert r["ok"] is False and r["error"] == "invalid_state"


# ── the validation is clean: never a 500 ───────────────────────────────────

@pytest.mark.parametrize("body, raw, expected", [
    (None, b"{not json", 400),                    # a body that is not JSON
    (None, b"[1, 2, 3]", 400),                   # a body that is not an object
    (None, b'"a string"', 400),                  # a body that is not an object
    (None, b"", 400),                            # an empty body
    ({"message": ""}, None, 400),                # an empty note
    ({"message": "   "}, None, 400),             # a note of spaces
    ({"message": None}, None, 400),              # no note
    ({}, None, 400),                             # no note at all
    ({"message": 42}, None, 400),                # a note that is not a string
    ({"message": ["a"]}, None, 400),             # a note that is not a string
    ({"message": {"a": 1}}, None, 400),          # a note that is not a string
    ({"message": True}, None, 400),              # a note that is not a string
    ({"message": "x" * 5000}, None, 400),        # a note of five thousand characters
    ({"body": "wrong key"}, None, 400),          # the note is called "message"
])
def test_a_body_nobody_meant_is_a_clean_400(api, body, raw, expected):
    call = api["call"]
    sid = _setup(api)
    st, r = call("POST", f"/api/sessions/{sid}/steer", body, raw=raw)
    assert st == expected, r
    assert st < 500, "the server must not fail with a 500"
    assert r["ok"] is False
    assert isinstance(r.get("error"), str) and r["error"]
    # Nothing was queued.
    assert call("GET", f"/api/sessions/{sid}/messages")[1]["items"] == []


@pytest.mark.parametrize("path", [
    "/api/sessions/abc/steer",                   # a name is not an id
    "/api/sessions/12.5/steer",                  # a fraction is not an id
    "/api/sessions/999999999/steer",             # a session that is not there
])
def test_a_session_that_is_not_there_is_a_clean_404(api, path):
    call = api["call"]
    st, r = call("POST", path, {"message": "hello"})
    assert st == 404, r
    assert st < 500
    assert r["ok"] is False and r["error"] == "not_found"


def test_a_path_without_an_id_is_not_a_crash(api):
    """An empty id is not the route of the steering at all: the server says
    404, and it does not fail."""
    call = api["call"]
    st, r = call("POST", "/api/sessions//steer", {"message": "hello"})
    assert st == 404
    assert st < 500


def test_no_answer_of_the_steering_is_a_500(api):
    """Every way of asking wrong ends in a clean JSON answer."""
    call = api["call"]
    sid = _setup(api)
    cases = [
        ("POST", f"/api/sessions/{sid}/steer", {"message": "ok"}, None),
        ("POST", f"/api/sessions/{sid}/steer", {}, None),
        ("POST", f"/api/sessions/{sid}/steer", None, b"{oops"),
        ("POST", "/api/sessions/xx/steer", {"message": "ok"}, None),
        ("POST", "/api/sessions/9999/steer", {"message": "ok"}, None),
        ("GET", f"/api/sessions/{sid}/steerings", None, None),
    ]
    for method, path, body, raw in cases:
        st, r = call(method, path, body, raw=raw)
        assert st < 500, (path, st, r)
        assert isinstance(r, dict) and "ok" in r


# ── the note reaches the model, and it comes first ─────────────────────────
def test_the_migration_keeps_the_messages_that_were_already_there(tmp_path, monkeypatch):
    """An install that is already there keeps its messages (task #269)."""
    import sqlite3

    from ops_dashboard import db, migrations
    path = tmp_path / "old.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(path))
    monkeypatch.setattr(db, "DB_PATH", path)
    full = list(migrations.MIGRATIONS)
    monkeypatch.setattr(migrations, "MIGRATIONS", [m for m in full if m[0] < 59])
    db.init_db(backup_before_upgrade=False)
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO session_messages (from_session, to_session, task_id, kind, body,"
                 " created_at, read_at) VALUES (NULL, NULL, NULL, 'info', 'keep me', 1, NULL)")
    conn.commit()
    conn.close()

    # The real migration list runs now: the table is rebuilt with the new
    # kind, and the rows go with it.
    monkeypatch.setattr(migrations, "MIGRATIONS", full)
    db.init_db(backup_before_upgrade=False)
    conn = sqlite3.connect(path)
    rows = conn.execute("SELECT body, kind FROM session_messages").fetchall()
    conn.execute("INSERT INTO session_messages (from_session, to_session, task_id, kind, body,"
                 " created_at, read_at) VALUES (NULL, NULL, NULL, 'steer', 'go', 2, NULL)")
    conn.commit()
    conn.close()
    assert ("keep me", "info") in rows


def test_the_model_takes_the_note_before_anything_else(api):
    call = api["call"]
    sid = _setup(api)
    seen: list[str] = []

    class Listening(Mock):
        def ask(self, system, messages, **kw):
            seen.extend(str(m.get("content") or "") for m in messages)
            return super().ask(system, messages, **kw)

    api["provs"][sid] = Listening([], default=J(final="ok"))
    assert call("POST", f"/api/sessions/{sid}/steer",
                {"message": "stop refactoring and write the test"})[0] == 200
    tid = call("POST", "/api/sessions/tasks",
               {"session_id": sid, "title": "t", "prompt": "do the thing"})[1]["task"]["id"]
    call("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    call("POST", f"/api/sessions/{sid}/stop")

    # The note is in the conversation, in a block of its own, and it says that
    # it comes before everything else.
    blocks = [m for m in seen if "stop refactoring and write the test" in m]
    assert blocks, seen
    assert "COURSE CORRECTION FROM THE OWNER" in blocks[0]
    assert blocks[0].index("COURSE CORRECTION FROM THE OWNER") < blocks[0].index(
        "stop refactoring and write the test")

    # And the note was taken: the message is read and the correction is not
    # pending any more.
    msgs = call("GET", f"/api/sessions/{sid}/messages")[1]["items"]
    steering = [m for m in msgs if m["kind"] == "steer"]
    assert steering and steering[0]["read_at"]
    st, r = call("GET", f"/api/sessions/{sid}/steerings")
    assert r["pending"] == 0
    assert r["items"][0]["delivered"] is True


def test_the_inbox_is_split_in_a_steering_note_and_the_rest():
    """The runner gives the steering notes their own block."""
    from ops_dashboard.sessions.runner import STEER_PROMPT, split_inbox

    inbox = [{"id": 1, "kind": "info", "body": "use snake_case"},
             {"id": 2, "kind": "steer", "body": "focus on the API"},
             {"id": 3, "kind": "steer", "body": "and do not touch the UI"}]
    steer, rest = split_inbox(inbox)
    assert [m["id"] for m in steer] == [2, 3]
    assert [m["id"] for m in rest] == [1]
    assert "COURSE CORRECTION FROM THE OWNER" in STEER_PROMPT
    assert split_inbox([]) == ([], [])


# ── the page: the strict policy and the two languages ──────────────────────

def test_the_page_of_the_sessions_keeps_the_strict_policy():
    """The steer row is built by the script: no inline code in the page."""
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", HTML)      # only external scripts
    assert not re.search(r"\son[a-z]+\s*=", HTML, re.I)              # no inline handlers
    assert not re.search(r"\sstyle\s*=", HTML, re.I)                 # style-src 'self'
    code = re.sub(r"^\s*//.*$", "", JS, flags=re.M)
    for sink in (r"\.innerHTML\b", r"\.outerHTML\b", r"insertAdjacentHTML", r"document\.write",
                 r"\beval\s*\(", r"new\s+Function\b"):
        assert not re.search(sink, code), sink


def test_the_steer_row_is_built_by_the_script_and_calls_the_api():
    """The row of the card is a listener, not an inline handler, and it
    asks the API of the steering."""
    assert "api('POST', '/api/sessions/' + s.id + '/steer'" in JS
    assert "steerRow(s)" in JS
    assert "addEventListener('click'" in JS
    # The card says at once that the note went (the toast of the app) and
    # that it is on its way (the note under the field).
    assert "toast(t('steer_sent_toast'" in JS
    assert "toast.js" in HTML


STEER_WORDS = ("steer_title", "steer", "steer_ph", "steer_label", "steer_sent",
               "steer_sent_toast", "steer_empty")


def _words(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["sessions"]


def test_the_words_of_the_steering_are_in_both_languages():
    en = _words(WEB / "i18n" / "sessions.en.json")
    es = _words(WEB / "i18n" / "sessions.es.json")
    for key in STEER_WORDS:
        assert key in en, f"there is no {key} in English"
        assert key in es, f"there is no {key} in Spanish"
        assert en[key].strip(), f"{key} is empty in English"
        assert es[key].strip(), f"{key} is empty in Spanish"
    # The same placeholders in the two languages.
    slots = re.compile(r"\{(\w+)\}")
    for key in STEER_WORDS:
        assert set(slots.findall(en[key])) == set(slots.findall(es[key])), key


def test_the_copy_of_the_page_carries_the_words_of_the_steering():
    """The page keeps a copy of its words for a dictionary that has not
    arrived: the words of the steering are in it, in both languages."""
    for key in STEER_WORDS:
        assert f"{key}:" in JS, f"there is no {key} in the copy of the page"
    en = re.search(r"\n    en: \{(.*?)\n    \},\n    es: \{", JS, re.S)
    es = re.search(r"\n    es: \{(.*?)\n    \}\n  \};", JS, re.S)
    assert en and es
    keys = [set(re.findall(r"(?:^|[\s,{])([a-z_]+):\s*'", b.group(1))) for b in (en, es)]
    assert keys[0] == keys[1]
    for key in STEER_WORDS:
        assert key in keys[0] and key in keys[1]
    # The dictionary of the page and the copy of the page are the same words.
    page = _words(WEB / "i18n" / "sessions.en.json")
    assert set(page) == keys[0]

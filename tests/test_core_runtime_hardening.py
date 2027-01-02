"""The runtime crashes of the core modules, fixed and locked in (task #297).

Eleven modules of the app had a path that ended in a ``TypeError`` or an
``AttributeError``: a body that was not there where a body was expected, a
name that was ``None`` where a name was expected, a list of text that was
joined as a list of objects. Each of them was a 500 of the server (or a
wake-up that never happened) in a place a person uses every day.

What is locked in here:

* the unit tests of every fixed path (the builder of the daily note, the
  prompt of a wake-up, the signature of a webhook, the state of the brain,
  the lead of the team, the thread of a chat);
* the HTTP tests of the Zero-500 promise of the routes that took a body
  from a caller (the clip of the browser, the question about the page, the
  schedule of a TaskFlow).

The tests do not need a network, a provider or a key: the database is a
throwaway one and the brain of the tests answers with a canned sentence.

    pytest tests/test_core_runtime_hardening.py -v
"""
from __future__ import annotations

import io
import json
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import (
    boardroom,
    ceo_channels,
    credentials,
    daily,
    db,
    db_connections,
    inbound_webhooks,
    routes_browser,
    scheduler,
    system_jobs,
    team_chat,
)

ROOT = Path(__file__).resolve().parents[1]

# The eleven modules this task locked into the typed-module ratchet.
LOCKED_MODULES = (
    "ops_dashboard/boardroom.py",
    "ops_dashboard/ceo_channels.py",
    "ops_dashboard/credentials.py",
    "ops_dashboard/daily.py",
    "ops_dashboard/db_connections.py",
    "ops_dashboard/inbound_webhooks.py",
    "ops_dashboard/routes_browser.py",
    "ops_dashboard/routes_taskflows.py",
    "ops_dashboard/scheduler.py",
    "ops_dashboard/system_jobs.py",
    "ops_dashboard/team_chat.py",
)


# ============================================================
# The fixtures
# ============================================================

@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    """A throwaway database, so a test never writes in the real one."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "ops.db")
    db.init_db()
    return db


@pytest.fixture()
def server(isolated_db):
    """The real handler of the product on an ephemeral port."""
    from ops_dashboard.server import DashboardHandler

    class _Quiet(DashboardHandler):
        def log_message(self, *_a):  # no noise of the requests in the output
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def _post(base, path, payload=None, *, raw=None):
    """(status, the answer as an object, the answer as text).

    A 400 is a status and not an exception: the tests are about them.
    """
    data = raw
    if data is None and payload is not None:
        data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(base + path, data=data, method="POST")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            text = response.read().decode("utf-8", "replace")
            status = response.status
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", "replace")
        status = exc.code
    try:
        return status, json.loads(text), text
    except ValueError:
        return status, None, text


class _FakeHandler:
    """The little of the request handler that the routes of the browser use.

    Enough for a route that reads a body and answers with JSON, without a
    socket in the way.
    """

    def __init__(self, body=b"", path="/api/web/clip"):
        self.headers = dict([("Content-Length", str(len(body)))])
        self.rfile = io.BytesIO(body)
        self.path = path
        self.sent = []

    def _send(self, status, payload, content_type="application/json; charset=utf-8"):
        self.sent.append((status, payload, content_type))

    def _is_local(self):
        return True

    @property
    def answer(self):
        """(status, the answer as an object) of the last answer."""
        status, payload, _content_type = self.sent[-1]
        return status, json.loads(payload.decode("utf-8"))


def _team_member(conn, name="Atlas (CTO)", role="cto"):
    """A member of a team, so the rows that point at one can be written."""
    now = int(time.time())
    conn.execute(
        "INSERT OR IGNORE INTO teams (key, name, type, created_at, updated_at) "
        "VALUES ('corp', 'Corp', 'mixed', 0, 0)")
    cur = conn.execute(
        "INSERT INTO team_members (team_id, name, type, role, status, capabilities, notes, "
        "level, is_ceo, created_at, updated_at) "
        "VALUES (1, ?, 'ai_agent', ?, 'active', '{}', '', 'ceo', 1, ?, ?)",
        (name, role, now, now))
    return int(cur.lastrowid)


# ============================================================
# The scheduler: the prompt of a wake-up
# ============================================================

def _fake_brain(monkeypatch, seen):
    """A brain that answers with a canned sentence and remembers the prompt."""
    from ops_dashboard import brain

    class _Provider:
        name = "fake"

        def available(self):
            return True

    def fake_ask(_prov, system, _messages, **kw):
        seen["system"] = system
        return ("the answer",)

    monkeypatch.setattr(brain, "resolve_provider", lambda name=None: _Provider())
    monkeypatch.setattr(brain, "ask_with_connector_tools", fake_ask)


def test_the_wake_up_survives_a_member_of_the_chain_without_a_name(isolated_db, monkeypatch):
    """A member of the chain without a name used to be a TypeError.

    The join of a None is a TypeError, and it killed the wake-up of the
    agent: the scheduled digest never reached the brain.
    """
    monkeypatch.setattr(db, "log_agent_action", lambda *a, **k: 1)
    monkeypatch.setattr(db, "get_member", lambda mid: dict(
        id=mid, name="Atlas", role="cto", level="ceo", capabilities="", model=None))
    monkeypatch.setattr(db, "get_member_chain", lambda mid: [
        dict(id=mid, name="Atlas"),
        dict(id=mid + 1, name=None),      # a member of the chain without a name
        dict(id=mid + 2, name="Root"),
    ])
    monkeypatch.setattr(db, "top_agent_memory", lambda mid, k=10: ["- (8/10) the week"])

    seen = dict()
    _fake_brain(monkeypatch, seen)

    result = scheduler._wake_agent(7, "do the thing")

    assert result.get("ok") is True, result
    assert "TypeError" not in str(result.get("error", ""))
    assert "Atlas → Root" in seen["system"]


def test_the_wake_up_survives_a_chain_of_members_without_any_name(isolated_db, monkeypatch):
    """A chain of nameless members falls back to the name of the agent."""
    monkeypatch.setattr(db, "log_agent_action", lambda *a, **k: 1)
    monkeypatch.setattr(db, "get_member", lambda mid: dict(
        id=mid, name="Atlas", role="cto", level="ceo", capabilities="", model=None))
    monkeypatch.setattr(db, "get_member_chain", lambda mid: [dict(id=mid, name=None)])
    monkeypatch.setattr(db, "top_agent_memory", lambda mid, k=10: [])

    seen = dict()
    _fake_brain(monkeypatch, seen)

    result = scheduler._wake_agent(7, "do the thing")

    assert result.get("ok") is True, result
    assert "Reporting chain (self → top): Atlas" in seen["system"]
    assert "(no memories yet)" in seen["system"]


def test_the_memory_of_an_agent_is_a_list_of_lines(isolated_db):
    """The memory of an agent is text, and it says so.

    The lines were joined as if they were objects: the join of a dict is a
    TypeError, and the prompt of the agent never reached the brain.
    """
    now = int(time.time())
    with db.db() as conn:
        agent_id = _team_member(conn, "Atlas (CTO)", "cto")
        conn.execute(
            "INSERT INTO agent_memory (agent_id, content, tags, importance, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (agent_id, "the week in one line", "[]", 8, now, now))

    lines = db.top_agent_memory(agent_id, k=5)

    assert lines, "the memory of the agent is empty"
    assert all(isinstance(line, str) for line in lines), lines
    assert "\n".join(lines)


# ============================================================
# The daily note
# ============================================================

def test_the_daily_note_collects_the_day(isolated_db):
    """The buckets of the day are lists of objects, and the note is written.

    The builder of the day appended a dict to a list of text: the note of
    the day was never written.
    """
    conversation = db.create_conversation("the week")
    db.add_message(conversation, "user", "hello")

    day = time.strftime("%Y-%m-%d")
    data = daily.collect_day(day)

    assert data["day"] == day
    for bucket in ("brain_convos", "todos_completed", "ideas", "urls", "docs"):
        assert isinstance(data[bucket], list), bucket
    assert data["brain_convos"], "the conversation of the day is not in the note"

    markdown = daily.render_markdown(data)
    assert markdown.startswith("# " + day)
    assert "brain conversations" in markdown


def test_the_daily_note_of_a_day_without_anything_is_written(isolated_db):
    """A day with nothing in it is still a note."""
    data = daily.collect_day(time.strftime("%Y-%m-%d"))
    assert daily.render_markdown(data)


# ============================================================
# The browser: a body that is not there
# ============================================================

def test_a_clip_without_a_payload_is_a_clean_400(monkeypatch):
    """A body reader that gives nothing must not crash the route.

    The clip was saved with a body that was not there: an AttributeError
    inside the route, which the guard turned into a 503 of "unavailable".
    Now it is a 400 that says what is wrong.
    """
    monkeypatch.setattr(routes_browser, "_read_body", lambda handler: (None, ""))

    handler = _FakeHandler()
    routes_browser.web_clip(handler)

    status, body = handler.answer
    assert status == 400
    assert body["ok"] is False
    assert body["error"] == "bad_payload"


def test_a_question_about_a_page_without_a_body_is_a_clean_400(monkeypatch):
    """The same for the question: it read the body before it checked it.

    That was a 500 of the server: the route of the browser answers with a
    400, a 404 or a clean 503, never with a traceback.
    """
    monkeypatch.setattr(routes_browser, "_read_body", lambda handler: (None, ""))

    handler = _FakeHandler(path="/api/brain/ask-page")
    routes_browser.brain_ask_page(handler)

    status, body = handler.answer
    assert status == 400
    assert body["ok"] is False
    assert body["error"] == "bad_payload"


def test_a_clip_of_a_page_answers_with_its_clip(monkeypatch):
    """The route still works when the body is there."""
    monkeypatch.setattr(routes_browser, "_read_body", lambda handler: (
        dict(url="https://northwind.example/releases", text="Northwind 4.2 is out."), ""))

    handler = _FakeHandler()
    monkeypatch.setattr("ops_dashboard.web_clip.save_clip",
                        lambda payload: dict(ok=True, path="/clip.md", title="Northwind"))

    routes_browser.web_clip(handler)

    status, body = handler.answer
    assert status == 200
    assert body["ok"] is True


def test_the_browser_routes_answer_with_json_and_never_with_a_500(server):
    """The Zero-500 promise of the browser, over the wire.

    A body that is not JSON, a body that is not an object and a body that
    is not there are all a 400 with the reason.
    """
    for path in ("/api/web/clip", "/api/brain/ask-page"):
        for raw in (b"{not json", b"[1, 2]", b"", b"null"):
            status, body, text = _post(server, path, raw=raw)
            assert status != 500, (path, raw, text[:200])
            assert status in (400, 413), (path, raw, status)
            assert body is not None, (path, raw, text[:200])
            assert body["ok"] is False


# ============================================================
# The TaskFlows: the id of the template
# ============================================================

def test_a_schedule_without_a_template_is_refused_with_a_400(server):
    """A body without a template is a 400 of the caller.

    The route asked the library to create a schedule of a template that was
    not there; now it says what is wrong before it asks.
    """
    status, body, text = _post(server, "/api/taskflows/schedules", dict())
    assert status == 400, text[:200]
    assert body["ok"] is False
    assert body["error"] == "template_id_required"


def test_a_schedule_with_a_template_that_is_not_text_is_refused_with_a_400(server):
    """A template that is not text is a 400 too."""
    status, body, text = _post(server, "/api/taskflows/schedules", dict(template_id=123))
    assert status == 400, text[:200]
    assert body["ok"] is False
    assert body["error"] == "bad_request"


def test_the_schedules_of_a_taskflow_survive_the_bodies_that_are_wrong(server):
    """Every wrong body is a 400 or a 404, and never a 500."""
    for raw in (b"{not json", b"[]", b"null", b"{}",
                json.dumps(dict(template_id=None)).encode(),
                json.dumps(dict(template_id="")).encode(),
                json.dumps(dict(template_id=["a"])).encode()):
        status, body, text = _post(server, "/api/taskflows/schedules", raw=raw)
        assert status != 500, (raw, text[:200])
        assert status in (400, 404), (raw, status)
        assert body is not None and body["ok"] is False, (raw, text[:200])


# ============================================================
# The webhooks: the signature
# ============================================================

def test_the_signature_of_a_body_is_the_same_for_text_and_bytes():
    """The secret of a webhook is text or bytes, and the body too.

    The signature of the two has to be the same, or a delivery of a
    webhook that reads its secret from the keychain is refused.
    """
    secret = "shhh"
    body = "{\"event\": \"push\"}"

    assert inbound_webhooks.sign(secret, body) == inbound_webhooks.sign(secret, body.encode())
    assert inbound_webhooks.sign(secret.encode(), body) == inbound_webhooks.sign(secret, body)
    assert inbound_webhooks.sign(secret.encode(), body.encode()) == inbound_webhooks.sign(secret, body)


def test_a_signature_made_with_a_bytes_secret_is_accepted():
    """The header of the signature is the one of the delivery."""
    secret = b"shhh"
    body = b"{\"event\": \"push\"}"
    signature = inbound_webhooks.sign(secret, body)

    assert inbound_webhooks.verify_signature(secret, body, "sha256=" + signature)
    assert inbound_webhooks.verify_signature(secret, body, signature)
    assert not inbound_webhooks.verify_signature(secret, body, "sha256=" + "0" * 64)


# ============================================================
# The credentials: the state of the brain
# ============================================================

def test_the_brain_rows_survive_a_state_without_the_plain_providers(monkeypatch):
    """A state without the list of the providers in the open is not a crash.

    The membership of a None is a TypeError, and the panel of the
    credentials is the page that says where every key of the app lives.
    """
    from ops_dashboard import byok_keys

    monkeypatch.setattr(byok_keys, "status", lambda cfg: dict())

    rows = credentials._brain_rows()

    assert rows, "the panel has no rows for the brain"
    assert all(row["group"] == "brain" for row in rows)


def test_the_brain_rows_survive_a_state_with_a_nothing_there(monkeypatch):
    """The same when the list is there but empty of everything."""
    from ops_dashboard import byok_keys

    monkeypatch.setattr(byok_keys, "status",
                        lambda cfg: dict(plaintext_providers=None))

    rows = credentials._brain_rows()

    assert rows
    assert all(row["where"] in ("plaintext", "keychain", "encrypted", "nowhere")
               for row in rows)


# ============================================================
# The connections: the Fernet
# ============================================================

def test_a_connection_without_fernet_reads_as_empty(monkeypatch):
    """Without the library there is nothing to decrypt: an empty dict.

    The check was "if not Fernet", and a class is always true: the
    decryption was attempted with a None.
    """
    monkeypatch.setattr(db_connections, "_HAS_FERNET", False)

    assert db_connections._decrypt_credentials("enc:whatever") == {}
    assert db_connections._decrypt_credentials(None) == {}
    assert db_connections._decrypt_credentials("") == {}


def test_the_credentials_of_a_connection_come_back_as_they_went_in():
    """The round trip of the credentials of a connection."""
    creds = dict(token="s3cret", account="42")

    blob = db_connections._encrypt_credentials(creds)

    assert blob.startswith("enc:")
    assert db_connections._decrypt_credentials(blob) == creds


# ============================================================
# The team chat: the lead, the thread and the groups
# ============================================================

def test_the_lead_of_a_team_without_a_ceo_is_nothing():
    """A team without a CEO has no lead, and the caller knows it.

    The list of the candidates carried a None in it: a lead that looked
    like an agent and was not one.
    """
    assert team_chat._pick_lead([]) is None
    assert team_chat._pick_lead([dict(key="m:1", role="cto", project="")]) is None


def test_the_lead_of_a_team_is_the_ceo_without_a_project():
    """The CEO of the holding comes before the CEO of a project."""
    agents = [
        dict(key="m:1", role="cto", project=""),
        dict(key="m:2", role="ceo", project="alpha"),
        dict(key="m:3", role="ceo", project=""),
    ]

    assert team_chat._pick_lead(agents)["key"] == "m:3"


def test_a_new_thread_of_a_chat_has_an_id(isolated_db):
    """The thread of a chat is a number.

    The id of the row was read as if it were always there: a row without
    one was an int(None), a TypeError in the middle of a chat.
    """
    thread_id = team_chat._new_thread("brain", "direct", "hello")

    assert isinstance(thread_id, int)
    assert thread_id > 0


def test_the_groups_of_the_sidebar_are_sorted_with_the_general_one_last():
    """The general group is the last one, and the rest are in order."""
    groups = team_chat.thread_groups([
        dict(project_key="general"),
        dict(project_key="beta"),
        dict(project_key="alpha"),
    ])

    assert [group["key"] for group in groups] == ["alpha", "beta", "general"]
    assert groups[-1]["count"] == 1


def test_the_groups_of_the_sidebar_survive_a_name_that_is_not_text(monkeypatch):
    """A group whose name is not text is sorted as text, not crashed."""
    monkeypatch.setattr(team_chat.chat_projects, "group_name", lambda key: None)

    groups = team_chat.thread_groups([dict(project_key="alpha")])

    assert len(groups) == 1
    assert groups[0]["key"] == "alpha"


def test_a_turn_of_a_chat_knows_its_agent(isolated_db, monkeypatch):
    """The agent of a turn is there, or the turn does not exist."""
    class _Provider:
        name = "fake"

        def available(self):
            return True

    monkeypatch.setattr(team_chat.brain, "resolve_provider", lambda *a, **k: _Provider())

    with pytest.raises(LookupError):
        team_chat.ChatTurn("nobody-at-all", "hello")


# ============================================================
# The boardroom, the channels and the jobs of the system
# ============================================================

def test_the_vault_of_the_boardroom_takes_the_ids_and_the_dates(isolated_db):
    """The feed of the vault is asked with numbers, not only with text."""
    now = int(time.time())
    with db.db() as conn:
        member_id = _team_member(conn)
        conn.execute(
            "INSERT INTO boardroom_decisions (user_id, member_id, kind, title, body, created_at) "
            "VALUES (NULL, ?, ?, ?, ?, ?)",
            (member_id, "decision", "the decision", "{}", now))

    feed = boardroom.vault_feed(limit=5, member_id=member_id, since=0)

    assert isinstance(feed, list)
    assert feed, "the decision of the day is not in the feed"
    assert feed[0]["title"] == "the decision"


def test_a_channel_that_cannot_be_reached_says_why(isolated_db, monkeypatch):
    """A channel of a platform the app does not know is an error of text.

    The error of a delivery is text or nothing: a delivery that went well
    has no error, and the row of the channel says so with a NULL.
    """
    with db.db() as conn:
        ceo_id = _team_member(conn, "Holding CEO", "ceo")
        conn.execute(
            "INSERT INTO ceo_channels (ceo_id, platform, target_id, target_name, enabled, "
            "direction, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (ceo_id, "carrier-pigeon", "home", "Home", 1, "outbound", 0, 0))

    answer = ceo_channels.publish_outbound(ceo_id, "hello")

    assert answer["ok"] is True
    assert len(answer["deliveries"]) == 1
    delivery = answer["deliveries"][0]
    assert delivery["ok"] is False
    assert isinstance(delivery["error"], str) and delivery["error"]


def test_the_overview_of_the_jobs_of_the_system_counts_them(isolated_db):
    """The panel of the jobs counts the jobs by their state."""
    overview = system_jobs.overview(now=int(time.time()))

    assert overview["ok"] is True
    assert isinstance(overview["jobs"], list)
    assert isinstance(overview["counts"], dict)
    assert all(isinstance(value, int) for value in overview["counts"].values())


# ============================================================
# The ratchet
# ============================================================

def test_the_eleven_modules_are_in_the_typed_module_ratchet():
    """A module out of the ratchet is a module nobody type checks."""
    ratchet = (ROOT / "scripts" / "mypy-ratchet.txt").read_text(encoding="utf-8")
    listed = [line.strip() for line in ratchet.splitlines() if line.strip()]

    for module in LOCKED_MODULES:
        assert module in listed, f"{module} is not in scripts/mypy-ratchet.txt"
    assert len(listed) == len(set(listed)), "the ratchet has the same module twice"

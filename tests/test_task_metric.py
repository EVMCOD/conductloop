"""A coding task says which number of the product it moves (task #158).

The last forty tasks of this repository were "add tests to route X": work
that moved no number, because nothing asked for one. A task born in the chat
now carries the number it moves — an eval score, the share of routes that
answer 500, a time — the card of the chat shows it and the session reads it.
A task that names none is not started: the session asks for it in its first
turn and the task goes back to the queue.
"""
from __future__ import annotations

import pytest
from test_sessions_api import J, Mock, _setup, _task, _until, api  # noqa: F401

from ops_dashboard import brain, code_delegate, team_chat
from ops_dashboard.sessions import objective

WITH_NUMBER = ("add a notes.txt file and commit so the evals score goes from 48/48 to 49/49")
WITHOUT_NUMBER = "add a test to route X"
# The chat only opens a code session for a message that looks like a change
# of code, so these two name a file.
CHAT_WITH_NUMBER = "fix the bug in app.py so the evals score goes from 48/48 to 49/49"
CHAT_WITHOUT_NUMBER = "add a test to app.py"


def _minimax(monkeypatch) -> None:
    cfg = {"default_provider": "minimax", "minimax_base_url": brain.MINIMAX_CODING_PLAN_URL}
    monkeypatch.setattr(brain, "_load_config", lambda: dict(cfg))


# ── reading the number out of a text ───────────────────────────────────────

@pytest.mark.parametrize("text,expected", [
    ("raise the evals score from 48/48 to 52/52", "raise the evals score from 48/48 to 52/52"),
    ("make the share of routes that answer 500 go from 2% to 0%",
     "make the share of routes that answer 500 go from 2% to 0%"),
    ("the response time under 200 ms", "the response time under 200 ms"),
    ("Bring the evals up. Target: 52/52.", "Bring the evals up. Target: 52/52."),
    ("add tests to route X", None),
    ("fix the bug in app.py", None),
    ("add a test to route 7", None),          # a route is not a number of the product
    ("look at app.py and fix nothing", None),
])
def test_the_text_says_which_number_it_moves(text, expected):
    assert objective.extract(text) == expected


def test_the_number_of_a_task_is_read_from_the_task_itself():
    assert objective.from_task({"metric": "the evals score goes to 52/52",
                                 "title": "t", "prompt": "p"}) == "the evals score goes to 52/52"
    assert objective.from_task({"title": "Raise the evals score to 52/52",
                                 "prompt": "add the missing check"}) == "Raise the evals score to 52/52"
    assert objective.from_task({"title": "t", "prompt": "the evals score goes to 52/52"}) \
        == "the evals score goes to 52/52"
    assert objective.from_task({"title": "t", "prompt": "add a test"}) is None


def test_an_answer_may_be_the_number_itself():
    assert objective.answer_metric("the evals score from 48/48 to 52/52") \
        == "the evals score from 48/48 to 52/52"
    assert objective.answer_metric("52/52") == "52/52"
    assert objective.answer_metric("0%") == "0%"
    assert objective.answer_metric("route 7") is None
    assert objective.answer_metric("make it better") is None


# ── the task of the chat carries the number ────────────────────────────────

def test_a_coding_task_in_the_chat_carries_the_number(api, tmp_path, monkeypatch):  # noqa: F811
    _minimax(monkeypatch)
    call = api["call"]
    call("POST", "/api/sessions/repos", {"path": str(api["repo"])})
    api["default"]["p"] = Mock([J(final="done")])

    started = code_delegate.start(WITH_NUMBER)
    assert started["ok"], started
    # The card of the chat shows the number…
    assert started["metric"] == "the evals score goes from 48/48 to 49/49"
    # …and the task itself carries it.
    task = _task(api, started["task_id"])
    assert task["metric"] == "the evals score goes from 48/48 to 49/49"
    assert task["needs_metric"] is False


def test_the_session_reads_the_number(api, tmp_path, monkeypatch):  # noqa: F811
    _minimax(monkeypatch)
    call = api["call"]
    call("POST", "/api/sessions/repos", {"path": str(api["repo"])})
    api["default"]["p"] = Mock([
        J("claim", patterns=["notes.txt"]),
        J("write_file", path="notes.txt", content="from the chat\n"),
        J(final="wrote notes.txt"),
    ])

    started = code_delegate.start(WITH_NUMBER)
    tid = started["task_id"]
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    first = api["default"]["p"].calls[0][0]["content"]
    assert "The number this task moves: the evals score goes from 48/48 to 49/49" in first


# ── a task without a number is not started ─────────────────────────────────

def test_a_task_without_a_number_is_not_started(api, tmp_path, monkeypatch):  # noqa: F811
    _minimax(monkeypatch)
    call = api["call"]
    call("POST", "/api/sessions/repos", {"path": str(api["repo"])})
    api["default"]["p"] = Mock([J(final="this must never run")])

    started = code_delegate.start(WITHOUT_NUMBER)
    tid = started["task_id"]

    def _asked() -> bool:
        return "no number" in str(_task(api, tid).get("result_summary") or "")

    _until(_asked)
    task = _task(api, tid)
    # The task goes back to the queue…
    assert task["status"] == "queued"
    assert task["needs_metric"] is True
    # …the session asked for it…
    inbox = call("GET", "/api/sessions/inbox")[1]["items"]
    assert any("number" in str(m.get("body") or "") for m in inbox)
    # …and it did not start to work.
    assert api["default"]["p"].calls == []
    st, r = call("GET", f"/api/sessions/{started['session_id']}")
    assert r["session"]["status"] == "waiting_human"


def test_the_session_asks_in_its_first_turn(api, tmp_path, monkeypatch):  # noqa: F811
    _minimax(monkeypatch)
    call = api["call"]
    call("POST", "/api/sessions/repos", {"path": str(api["repo"])})
    api["default"]["p"] = Mock([J(final="this must never run")])

    started = code_delegate.start(WITHOUT_NUMBER)
    sid, tid = started["session_id"], started["task_id"]
    _until(lambda: "no number" in str(_task(api, tid).get("result_summary") or ""))
    events = call("GET", f"/api/sessions/{sid}/events?limit=200")[1]["items"]
    kinds = [e["kind"] for e in events]
    assert "task.metric_missing" in kinds
    assert "task.started" not in kinds          # the work never began
    ask = [e for e in events if e["kind"] == "task.metric_missing"][0]
    assert "number" in str(ask["payload"])


# ── the objective can be written in the task itself ────────────────────────

def test_the_objective_can_be_written_in_the_title(api):  # noqa: F811
    call = api["call"]
    sid = _setup(api)
    api["provs"][sid] = Mock([
        J("claim", patterns=["feature.py"]),
        J("write_file", path="feature.py", content="x = 1\n"),
        J(final="done"),
    ])
    st, r = call("POST", "/api/sessions/tasks", {"session_id": sid,
                                                 "title": "Raise the evals score to 52/52",
                                                 "prompt": "add the missing check"})
    assert st == 201
    tid = r["task"]["id"]
    call("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    # The session reads the number from the title…
    first = api["provs"][sid].calls[0][0]["content"]
    assert "The number this task moves: Raise the evals score to 52/52" in first
    # …and it is written in the task, so the card of the chat shows it.
    assert _task(api, tid)["metric"] == "Raise the evals score to 52/52"


def test_the_objective_can_be_written_in_the_field(api):  # noqa: F811
    call = api["call"]
    sid = _setup(api)
    st, r = call("POST", "/api/sessions/tasks", {"session_id": sid, "title": "t",
                                                 "prompt": "add the missing check",
                                                 "metric": "the evals score goes to 52/52"})
    assert st == 201
    assert r["task"]["metric"] == "the evals score goes to 52/52"


# ── the answer of the person ───────────────────────────────────────────────

def test_the_answer_starts_the_session_again(api, tmp_path, monkeypatch):  # noqa: F811
    _minimax(monkeypatch)
    call = api["call"]
    call("POST", "/api/sessions/repos", {"path": str(api["repo"])})
    api["default"]["p"] = Mock([
        J("claim", patterns=["notes.txt"]),
        J("write_file", path="notes.txt", content="from the chat\n"),
        J(final="wrote notes.txt"),
    ])

    started = code_delegate.start(WITHOUT_NUMBER)
    tid = started["task_id"]
    _until(lambda: "no number" in str(_task(api, tid).get("result_summary") or ""))

    st, r = call("POST", f"/api/sessions/tasks/{tid}/metric",
                 {"metric": "the evals score goes from 48/48 to 52/52"})
    assert st == 200, r
    assert r["metric"] == "the evals score goes from 48/48 to 52/52"
    # The session that asked starts again with that very task.
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    assert _task(api, tid)["metric"] == "the evals score goes from 48/48 to 52/52"
    # The task is not waiting for a number any more.
    assert _task(api, tid)["needs_metric"] is False
    first = api["default"]["p"].calls[0][0]["content"]
    assert "The number this task moves: the evals score goes from 48/48 to 52/52" in first


def test_an_answer_that_names_no_number_is_refused(api, tmp_path, monkeypatch):  # noqa: F811
    _minimax(monkeypatch)
    call = api["call"]
    call("POST", "/api/sessions/repos", {"path": str(api["repo"])})
    api["default"]["p"] = Mock([J(final="this must never run")])

    started = code_delegate.start(WITHOUT_NUMBER)
    tid = started["task_id"]
    _until(lambda: "no number" in str(_task(api, tid).get("result_summary") or ""))
    st, r = call("POST", f"/api/sessions/tasks/{tid}/metric", {"metric": "make it better"})
    assert st == 400
    assert _task(api, tid)["status"] == "queued"


# ── the chat: the card shows the number, the answer is a message ──────────

class _Answers(brain.Provider):
    """A model that only answers the classifier."""

    name = "fake"

    def __init__(self, answer: str = "CODE"):
        self.answer, self.asked = answer, 0

    def ask(self, system, messages, **kw):
        self.asked += 1
        return self.answer


def test_the_card_of_the_task_shows_the_number(api, tmp_path, monkeypatch):  # noqa: F811
    _minimax(monkeypatch)
    monkeypatch.setattr(team_chat.brain, "resolve_provider", lambda *a, **k: _Answers("CODE"))
    monkeypatch.setattr(team_chat.brain, "_retrieve", lambda *a, **k: [])
    call = api["call"]
    call("POST", "/api/sessions/repos", {"path": str(api["repo"])})
    api["default"]["p"] = Mock([J(final="done")])

    events = list(team_chat.ChatTurn("brain", CHAT_WITH_NUMBER).events())
    card = [e for e in events if e["type"] == "code_session"][0]
    assert card["metric"] == "the evals score goes from 48/48 to 49/49"
    text = "".join(e.get("content") or "" for e in events if e["type"] == "delta")
    assert "48/48" in text


def test_the_next_message_of_the_chat_is_the_answer(api, tmp_path, monkeypatch):  # noqa: F811
    _minimax(monkeypatch)
    monkeypatch.setattr(team_chat.brain, "resolve_provider", lambda *a, **k: _Answers("CODE"))
    monkeypatch.setattr(team_chat.brain, "_retrieve", lambda *a, **k: [])
    call = api["call"]
    call("POST", "/api/sessions/repos", {"path": str(api["repo"])})
    api["default"]["p"] = Mock([
        J("claim", patterns=["notes.txt"]),
        J("write_file", path="notes.txt", content="from the chat\n"),
        J(final="wrote notes.txt"),
    ])

    events = list(team_chat.ChatTurn("brain", CHAT_WITHOUT_NUMBER).events())
    card = [e for e in events if e["type"] == "code_session"][0]
    thread_id = events[0]["thread_id"]
    tid = card["task_id"]
    _until(lambda: "no number" in str(_task(api, tid).get("result_summary") or ""))

    answer = list(team_chat.ChatTurn("brain", "the evals score goes from 48/48 to 52/52",
                                     thread_id=thread_id).events())
    assert "code_session" not in [e["type"] for e in answer]     # it is not a new task
    text = "".join(e.get("content") or "" for e in answer if e["type"] == "delta")
    assert "52/52" in text
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    assert _task(api, tid)["metric"] == "the evals score goes from 48/48 to 52/52"

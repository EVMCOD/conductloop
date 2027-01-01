"""The trace of a session: what it did, how long it took, what it cost.

The timeline of a session is already written down (every turn of the model
and every tool is an event with its second). Nothing read it: the page
showed the raw list of events, and the product knew what a session cost in
cents but not where its minutes went. A session of the night of 30 December
2026 had 207 turns and 118 tools, and there was no way to say which of them
took the time.

What is checked here:

* a span is a turn or a tool, with the time until the next thing happened;
* the totals add up (the turns, the tools, the time, the tokens, the cost);
* the slowest spans come first, with the share of the longest one;
* a label never carries a path of the machine or a credential;
* the route answers with the trace of a session.
"""
from __future__ import annotations

import pytest
from test_sessions_api import api  # noqa: F401  (the fixture of the real HTTP server)

from ops_dashboard.sessions import SessionStore, limits, spans
from ops_dashboard.sessions import worktrees as W


@pytest.fixture()
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "s.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    from ops_dashboard import db

    monkeypatch.setattr(db, "DB_PATH", dbp)
    db.init_db()
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setenv(W.WORKTREES_ENV, str(tmp_path / "wt-root"))
    store = SessionStore()
    store.mark_repo(str(repo))
    sid = store.create_session(name="s", role="s", provider="openai", model="m",
                               repo_path=str(repo), base_ref="main", budget_cost_cents=100,
                               max_iterations=limits.DEFAULT_MAX_ITERATIONS)
    yield {"store": store, "session": sid}


def _event(store, sid, kind, payload=None, *, at=None, tokens_in=0, tokens_out=0, cost=0.0):
    """One event of a session, with the second it happened at and its cost.

    The store writes the cost of an event out of the usage of the model; the
    test writes it down itself, because what it measures is the reading of
    the timeline and not the price of a turn.
    """
    store.record_event(sid, kind, payload or {}, tokens_in=tokens_in, tokens_out=tokens_out)
    if at is not None or cost:
        with store._tx() as c:                    # noqa: SLF001 — the test pins the second
            c.execute("UPDATE session_events SET created_at = ?, cost_cents_est = ? "
                      "WHERE session_id = ? AND id = "
                      "(SELECT MAX(id) FROM session_events WHERE session_id = ?)",
                      (int(at or 0), float(cost), int(sid), int(sid)))


# ── the spans ──────────────────────────────────────────────────────────────

def test_a_turn_and_a_tool_are_spans(env):
    store, sid = env["store"], env["session"]
    _event(store, sid, "llm.turn", {"agent": "claude-code"}, at=100)
    _event(store, sid, "tool.run", {"argv": ["ls", "-la"]}, at=110)
    _event(store, sid, "llm.turn", {"agent": "claude-code"}, at=115)

    trace = spans.of_session(store, sid)

    kinds = [s["kind"] for s in trace["spans"]]
    assert kinds == ["turn", "tool", "turn"], trace["spans"]
    assert trace["totals"]["turns"] == 2
    assert trace["totals"]["tools"] == 1


def test_the_time_of_a_span_is_the_time_until_the_next_thing(env):
    store, sid = env["store"], env["session"]
    _event(store, sid, "llm.turn", {}, at=100)
    _event(store, sid, "tool.run", {"argv": ["pytest"]}, at=130)
    _event(store, sid, "llm.turn", {}, at=140)

    trace = spans.of_session(store, sid)

    seconds = [s["seconds"] for s in trace["spans"]]
    assert seconds == [30, 10, 0], seconds
    assert trace["totals"]["seconds"] == 40


def test_the_totals_add_up(env):
    store, sid = env["store"], env["session"]
    _event(store, sid, "llm.turn", {}, at=100, tokens_in=120, tokens_out=40, cost=1.5)
    _event(store, sid, "tool.run", {"argv": ["ls"]}, at=110)

    totals = spans.of_session(store, sid)["totals"]

    assert totals["turns"] == 1 and totals["tools"] == 1
    assert totals["tokens_in"] == 120 and totals["tokens_out"] == 40
    assert totals["cost_cents"] == 1.5


def test_the_slowest_spans_come_first_with_their_share(env):
    store, sid = env["store"], env["session"]
    _event(store, sid, "tool.run", {"argv": ["fast"]}, at=100)
    _event(store, sid, "tool.run", {"argv": ["slow"]}, at=105)
    _event(store, sid, "tool.run", {"argv": ["middle"]}, at=125)

    slowest = spans.of_session(store, sid)["slowest"]

    # "fast" took 5 s (until "slow"), "slow" took 20 s (until "middle") and
    # "middle" took 0 (it is the last thing that happened).
    assert [s["label"] for s in slowest] == ["slow", "fast", "middle"], slowest
    assert slowest[0]["share"] == 100.0
    assert slowest[1]["share"] == 25.0


def test_a_label_never_carries_a_path_of_the_machine(env):
    store, sid = env["store"], env["session"]
    _event(store, sid, "tool.read", {"path": "/Users/enrique/secret-notes.md"})
    _event(store, sid, "tool.run", {"argv": ["curl", "https://x/?token=sk-secret-value"]})

    labels = [s["label"] for s in spans.of_session(store, sid)["spans"]]

    assert not any("enrique" in l for l in labels), labels
    assert not any("sk-secret-value" in l for l in labels), labels


def test_a_session_without_a_timeline_is_an_empty_trace(env):
    store, sid = env["store"], env["session"]

    trace = spans.of_session(store, sid)

    assert trace["spans"] == []
    assert trace["totals"]["spans"] == 0
    assert trace["note"] == ""


def test_the_trace_never_raises(env):
    sid = env["session"]

    class Broken:
        def list_events(self, *a, **k):
            raise RuntimeError("the disk is gone")

    trace = spans.of_session(Broken(), sid)

    assert trace["spans"] == []
    assert "could not be read" in trace["note"]


# ── the route ───────────────────────────────────────────────────────────────

def test_the_route_answers_with_the_trace(api):  # noqa: F811
    from test_sessions_api import _setup

    call = api["call"]
    sid = _setup(api)

    st, r = call("GET", f"/api/sessions/{sid}/spans")

    assert st == 200, r
    assert r["ok"] is True
    assert "trace" in r
    assert "totals" in r["trace"]
    assert isinstance(r["trace"]["spans"], list)

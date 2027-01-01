"""The price of a task: what it cost in cents and in minutes (task #309).

The product knows what a session cost and (since task #306) how long each of
its turns took. It does not know what a **task** cost — and the task is the
unit of work of the loop: the queue, the cards and the reports talk about
tasks, and the money and the minutes were written on the session.

What is checked here:

* the price of a task is the cost of its events plus the time between them
  (the same rule as the trace: the time until the next thing happened);
* the cents per minute make two tasks that cost the same money readable;
* a task with no events has no price (and not a price of zero);
* the price never raises: a timeline that cannot be read is a task with no
  price, not a failure of the page.
"""
from __future__ import annotations

import pytest
from test_sessions_api import api  # noqa: F401  (the fixture of the real HTTP server)

from ops_dashboard.sessions import SessionStore, limits, price


@pytest.fixture()
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "p.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    from ops_dashboard import db

    monkeypatch.setattr(db, "DB_PATH", dbp)
    db.init_db()
    repo = tmp_path / "repo"
    repo.mkdir()
    store = SessionStore()
    store.mark_repo(str(repo))
    sid = store.create_session(name="s", role="s", provider="openai", model="m",
                               repo_path=str(repo), base_ref="main", budget_cost_cents=500,
                               max_iterations=limits.DEFAULT_MAX_ITERATIONS)
    first = store.enqueue_task(title="the first", prompt="do it", assigned_session_id=sid)
    second = store.enqueue_task(title="the second", prompt="do it too", assigned_session_id=sid)
    yield {"store": store, "session": sid, "first": first, "second": second}


def _event(store, sid, task_id, kind, *, at, cost=0.0):
    store.record_event(sid, kind, {}, task_id=task_id)
    with store._tx() as c:                    # noqa: SLF001 — the test pins the second
        c.execute("UPDATE session_events SET created_at = ?, cost_cents_est = ? "
                  "WHERE session_id = ? AND id = (SELECT MAX(id) FROM session_events "
                  "WHERE session_id = ?)", (int(at), float(cost), int(sid), int(sid)))


# ── the price of a task ────────────────────────────────────────────────────

def test_the_price_of_a_task_is_its_money_and_its_minutes(env):
    store, sid = env["store"], env["session"]
    task = env["first"]
    _event(store, sid, task, "llm.turn", at=100, cost=1.5)
    _event(store, sid, task, "tool.run", at=160, cost=0.5)
    _event(store, sid, task, "llm.turn", at=200, cost=1.0)

    answer = price.prices_of_session(store, sid)[task]

    assert answer["cents"] == 3.0
    assert answer["seconds"] == 100          # 60 s + 40 s
    assert answer["turns"] == 2
    assert answer["tools"] == 1
    assert answer["events"] == 3
    assert answer["per_minute_cents"] == pytest.approx(1.8)


def test_two_tasks_of_the_same_session_have_their_own_price(env):
    store, sid = env["store"], env["session"]
    first, second = env["first"], env["second"]
    _event(store, sid, first, "llm.turn", at=100, cost=1.0)
    _event(store, sid, second, "llm.turn", at=200, cost=2.0)
    _event(store, sid, second, "llm.turn", at=300, cost=2.0)

    prices = price.prices_of_session(store, sid)

    assert prices[first]["cents"] == 1.0
    assert prices[second]["cents"] == 4.0
    assert prices[first]["seconds"] == 0         # it is the last thing of its own


def test_a_task_with_nothing_has_no_price(env):
    store, sid = env["store"], env["session"]
    _event(store, sid, env["first"], "llm.turn", at=100)

    prices = price.prices_of_session(store, sid)

    assert env["second"] not in prices
    assert price.price_of_task(store, env["second"], session_id=sid)["events"] == 0


def test_the_price_of_one_task_is_the_price_of_its_session(env):
    store, sid = env["store"], env["session"]
    _event(store, sid, env["first"], "llm.turn", at=100, cost=1.0)

    answer = price.price_of_task(store, env["first"], session_id=sid)

    assert answer["cents"] == 1.0
    assert answer["currency"] == limits.BUDGET_CURRENCY


def test_the_price_never_raises(env):
    class Broken:
        def list_events(self, *a, **k):
            raise RuntimeError("the disk is gone")

    assert price.prices_of_session(Broken(), 1) == {}
    assert price.price_of_task(Broken(), 1, session_id=1)["events"] == 0


# ── the routes ─────────────────────────────────────────────────────────────

def test_the_list_of_the_tasks_carries_the_price(api):  # noqa: F811
    """The card of a task says its price: the list has to carry it."""
    from test_sessions_api import _setup

    call = api["call"]
    sid = _setup(api)

    st, r = call("GET", f"/api/sessions/tasks?session_id={sid}&limit=5")

    assert st == 200, r
    for item in r["items"]:
        assert "price" in item, item
        assert item["price"]["currency"] == limits.BUDGET_CURRENCY


def test_the_route_answers_with_the_price_of_a_task(api):  # noqa: F811
    from test_sessions_api import _setup

    call = api["call"]
    sid = _setup(api)
    st, r = call("POST", "/api/sessions/tasks",
                 {"session_id": sid, "title": "a task", "prompt": "do it"})
    assert st == 201, r
    tid = r["task"]["id"]

    st, r = call("GET", f"/api/sessions/tasks/{tid}/price")

    assert st == 200, r
    assert r["task_id"] == tid
    assert r["price"]["events"] == 0
    assert r["price"]["cents"] == 0.0

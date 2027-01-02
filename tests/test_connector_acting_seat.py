"""A write of a connector says which agent asked for it (plan step 6, 11.3).

The trust of the owner is counted per agent (``action_trust``): three
confirmations of the writer's offer email make that email eligible, not any
email of any agent. But the agents asked for their writes through the
connector tools without saying who they were, so every write was counted for
seat 0 and the trust "per agent" never saw an agent.

Now the turn that offers the tools says whose turn it is
(``connector_tools.acting_as``) and every write it asks for carries that seat:
a task of the orchestrator runs as its ``agent_member_id``, an agent woken by a
trigger as itself, a CEO answering the chairman as the CEO. A turn of nobody
in particular asks as the owner. The pending list and the trust card say the
name and the role of the seat.

The connector is a fake one that never leaves the machine.
"""
from __future__ import annotations

import pytest

from ops_dashboard import action_trust, connector_tools
from ops_dashboard import connector_actions as actions
from ops_dashboard import connector_registry as registry
from ops_dashboard import connector_store as store
from ops_dashboard import db as dbmod

TOOL = "connector_mail_send_offer"


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A database with a team of two agents and a CEO, and a mail connector with write."""
    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "seat.db")
    dbmod.init_db()
    saved = dict(registry._REGISTRY)
    for cid in list(registry._REGISTRY):
        registry.unregister(cid)
    with dbmod.db() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO teams (key, name, type, created_at, updated_at) "
            "VALUES ('acme', 'Acme', 'mixed', 0, 0)")
        for name, role, level, is_ceo in (("Atlas", "ceo", "ceo", 1), ("Ana", "writer", "agent", 0),
                                          ("Bea", "researcher", "agent", 0)):
            conn.execute(
                "INSERT INTO team_members (team_id, name, type, role, status, capabilities, notes, "
                "level, is_ceo, project_slug, created_at, updated_at) "
                "VALUES (1, ?, 'ai_agent', ?, 'active', '{}', '', ?, ?, 'acme', 0, 0)",
                (name, role, level, is_ceo))
    registry.register(registry.ConnectorSpec(
        id="mail", name="Mail", auth="token", allowed_hosts=("mail.test",),
        actions={"send_offer": registry.ActionSpec(
            "send_offer", "write", "Send an offer",
            handler=lambda c, p: {"sent": True, "to": p.get("to")},
            input_schema={"type": "object", "properties": {"to": {"type": "string"}}})}))
    store.upsert_account("mail", status="connected", permission="write", granted_scopes=[],
                         account_label="shop", client_id=None, last_error=None, connected_at=1)
    yield
    registry._REGISTRY.clear()
    registry._REGISTRY.update(saved)


def _seat(name: str) -> int:
    with dbmod.db() as conn:
        return int(conn.execute("SELECT id FROM team_members WHERE name = ?", (name,)).fetchone()[0])


def _ask(seat: int | None, to: str = "a@example.com") -> dict:
    with connector_tools.acting_as(seat):
        return connector_tools.call(TOOL, {"to": to})


def _confirm(asked: dict) -> dict:
    row = next(a for a in actions.list_actions() if a["id"] == asked["action_id"])
    return actions.confirm(int(row["id"]), str(row["payload_hash"]))


class _WriterProvider:
    """A provider that supports tools and asks for the mail write once."""

    name = "openai"

    def __init__(self) -> None:
        self.results: list[dict] = []

    def supports_tools(self) -> bool:
        return True

    def available(self) -> bool:
        return True

    def ask(self, system, messages, **kwargs):
        return "plain answer"

    def ask_with_tools(self, system, messages, tools, on_tool_call=None, **kwargs):
        from ops_dashboard import tools as brain_tools
        names = [t["function"]["name"] for t in tools if t.get("type") == "function"]
        assert TOOL in names, names
        result = brain_tools.call(TOOL, {"to": "lead@example.com"})
        self.results.append(result)
        if on_tool_call:
            on_tool_call(TOOL, {"to": "lead@example.com"}, result)
        return "asked for the email"


def _pending_seats() -> list[int | None]:
    return [a["requested_by"] for a in actions.list_actions()]


def test_a_write_asked_in_the_turn_of_a_seat_is_counted_for_it(env):
    ana = _seat("Ana")
    asked = _ask(ana)
    assert asked["status"] == "confirmation_required"
    assert _pending_seats() == [ana]
    _confirm(asked)
    assert action_trust.get(ana, "mail", "send_offer")["streak"] == 1
    assert action_trust.get(None, "mail", "send_offer") is None


def test_a_turn_of_nobody_asks_as_the_owner(env):
    assert connector_tools.acting_seat() is None
    _confirm(connector_tools.call(TOOL, {"to": "a@example.com"}))
    assert action_trust.get(None, "mail", "send_offer")["streak"] == 1


def test_the_seat_is_put_back_after_the_turn(env):
    with connector_tools.acting_as(5):
        with connector_tools.acting_as(6):
            assert connector_tools.acting_seat() == 6
        assert connector_tools.acting_seat() == 5
    assert connector_tools.acting_seat() is None
    with pytest.raises(RuntimeError), connector_tools.acting_as(5):
        raise RuntimeError("the turn failed")
    assert connector_tools.acting_seat() is None


def test_a_write_that_goes_alone_tells_the_agent_it_ran(env):
    ana = _seat("Ana")
    for i in range(action_trust.TRUST_AFTER):
        _confirm(_ask(ana, f"c{i}@example.com"))
    action_trust.set_auto(ana, "mail", "send_offer", True)
    out = _ask(ana)
    assert (out["status"], out["auto"]) == ("done", True)
    assert "without waiting" in out["message"]
    assert "untrusted_connector_output" in out["result"]
    # Another agent asking the same write still waits for the owner.
    assert _ask(_seat("Bea"))["status"] == "confirmation_required"


def test_the_pending_list_and_the_trust_say_who_asked(env):
    ana = _seat("Ana")
    asked = _ask(ana)
    pending = actions.list_actions()[0]
    assert (pending["seat_name"], pending["seat_role"]) == ("Ana", "writer")
    _confirm(asked)
    item = action_trust.standing()[0]
    assert (item["requested_by"], item["seat_name"], item["seat_role"]) == (ana, "Ana", "writer")
    # The owner is not a seat, and a seat that was deleted shows its number.
    _ask(None)
    _ask(999)
    rows = {a["requested_by"]: a for a in actions.list_actions()}
    assert rows[None]["seat_name"] is None and rows[999]["seat_name"] is None


def test_the_brain_asks_as_the_seat_it_is_given(env):
    from ops_dashboard import brain

    bea = _seat("Bea")
    provider = _WriterProvider()
    brain.ask_with_connector_tools(provider, "sys", [{"role": "user", "content": "go"}],
                                   requested_by=bea)
    assert _pending_seats() == [bea]
    assert connector_tools.acting_seat() is None


def test_the_ceo_answering_the_chairman_asks_as_the_ceo(env, monkeypatch):
    from ops_dashboard import boardroom, brain

    atlas = _seat("Atlas")
    provider = _WriterProvider()
    monkeypatch.setattr(brain, "resolve_provider", lambda *a, **kw: provider)
    boardroom.generate_ceo_reply(atlas, None)
    assert provider.results and provider.results[0]["status"] == "confirmation_required"
    assert _pending_seats() == [atlas]


def test_an_agent_woken_by_a_trigger_asks_as_itself(env, monkeypatch):
    from ops_dashboard import brain, scheduler

    bea = _seat("Bea")
    provider = _WriterProvider()
    monkeypatch.setattr(brain, "resolve_provider", lambda *a, **kw: provider)
    scheduler._wake_agent(bea, "check the leads")
    assert provider.results, "the agent was not offered the write"
    assert _pending_seats() == [bea]


def test_a_task_of_the_orchestrator_asks_as_its_seat(env, monkeypatch):
    from ops_dashboard import brain, orchestrator

    ana = _seat("Ana")
    provider = _WriterProvider()
    monkeypatch.setattr(brain, "resolve_provider", lambda *a, **kw: provider)
    task_id = dbmod.create_task("acme", "Write the offer", "The number this task moves: revenue.",
                                agent_member_id=ana)
    orchestrator.run_task(task_id, sync=True)
    assert provider.results, "the task was not offered the write"
    assert _pending_seats() == [ana]

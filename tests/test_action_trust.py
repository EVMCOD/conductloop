"""How far the owner trusts a write of an agent (plan step 6, 11.1).

A write of a connector waits until the owner confirms it. Every decision of
the owner is now counted per seat that asked, connector and action: three
confirmations in a row make the write *eligible* (the app may offer to let it
go alone), a rejection puts the count back to zero. Counting never lets a write
go alone: it still waits for the owner.

The connector is the fake one of the framework tests (``fakechat``): nothing
here reaches the network.
"""
from __future__ import annotations

import socket
import sqlite3
import time

import pytest
from connectors_fake import FakeProvider, NetworkForbidden, fake_spec

from ops_dashboard import action_trust, migrations
from ops_dashboard import connector_actions as actions
from ops_dashboard import connector_oauth as oauth
from ops_dashboard import connector_registry as registry
from ops_dashboard import connector_store as store
from ops_dashboard import connector_tokens as tokens


@pytest.fixture(autouse=True)
def _no_external_network():
    real = socket.socket.connect

    def guarded(self, address):
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise NetworkForbidden(f"network access in tests: {address!r}")
        return real(self, address)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(socket.socket, "connect", guarded)
        yield


@pytest.fixture
def provider(tmp_path, monkeypatch):
    """A throwaway database and the fake chat connector, connected with write."""
    from ops_dashboard import db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "trust.db")
    db.init_db()
    prev_b = tokens.use_backend(tokens.MemoryBackend())
    p = FakeProvider()
    prev_t = oauth.set_transport(p.transport())
    spec = registry.register(fake_spec())
    store.upsert_account(spec.id, client_id="my-client-id")
    flow = oauth.start(spec.id, "write", listen=False)
    cb = p.authorize(flow["authorize_url"])
    oauth.complete(cb["state"], cb.get("code"), cb.get("error"))
    try:
        yield p
    finally:
        registry.unregister(spec.id)
        oauth.set_transport(prev_t)
        tokens.use_backend(prev_b)


def _post(text: str, *, seat: int | None = 7, now: float | None = None) -> dict:
    return actions.invoke("fakechat", "post_message", {"channel": "ops", "text": text},
                          requested_by=seat, now=now)


def _confirm(q: dict) -> dict:
    return actions.confirm(q["action_id"], q["payload_hash"])


def test_three_confirmations_in_a_row_make_a_write_eligible(provider):
    for i in range(2):
        _confirm(_post(f"report {i}"))
    two = action_trust.get(7, "fakechat", "post_message")
    assert (two["streak"], two["eligible"]) == (2, False)
    _confirm(_post("report 2"))
    three = action_trust.get(7, "fakechat", "post_message")
    assert (three["streak"], three["eligible"], three["auto"]) == (3, True, False)
    assert three["last_decision"] == "confirmed"


def test_a_rejection_puts_the_streak_back_to_zero(provider):
    _confirm(_post("a"))
    _confirm(_post("b"))
    actions.reject(_post("c")["action_id"])
    after = action_trust.get(7, "fakechat", "post_message")
    assert (after["streak"], after["last_decision"], after["eligible"]) == (0, "rejected", False)
    _confirm(_post("d"))
    assert action_trust.get(7, "fakechat", "post_message")["streak"] == 1


def test_each_seat_has_its_own_trust(provider):
    for i in range(3):
        _confirm(_post(f"seven {i}", seat=7))
    _confirm(_post("eight", seat=8))
    _confirm(_post("owner", seat=None))
    rows = [(r["requested_by"], r["streak"], r["eligible"]) for r in action_trust.standing()]
    assert rows[0] == (7, 3, True)
    assert sorted(rows[1:]) == [(0, 1, False), (8, 1, False)]


def test_a_write_that_expired_is_not_a_decision(provider):
    _post("late", now=time.time() - actions.CONFIRM_TTL - 1)
    actions.list_actions("pending")
    assert action_trust.get(7, "fakechat", "post_message") is None


def test_counting_never_lets_a_write_go_alone(provider):
    for i in range(3):
        _confirm(_post(f"report {i}"))
    fourth = _post("report 3")
    assert fourth["status"] == "confirmation_required"
    assert len(provider.messages) == 3


def test_a_rejection_turns_the_switch_of_the_owner_off(provider):
    _confirm(_post("a"))
    from ops_dashboard import db
    with db.get_connection() as conn:
        conn.execute("UPDATE action_trust SET auto = 1")
        conn.commit()
    assert action_trust.get(7, "fakechat", "post_message")["auto"] is True
    actions.reject(_post("b")["action_id"])
    after = action_trust.get(7, "fakechat", "post_message")
    assert (after["auto"], after["streak"]) == (False, 0)


def test_an_unknown_decision_is_refused(provider):
    with pytest.raises(ValueError):
        action_trust.record(7, "fakechat", "post_message", "maybe")


def test_the_write_keeps_the_seat_that_asked(provider):
    q = _post("who", seat=42)
    assert actions._row(q["action_id"])["requested_by"] == 42


def test_migration_77_adds_the_seat_and_the_trust_and_is_idempotent():
    conn = sqlite3.connect(":memory:")
    migrations.run_migrations(conn)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(connector_actions)")}
    assert "requested_by" in cols
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "action_trust" in names
    migrations._mig_77_action_trust(conn)

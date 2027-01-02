"""The morning briefing says which mail waits for the owner.

The mailbox is read with ``email_inbox.fetch_inbox`` (read only); here the
server is replaced by a fake answer and the briefing is read as text.
"""
from __future__ import annotations

from datetime import date

import pytest

from ops_dashboard import briefing, email_inbox


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(tmp_path / "b.db"))
    monkeypatch.setenv("OPS_VAULT_ROOT", str(tmp_path / "vault"))
    (tmp_path / "vault").mkdir()
    import ops_dashboard.db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "b.db")
    _db.init_db()
    monkeypatch.setattr("ops_dashboard.i18n.current_locale", lambda: "en")
    return monkeypatch


def _message(subject: str, sender: str, snippet: str = "") -> dict:
    return {"subject": subject, "from": sender, "snippet": snippet,
            "category": email_inbox.classify_email(subject, sender, snippet)}


def _inbox(monkeypatch, messages: list[dict]) -> list[int]:
    calls: list[int] = []

    def fake(limit: object = email_inbox.DEFAULT_LIMIT) -> dict:
        calls.append(1)
        return {"ok": True, "messages": messages, "counts": email_inbox.count_by_category(messages)}

    monkeypatch.setattr(email_inbox, "is_configured", lambda: True)
    monkeypatch.setattr(email_inbox, "fetch_inbox", fake)
    return calls


def test_a_mailbox_that_is_not_set_up_is_not_read(env):
    calls: list[int] = []
    env.setattr(email_inbox, "is_configured", lambda: False)
    env.setattr(email_inbox, "fetch_inbox", lambda limit=10: calls.append(1) or {"ok": True, "messages": []})
    text = briefing.compose(date(2027, 1, 4))
    assert calls == []
    assert "Mail" not in text


def test_the_urgent_mail_comes_first_and_the_newsletter_is_left_out(env):
    _inbox(env, [
        _message("Invoice 2027-001 from Acme Hosting", "billing@acme-hosting.example", "Attached."),
        _message("Acme Weekly digest", "Acme News <news@acme-news.example>", "Unsubscribe here."),
        _message("URGENT: Acme order 1042 is stuck", "Ana Ruiz <ana@acme-logistics.example>", "Today."),
    ])
    text = briefing.compose(date(2027, 1, 4))
    assert "Mail waiting for you (2)" in text
    urgent = text.index("[urgent] URGENT: Acme order 1042 is stuck — Ana Ruiz")
    invoice = text.index("[invoice] Invoice 2027-001 from Acme Hosting — billing@acme-hosting.example")
    assert urgent < invoice
    assert "Acme Weekly digest" not in text
    assert "+1 newsletters and notifications left out" in text


def test_only_newsletters_say_nothing(env):
    _inbox(env, [_message("Acme Weekly digest", "news@acme-news.example", "Unsubscribe here.")])
    assert "Mail" not in briefing.compose(date(2027, 1, 4))


def test_at_most_five_mails_are_listed(env):
    _inbox(env, [_message(f"Proposal {i} for Acme", "ana@acme-wholesale.example") for i in range(7)])
    text = briefing.compose(date(2027, 1, 4))
    assert "Mail waiting for you (7)" in text
    assert "Proposal 4 for Acme" in text
    assert "Proposal 5 for Acme" not in text


def test_a_mailbox_that_cannot_be_read_says_why(env):
    env.setattr(email_inbox, "is_configured", lambda: True)
    env.setattr(email_inbox, "fetch_inbox", lambda limit=10: {
        "ok": False, "error": "auth_failed", "message": "the server refused the user name or the password"})
    text = briefing.compose(date(2027, 1, 4))
    assert "Mail could not be read: the server refused the user name or the password" in text


def test_the_mail_is_said_in_spanish(env):
    env.setattr("ops_dashboard.i18n.current_locale", lambda: "es")
    _inbox(env, [_message("URGENT: Acme order 1042 is stuck", "Ana Ruiz <ana@acme-logistics.example>")])
    text = briefing.compose(date(2027, 1, 4))
    assert "Correo que te espera (1)" in text
    assert "[urgente] URGENT: Acme order 1042 is stuck — Ana Ruiz" in text

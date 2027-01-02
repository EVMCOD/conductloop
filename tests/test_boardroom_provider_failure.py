"""A failure of the provider is a state of the CEO, never words of the CEO.

The design critique of the Boardroom (2-jan) found a CEO card whose last
message was "(configured provider minimax raised APIStatusError: Error code:
402 - {'type': 'error', ...", cut at 140 characters: it read as if the CEO
had said it, and it gave no way out. The inbox now sends no text for such a
message and says which provider failed and why, so the card can show one
line of state. Names are invented (Acme, Northwind).
"""
from __future__ import annotations

import time

import pytest

from ops_dashboard import boardroom
from ops_dashboard import db as dbmod

OLD_FALLBACK = (
    "(configured provider minimax raised APIStatusError: Error code: 402 - "
    "{'type': 'error', 'error': {'type': 'insufficient_balance_erro; falling back)"
    "\n\nLive URLs have been checked."
)
NO_FALLBACK = (
    "My primary LLM (openai) raised AuthenticationError: Error code: 401 - invalid api key; "
    "the local fallback also failed (ConnectError). Set BRAIN_PROVIDER=ollama or restore the openai key."
)


@pytest.mark.parametrize(("content", "expected"), [
    (OLD_FALLBACK, {"provider": "MiniMax", "cause": "no_credit"}),
    (NO_FALLBACK, {"provider": "OpenAI", "cause": "bad_key"}),
    ("My primary LLM (acme-llm) raised TimeoutError: read timed out; the local fallback also failed",
     {"provider": "acme-llm", "cause": "error"}),
])
def test_a_provider_failure_says_which_provider_and_why(content, expected):
    assert boardroom.provider_failure(content) == expected


@pytest.mark.parametrize("content", [
    "Revenue is up 12% this week; the configured provider raised no question.",
    "",
    None,
])
def test_words_of_the_ceo_are_not_a_failure(content):
    assert boardroom.provider_failure(content) is None


@pytest.fixture()
def inbox_db(tmp_path, monkeypatch):
    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "inbox.db")
    dbmod.init_db()
    # A CEO is seated in the first team: the chairman's.
    dbmod.create_team("holding", "Holding")
    return None


def _say(ceo_id: int, content: str) -> None:
    with dbmod.get_connection() as conn:
        conn.execute(
            "INSERT INTO ceo_messages (member_id, user_id, role, content, created_at) VALUES (?, NULL, 'ceo', ?, ?)",
            (ceo_id, content, int(time.time())),
        )


def _card(name: str) -> dict:
    return next(item for item in boardroom.inbox()["items"] if item["name"] == name)


def test_the_inbox_sends_the_failure_and_no_raw_text(inbox_db):
    ceo = boardroom.create_ceo(name="Acme CEO", project_slug="acme", persona_summary="runs the shop")
    _say(ceo["id"], OLD_FALLBACK)

    last = _card("Acme CEO")["last_message"]

    assert last["failure"] == {"provider": "MiniMax", "cause": "no_credit"}
    assert last["content"] == ""


def test_the_inbox_keeps_the_words_of_the_ceo(inbox_db):
    ceo = boardroom.create_ceo(name="Northwind CEO", project_slug="northwind", persona_summary="runs the inn")
    _say(ceo["id"], "Bookings are up this week.")

    last = _card("Northwind CEO")["last_message"]

    assert last["failure"] is None
    assert last["content"] == "Bookings are up this week."


@pytest.mark.parametrize(("url", "expected"), [
    ("https://www.acme.test/tools", "acme.test"),
    ("https://northwind.test", "northwind.test"),
    ("", None),
    (None, None),
])
def test_the_site_of_a_business_is_its_host_without_www(url, expected):
    assert boardroom._site_name(url) == expected

"""The context the C-Suite answers with — and the prompts that carry it.

``ops_dashboard/boardroom_context.py`` was split out of ``ops_dashboard/boardroom.py``.
These tests pin what the move must not change:

* ``boardroom.py`` still re-exports the names, so every caller that reached
  for ``boardroom._peers_block`` (or for the rest of the context) keeps
  working -- and the implementation really lives in the new module now;
* the new module can be imported on its own (no circular import);
* the CEO's prompt says who it is, what it may not invent, and what the
  other CEOs already answered;
* the chairman's own words do not travel to the other CEOs;
* the daily brief cites the real numbers, and says so when there are none.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here, and no real path.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from ops_dashboard import boardroom, boardroom_context
from ops_dashboard import db as dbmod

# The names boardroom.py keeps, and the ones they point at now.
REEXPORTED = (
    ("_owner", "owner"),
    ("_skills_block", "skills_block"),
    ("_peer_answers", "peer_answers"),
    ("_latest_chairman_message", "latest_chairman_message"),
    ("_peers_block", "peers_block"),
    ("_static_synthesis", "static_synthesis"),
    ("_gather_real_analytics", "gather_real_analytics"),
)

# The constants that moved with them.
REEXPORTED_CONSTANTS = (
    ("_HOLDING_CEO_PROMPT", "HOLDING_CEO_PROMPT"),
    ("PEER_ANSWERS_LIMIT", "PEER_ANSWERS_LIMIT"),
    ("PEER_ANSWER_CHARS", "PEER_ANSWER_CHARS"),
)


@pytest.fixture()
def csuite(tmp_path, monkeypatch):
    """A database with two CEOs of the northwind project."""
    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "boardroom.db")
    dbmod.init_db()
    from ops_dashboard.indexers import live_urls
    live_urls.ensure_schema()
    team = dbmod.create_team("northwind", "Northwind")
    alex = dbmod.add_member(team, "Alex", type="ai_agent", role="ceo")
    riley = dbmod.add_member(team, "Riley", type="ai_agent", role="ceo")
    now = int(time.time())
    with dbmod.db() as conn:
        conn.execute(
            "UPDATE team_members SET is_ceo = 1, project_slug = 'northwind' WHERE id IN (?, ?)",
            (alex, riley),
        )
    return SimpleNamespace(team=team, alex=alex, riley=riley, now=now)


def _say(member_id: int, role: str, content: str, when: int) -> None:
    """Post a message in a CEO's thread."""
    with dbmod.db() as conn:
        conn.execute(
            "INSERT INTO ceo_messages (member_id, user_id, role, content, created_at) "
            "VALUES (?, NULL, ?, ?, ?)",
            (member_id, role, content, when),
        )


def _revenue(project: str, cents: int, when: int) -> None:
    with dbmod.db() as conn:
        conn.execute(
            "INSERT INTO revenue_events (source_type, project_key, external_id, event_type, "
            "amount_cents, currency, occurred_at, ingested_at) "
            "VALUES ('mock', ?, ?, 'payment_succeeded', ?, 'USD', ?, ?)",
            (project, "pay_" + project + "_" + str(when), cents, when, when),
        )


# ------------------------------------------------------------- the move ---

def test_boardroom_still_reexports_the_context_names():
    """Every caller that reached for boardroom.<name> keeps working."""
    for old_name, new_name in REEXPORTED:
        assert getattr(boardroom, old_name) is getattr(boardroom_context, new_name), (
            "boardroom." + old_name + " is not the boardroom_context one")
        assert getattr(boardroom_context, new_name).__module__ == "ops_dashboard.boardroom_context"


def test_boardroom_still_reexports_the_context_constants():
    for old_name, new_name in REEXPORTED_CONSTANTS:
        assert getattr(boardroom, old_name) == getattr(boardroom_context, new_name)


def test_the_implementation_lives_in_the_new_module():
    """The move is a move: boardroom.py points at the new module, it does
    not keep a second copy of the code."""
    source = Path(boardroom.__file__).read_text(encoding="utf-8")
    for moved in ("_peers_block", "_peer_answers", "_latest_chairman_message",
                  "_skills_block", "_static_synthesis", "_gather_real_analytics"):
        assert ("def " + moved + "(") not in source, "boardroom.py still defines " + moved
    assert "def _owner(" not in source, "boardroom.py still defines _owner"


def test_the_new_module_is_imported_on_its_own():
    """``import ops_dashboard.boardroom_context`` must not blow up.

    The module reads the database and the environment, and nothing else, so
    there is no circular import: importing it first cannot leave boardroom
    importing names that do not exist yet.
    """
    repo = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [sys.executable, "-c",
         "import ops_dashboard.boardroom_context as bc; "
         "import ops_dashboard.boardroom as b; "
         "print(b._peers_block is bc.peers_block)"],
        cwd=repo, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "True"


# ------------------------------------------------------------- the owner ---

def test_the_owner_is_the_one_from_the_environment(monkeypatch):
    monkeypatch.setenv("OPS_OWNER_NAME", "Alex")
    assert boardroom_context.owner() == "Alex"


def test_a_blank_owner_name_falls_back_to_the_operator(monkeypatch):
    monkeypatch.setenv("OPS_OWNER_NAME", "   ")
    assert boardroom_context.owner() == "the operator"


def test_without_the_variable_the_owner_is_the_operator(monkeypatch):
    monkeypatch.delenv("OPS_OWNER_NAME", raising=False)
    assert boardroom_context.owner() == "the operator"


# ------------------------------------------------------- the CEO's prompt ---

def test_the_chairmans_last_message_is_the_task():
    thread = [
        dict(role="ceo", content="the first answer"),
        dict(role="chairman", content="how are we doing?"),
        dict(role="ceo", content="fine"),
    ]
    assert boardroom_context.latest_chairman_message(thread) == "how are we doing?"


def test_without_a_chairman_message_there_is_no_task():
    assert boardroom_context.latest_chairman_message([]) == ""
    assert boardroom_context.latest_chairman_message([dict(role="ceo", content="hi")]) == ""


def test_the_ceo_prompt_says_who_it_is():
    prompt = boardroom_context.ceo_reply_prompt(
        ceo_name="Alex", project="northwind", persona="growth lead", tier=2)
    assert "You are Alex, a project CEO" in prompt
    assert "Project: northwind." in prompt
    assert "Persona: growth lead" in prompt
    assert "Default autonomy tier: 2." in prompt


def test_the_ceo_prompt_forbids_invented_figures():
    prompt = boardroom_context.ceo_reply_prompt(ceo_name="Alex")
    assert "NEVER invent percentage, count, or dollar figures" in prompt
    assert "NEVER invent URLs" in prompt
    assert "Max 3 sentences" in prompt


def test_the_skills_block_goes_into_the_prompt():
    prompt = boardroom_context.ceo_reply_prompt(
        ceo_name="Alex", skills="\n\nSKILLS:\n- northwind-pricing")
    assert "SKILLS:" in prompt
    assert "northwind-pricing" in prompt


def test_without_a_project_there_is_no_project_line():
    prompt = boardroom_context.ceo_reply_prompt(ceo_name="Alex", project="", persona="")
    assert "Project:" not in prompt
    assert "Persona:" not in prompt


def test_the_conversation_names_every_speaker():
    thread = [
        dict(role="chairman", content="how are we doing?"),
        dict(role="ceo", content="fine"),
        dict(role="system", content="a note"),
    ]
    prompt = boardroom_context.conversation_prompt("Alex", thread)
    assert "Chairman: how are we doing?" in prompt
    assert "Alex: fine" in prompt
    assert "System: a note" in prompt


def test_the_conversation_ends_with_the_instruction_to_answer():
    prompt = boardroom_context.conversation_prompt("Alex", [])
    assert prompt.rstrip().endswith("Write your reply now (max 3 sentences, no fabrication).")


def test_the_peers_and_the_numbers_are_carried():
    prompt = boardroom_context.conversation_prompt(
        "Alex", [], peers="OTHER CEOs: - Riley: ok", analytics="\nREAL ANALYTICS: 3 payment events")
    assert "OTHER CEOs" in prompt
    assert "3 payment events" in prompt


# ------------------------------------------------------------- the peers ---

def test_a_ceo_sees_what_the_other_ceos_answered(csuite):
    _say(csuite.riley, "ceo", "Riley shipped the pricing page.", csuite.now)
    assert boardroom_context.peer_answers(csuite.alex, "northwind") == [
        ("Riley", "Riley shipped the pricing page.")]
    block = boardroom_context.peers_block(csuite.alex, "northwind")
    assert "OTHER CEOs ON THIS PROJECT" in block
    assert "Riley shipped the pricing page." in block


def test_a_ceo_does_not_see_its_own_answers_nor_the_chairmans_words(csuite):
    _say(csuite.alex, "ceo", "Alex answered.", csuite.now)
    _say(csuite.alex, "chairman", "The chairman's own words.", csuite.now)
    assert boardroom_context.peer_answers(csuite.alex, "northwind") == []
    assert boardroom_context.peers_block(csuite.alex, "northwind") == ""


def test_the_peer_answers_are_capped(csuite):
    for i in range(6):
        _say(csuite.riley, "ceo", "answer " + str(i), csuite.now + i)
    peers = boardroom_context.peer_answers(csuite.alex, "northwind")
    assert len(peers) == boardroom_context.PEER_ANSWERS_LIMIT
    # The newest answers are the ones that count.
    assert peers[0][1] == "answer 5"


def test_a_peer_answer_is_truncated(csuite):
    _say(csuite.riley, "ceo", "x" * 500, csuite.now)
    (name, content), = boardroom_context.peer_answers(csuite.alex, "northwind")
    assert name == "Riley"
    assert len(content) == boardroom_context.PEER_ANSWER_CHARS


def test_another_projects_answers_do_not_travel(csuite):
    other = dbmod.add_member(csuite.team, "Sam", type="ai_agent", role="ceo")
    with dbmod.db() as conn:
        conn.execute(
            "UPDATE team_members SET is_ceo = 1, project_slug = 'southwind' WHERE id = ?",
            (other,),
        )
    _say(other, "ceo", "Sam answered on another project.", csuite.now)
    assert boardroom_context.peer_answers(csuite.alex, "northwind") == []
    # Without a project, every peer counts.
    assert len(boardroom_context.peer_answers(csuite.alex, None)) == 1


def test_a_ceo_without_skills_gets_no_block(csuite):
    assert boardroom_context.skills_block(csuite.alex) == ""


def test_a_broken_skill_does_not_break_the_reply(csuite, monkeypatch):
    from ops_dashboard.skills import packs

    def boom(*args, **kwargs):
        raise RuntimeError("the skill is broken")

    monkeypatch.setattr(packs, "agent_skills_block", boom)
    assert boardroom_context.skills_block(csuite.alex) == ""


def test_the_skills_of_the_ceo_are_carried(csuite, monkeypatch):
    from ops_dashboard.skills import packs

    monkeypatch.setattr(packs, "agent_skills_block",
                        lambda agent_id, task="": "\n\nSKILLS:\n- northwind-pricing")
    block = boardroom_context.skills_block(csuite.alex, task="price the plan")
    assert "northwind-pricing" in block


# ------------------------------------------------------------- the brief ---

def test_the_static_brief_leads_with_the_blocked_ceos():
    payload = dict(
        ceos=[dict(name="Alex", status="blocked"), dict(name="Riley", status="waiting")],
        recent_messages=[],
    )
    text = boardroom_context.static_synthesis(payload)
    assert text.startswith("🔴 1 CEO(s) blocked: Alex.")
    assert "🟡 1 CEO(s) waiting on a decision: Riley." in text


def test_a_quiet_boardroom_says_so():
    payload = dict(ceos=[dict(name="Alex", status="idle")], recent_messages=[])
    text = boardroom_context.static_synthesis(payload)
    assert "🟢 No CEO is currently blocked or waiting." in text
    assert "Active C-Suite: 1 CEO." in text


def test_the_brief_cites_the_real_revenue(csuite):
    _revenue("northwind", 4200, csuite.now)
    block = boardroom_context.gather_real_analytics()
    assert "Revenue last 7d:" in block
    assert "northwind: 1 events, 42.00 USD" in block


def test_without_revenue_the_brief_says_so_instead_of_guessing(csuite):
    block = boardroom_context.gather_real_analytics()
    assert "no successful payments recorded" in block
    assert "GA traffic last 14d: no data" in block


def test_the_holding_ceo_prompt_refuses_to_invent():
    prompt = boardroom_context.HOLDING_CEO_PROMPT
    assert "Do NOT invent CEOs, projects, decisions, or metrics." in prompt
    assert "Never fabricate a number." in prompt
    assert "{owner}" in prompt, "the prompt takes the name of the operator"


# --------------------------------------------------- the whole reply path ---

def test_the_ceo_reply_carries_what_the_other_ceos_answered(csuite, monkeypatch):
    """The peers block is not decoration: it has to reach the prompt."""
    from ops_dashboard import brain

    _say(csuite.riley, "ceo", "Riley shipped the pricing page.", csuite.now)
    captured = {}

    class _Provider:
        name = "test-provider"

        def ask(self, system, messages):
            return "Noted."

    def _ask(provider, system, messages, **kw):
        captured["system"] = system
        captured["messages"] = messages
        return "Noted.", []

    monkeypatch.setattr(brain, "resolve_provider", lambda **kw: _Provider())
    monkeypatch.setattr(brain, "ask_with_connector_tools", _ask)

    boardroom.generate_ceo_reply(csuite.alex, None)

    user_prompt = captured["messages"][0]["content"]
    assert "Riley shipped the pricing page." in user_prompt
    assert "OTHER CEOs ON THIS PROJECT" in user_prompt
    assert "NEVER invent" in captured["system"]

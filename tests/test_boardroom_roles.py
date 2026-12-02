"""The roles of the C-Suite — what a seat is, and what it is seen as.

``ops_dashboard/boardroom_roles.py`` was split out of ``ops_dashboard/boardroom.py``.
These tests pin what the move must not change:

* ``boardroom.py`` still re-exports the names, so every caller that reached
  for ``boardroom._badge_for`` (or for the rest of the roles) keeps working
  -- and the implementation really lives in the new module now;
* the new module can be imported on its own (no circular import);
* a seat is well-formed: the persona, the tier and the stage are normalized
  the same way everywhere, so the wizard and the endpoint cannot disagree;
* a seat only holds tools the catalog knows;
* the badge the chairman reads and the status the Boardroom stores agree.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here, and no real path.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from ops_dashboard import boardroom, boardroom_roles
from ops_dashboard import db as dbmod

# The names boardroom.py keeps, and the ones they point at now.
REEXPORTED = (
    ("_badge_for", "badge_for"),
    ("_detect_chairman_intent", "detect_chairman_intent"),
    ("_configured_tool_defaults", "configured_tool_defaults"),
    ("suggest_tools_for_project", "suggest_tools_for_project"),
    ("all_tool_catalog", "tool_catalog"),
)

# The constants that moved with them.
REEXPORTED_CONSTANTS = (
    ("_STATUS_BADGES", "STATUS_BADGES"),
    ("_STATUS_KEYWORDS", "STATUS_KEYWORDS"),
    ("_TOOL_DEFAULTS_BY_PROJECT", "TOOL_DEFAULTS_BY_PROJECT"),
    ("_DEFAULT_TOOLS", "BASE_TOOLS"),
)


@pytest.fixture()
def boardroom_db(tmp_path, monkeypatch):
    """A database with a team the new seats belong to."""
    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "boardroom.db")
    dbmod.init_db()
    team = dbmod.create_team("northwind", "Northwind")
    return SimpleNamespace(team=team)


@pytest.fixture()
def config(tmp_path, monkeypatch):
    """A config.json the seat templates are read from."""
    monkeypatch.setenv("OPS_CONFIG_PATH", str(tmp_path / "config.json"))

    def write(obj):
        (tmp_path / "config.json").write_text(json.dumps(obj), encoding="utf-8")

    return write


# ------------------------------------------------------------- the move ---

def test_boardroom_still_reexports_the_role_names():
    """Every caller that reached for boardroom.<name> keeps working."""
    for old_name, new_name in REEXPORTED:
        assert getattr(boardroom, old_name) is getattr(boardroom_roles, new_name), (
            "boardroom." + old_name + " is not the boardroom_roles one")
        assert getattr(boardroom_roles, new_name).__module__ == "ops_dashboard.boardroom_roles"


def test_boardroom_still_reexports_the_role_constants():
    for old_name, new_name in REEXPORTED_CONSTANTS:
        assert getattr(boardroom, old_name) is getattr(boardroom_roles, new_name)


def test_the_implementation_lives_in_the_new_module():
    """The move is a move: boardroom.py points at the new module, it does
    not keep a second copy of the code."""
    source = Path(boardroom.__file__).read_text(encoding="utf-8")
    for moved in ("_badge_for", "_detect_chairman_intent", "_configured_tool_defaults",
                  "suggest_tools_for_project", "all_tool_catalog"):
        assert ("def " + moved + "(") not in source, "boardroom.py still defines " + moved
    for moved in ("_STATUS_BADGES", "_STATUS_KEYWORDS", "_TOOL_DEFAULTS_BY_PROJECT"):
        assert (moved + " = {") not in source, "boardroom.py still defines " + moved


def test_the_new_module_is_imported_on_its_own():
    """``import ops_dashboard.boardroom_roles`` must not blow up.

    The module reads the config file and nothing else, so there is no
    circular import: importing it first cannot leave boardroom importing
    names that do not exist yet.
    """
    repo = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [sys.executable, "-c",
         "import ops_dashboard.boardroom_roles as br; "
         "import ops_dashboard.boardroom as b; "
         "print(b._badge_for is br.badge_for)"],
        cwd=repo, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "True"


# -------------------------------------------------------------- the seat ---

def test_a_seat_without_a_persona_gets_the_default_one():
    seat = boardroom_roles.seat_template()
    assert seat["persona"] == boardroom_roles.DEFAULT_PERSONA


def test_the_persona_is_stripped():
    seat = boardroom_roles.seat_template(persona="  growth lead  ")
    assert seat["persona"] == "growth lead"


def test_a_blank_persona_gets_the_default_one():
    seat = boardroom_roles.seat_template(persona="   ")
    assert seat["persona"] == boardroom_roles.DEFAULT_PERSONA


def test_the_tier_is_clamped_at_both_ends():
    assert boardroom_roles.seat_template(tier=0)["tier"] == 1
    assert boardroom_roles.seat_template(tier=99)["tier"] == 4
    assert boardroom_roles.seat_template(tier=3)["tier"] == 3


def test_a_tier_that_is_not_a_number_is_refused():
    with pytest.raises(ValueError):
        boardroom_roles.seat_template(tier="two")


def test_an_unknown_maturity_falls_back_to_the_default():
    seat = boardroom_roles.seat_template(maturity="unicorn")
    assert seat["maturity"] == boardroom_roles.DEFAULT_MATURITY


@pytest.mark.parametrize("stage", ["chaotic", "traction", "scale", "mature", "pause"])
def test_a_known_maturity_is_kept(stage):
    assert boardroom_roles.seat_template(maturity=stage)["maturity"] == stage


def test_the_seat_says_how_many_tools_it_holds():
    seat = boardroom_roles.seat_template(tier=3, maturity="scale",
                                         tools=["read_file", "write_file"])
    assert seat["status_detail"] == "Tools: 2 enabled · tier 3 · scale"


def test_a_seat_without_tools_says_so():
    seat = boardroom_roles.seat_template()
    assert seat["status_detail"] == "Tools: 0 enabled · tier 2 · traction"


def test_the_same_seat_always_comes_out():
    """The template is pure: the wizard and the endpoint cannot disagree."""
    first = boardroom_roles.seat_template(persona="growth lead", tier=3,
                                          maturity="scale", tools=["read_file"])
    second = boardroom_roles.seat_template(persona="growth lead", tier=3,
                                           maturity="scale", tools=["read_file"])
    assert first == second


def test_the_seat_carries_the_tools_it_holds():
    seat = boardroom_roles.seat_template(tools=["read_file", "write_file"])
    assert seat["tools"] == ["read_file", "write_file"]


def test_the_notes_say_when_the_seat_was_made_and_who_it_is():
    notes = boardroom_roles.seat_notes("growth lead", "2026-12-02")
    assert notes == "Created by Boardroom on 2026-12-02. Persona: growth lead"


def test_the_notes_are_truncated():
    notes = boardroom_roles.seat_notes("x" * 300, "2026-12-02")
    assert notes.count("x") == 120


def test_the_audit_row_names_the_seat():
    assert boardroom_roles.seat_audit_title("Alex") == "New CEO created: Alex"


# ------------------------------------------------------------- the tools ---

def test_every_seat_gets_the_base_tools():
    assert "read_file" in boardroom_roles.BASE_TOOLS
    assert "request_chairman_decision" in boardroom_roles.BASE_TOOLS


def test_the_base_tools_are_in_the_catalog():
    names = {t["name"] for t in boardroom_roles.tool_catalog()}
    assert set(boardroom_roles.BASE_TOOLS) <= names


def test_the_catalog_has_no_duplicate_names():
    names = [t["name"] for t in boardroom_roles.tool_catalog()]
    assert len(names) == len(set(names))


def test_every_tool_says_what_it_is_and_where_it_belongs():
    for tool in boardroom_roles.tool_catalog():
        assert tool["name"] and tool["category"] and tool["description"], tool


def test_a_project_without_templates_gets_the_base_tools():
    assert boardroom_roles.suggest_tools_for_project("northwind") == boardroom_roles.BASE_TOOLS
    assert boardroom_roles.suggest_tools_for_project(None) == boardroom_roles.BASE_TOOLS


def test_the_holdco_project_gets_its_own_templates():
    tools = boardroom_roles.suggest_tools_for_project("holdco")
    assert tools[:len(boardroom_roles.BASE_TOOLS)] == boardroom_roles.BASE_TOOLS
    assert "schedule_chairman_brief" in tools


def test_the_suggestion_never_hands_the_same_tool_twice():
    assert len(boardroom_roles.suggest_tools_for_project("holdco")) == len(
        set(boardroom_roles.suggest_tools_for_project("holdco")))


def test_the_config_replaces_the_built_in_entry(config):
    config({"boardroom": {"tool_defaults_by_project": {"holdco": ["read_finance_report"]}}})
    assert boardroom_roles.suggest_tools_for_project("holdco")[-1] == "read_finance_report"
    assert "schedule_chairman_brief" not in boardroom_roles.suggest_tools_for_project("holdco")


def test_the_config_adds_a_project_of_your_own(config):
    config({"boardroom": {"tool_defaults_by_project": {"northwind": ["publish_blog_post"]}}})
    assert boardroom_roles.suggest_tools_for_project("northwind")[-1] == "publish_blog_post"


def test_unknown_tools_never_reach_a_seat(config):
    config({"boardroom": {"tool_defaults_by_project": {"northwind": ["rm_rf", "publish_blog_post"]}}})
    assert boardroom_roles.suggest_tools_for_project("northwind")[-1] == "publish_blog_post"
    assert "rm_rf" not in boardroom_roles.suggest_tools_for_project("northwind")


def test_a_broken_config_is_ignored(tmp_path, monkeypatch):
    (tmp_path / "config.json").write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("OPS_CONFIG_PATH", str(tmp_path / "config.json"))
    assert boardroom_roles.suggest_tools_for_project("northwind") == boardroom_roles.BASE_TOOLS


# ----------------------------------------------------------- the statuses ---

def test_a_known_status_gets_its_badge():
    assert boardroom_roles.badge_for("blocked") == ("🔴", "blocked")
    assert boardroom_roles.badge_for("waiting") == ("🟡", "waiting")


def test_the_status_is_matched_case_insensitively():
    assert boardroom_roles.badge_for("BLOCKED") == ("🔴", "blocked")


def test_an_unknown_status_gets_the_neutral_badge():
    assert boardroom_roles.badge_for("unicorn") == ("⚪", "unicorn")


def test_without_a_status_the_badge_says_unknown():
    assert boardroom_roles.badge_for(None) == ("⚪", "unknown")


def test_a_chairman_message_can_flip_the_status():
    intent = boardroom_roles.detect_chairman_intent("I need your approval to ship")
    assert intent is not None
    assert intent["status"] == "waiting"
    assert "approval" in intent["detail"]


def test_a_chairman_message_can_unblock_a_seat():
    intent = boardroom_roles.detect_chairman_intent("go ahead")
    assert intent is not None
    assert intent["status"] == "working"


def test_an_ambiguous_message_flips_nothing():
    """'approve' (not 'approved') is left out on purpose."""
    assert boardroom_roles.detect_chairman_intent("approve it") is None


def test_a_quiet_message_flips_nothing():
    assert boardroom_roles.detect_chairman_intent("good morning") is None
    assert boardroom_roles.detect_chairman_intent("") is None


def test_the_first_matching_status_wins():
    """The declaration order decides, so the order of STATUS_KEYWORDS is
    part of the contract — not the prose around it."""
    intent = boardroom_roles.detect_chairman_intent("it is blocked, I need approval")
    assert intent is not None
    assert intent["status"] == "waiting"


# -------------------------------------------------------- the whole path ---

def test_a_new_seat_is_saved_with_the_shape_the_template_says(boardroom_db):
    """The template is not decoration: it has to reach the database."""
    seat = boardroom_roles.seat_template(
        persona="growth lead", tier=3, maturity="scale", tools=["read_file", "write_file"])

    row = boardroom.create_ceo(
        name="Alex", project_slug="northwind", persona_summary="growth lead",
        tier=3, maturity="scale", tools=["read_file", "write_file"])

    with dbmod.db() as conn:
        member = conn.execute(
            "SELECT capabilities, notes, status_detail FROM team_members WHERE id = ?",
            (row["id"],)).fetchone()
        autonomy = conn.execute(
            "SELECT default_tier, maturity_stage, per_action FROM autonomy_config "
            "WHERE member_id = ?", (row["id"],)).fetchone()

    assert member["capabilities"] == seat["persona"]
    assert member["status_detail"] == seat["status_detail"]
    assert "Created by Boardroom on" in member["notes"]
    assert autonomy["default_tier"] == seat["tier"]
    assert autonomy["maturity_stage"] == seat["maturity"]
    assert json.loads(autonomy["per_action"]) == {"read_file": 1, "write_file": 1}


def test_a_new_seat_takes_the_default_persona_when_none_is_given(boardroom_db):
    row = boardroom.create_ceo(
        name="Alex", project_slug="northwind", persona_summary="   ", tier=9, maturity="nope")
    with dbmod.db() as conn:
        member = conn.execute(
            "SELECT capabilities, status_detail FROM team_members WHERE id = ?",
            (row["id"],)).fetchone()
    assert member["capabilities"] == boardroom_roles.DEFAULT_PERSONA
    assert member["status_detail"] == "Tools: 0 enabled · tier 4 · traction"


def test_the_audit_row_names_the_seat_that_was_created(boardroom_db):
    from ops_dashboard.db_auth import create_user

    user = create_user(email="alex@example.invalid", name="Alex")
    assert user is not None

    row = boardroom.create_ceo(
        name="Alex", project_slug="northwind", persona_summary="growth lead",
        chairman_user_id=user["id"])

    with dbmod.db() as conn:
        decision = conn.execute(
            "SELECT title, kind FROM boardroom_decisions WHERE member_id = ?",
            (row["id"],)).fetchone()
    assert decision["kind"] == "ceo_created"
    assert decision["title"] == "New CEO created: Alex"


def test_the_inbox_shows_the_badge_of_the_new_module(boardroom_db):
    """The badge the chairman reads comes from the roles module now."""
    row = boardroom.create_ceo(
        name="Alex", project_slug="northwind", persona_summary="growth lead")
    with dbmod.db() as conn:
        conn.execute("UPDATE team_members SET status = 'blocked' WHERE id = ?", (row["id"],))
        conn.commit()

    item = next(i for i in boardroom.inbox()["items"] if i["id"] == row["id"])
    assert item["status"] == "blocked"
    assert item["status_icon"] == boardroom_roles.badge_for("blocked")[0]
    assert item["status_label"] == "blocked"


def test_a_chairman_message_flips_the_stored_status(boardroom_db):
    """The intent detection is not decoration: it has to reach the row."""
    row = boardroom.create_ceo(
        name="Alex", project_slug="northwind", persona_summary="growth lead")
    boardroom.append_ceo_message(row["id"], None, "chairman", "I need your approval")
    with dbmod.db() as conn:
        member = conn.execute(
            "SELECT status, status_detail FROM team_members WHERE id = ?", (row["id"],)).fetchone()
    assert member["status"] == "waiting"
    assert "approval" in member["status_detail"]

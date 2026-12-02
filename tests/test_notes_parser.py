"""How a note says what it is: the reader of the vault's convention.

``ops_dashboard/notes_parser.py`` was split out of ``notes_structure.py``.
These tests pin what the move must not change:

* ``notes_structure.py`` still re-exports the names, so every caller that
  reached for ``notes_structure._frontmatter`` (or for the rest of the
  convention) keeps working -- and the implementation really lives in the
  new module now;
* the new module can be imported on its own (no circular import);
* the frontmatter of a note is read as plain strings, whatever it was
  written like;
* a wikilink points at a note, not at a folder and not at a section;
* the headings of a text are its names, without the hashes;
* a section of an index knows the notes it lists and the group it belongs
  to;
* the notes of a vault are read the way the vault writes them.

The people in the fixtures are fictional on purpose (``alex``,
``northwind``): no name of the team is used here, and no real path.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from ops_dashboard import notes_parser

REEXPORTED = (
    ("_frontmatter", "frontmatter"),
    ("_headings", "headings"),
    ("_is_heading", "is_heading"),
    ("_link_targets", "link_targets"),
    ("_read_notes", "read_notes"),
    ("_section_of", "section_of"),
    ("_sections_of", "sections_of"),
    ("stems_in", "stems_in"),
)


@pytest.fixture()
def vault(tmp_path):
    """A small vault: a hub, two projects and a note of one of them."""
    root = tmp_path / "vault"
    (root / "projects" / "alex").mkdir(parents=True)

    def note(rel: str, text: str) -> Path:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    note("projects/_index.md", """---
title: Projects
type: hub
tags: [hub, project]
---

# Projects

## Active
- [[alex]] — the first one
- [[northwind]] — the second one
""")
    note("projects/alex.md", """---
title: Alex
type: project
status: active
tags: [client, saas]
---

# Alex

Some notes about alex, and [[northwind]] for the rest.
""")
    note("projects/northwind.md", """---
title: Northwind
type: project
status: idea
---

# Northwind
""")
    note("projects/alex/architecture.md", """---
title: Architecture
type: note
---

# Architecture

## Details

The part nobody wrote yet.
""")
    note("daily/2026-10-01.md", """---
title: 2026-10-01
---

# Day one

Talked about alex today.
""")
    return root


# --------------------------------------------------------------- the move ---

def test_notes_structure_reexports_the_convention():
    """``notes_structure.<name>`` must keep working: the names are
    re-exported, and the implementation is the one of the new module (not a
    stale copy)."""
    from ops_dashboard import notes_structure

    for old_name, new_name in REEXPORTED:
        assert getattr(notes_structure, old_name) is getattr(notes_parser, new_name), (
            f"notes_structure.{old_name} is not the notes_parser one")
        assert getattr(notes_parser, new_name).__module__ == "ops_dashboard.notes_parser"


def test_the_new_module_is_imported_on_its_own():
    """``import ops_dashboard.notes_parser`` must not blow up.

    The module reads nothing but the standard library, so there is no
    circular import: importing it first cannot leave ``notes_structure``
    importing names that do not exist yet.
    """
    repo = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [sys.executable, "-c",
         "import ops_dashboard.notes_parser as np; print(np.frontmatter.__module__)"],
        cwd=repo, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "ops_dashboard.notes_parser"


# ------------------------------------------------------------ frontmatter ---

def test_the_frontmatter_is_read_as_plain_strings():
    text = "---\ntitle: Alex\ntype: project\n---\n\nthe body"

    assert notes_parser.frontmatter(text) == {
        "title": "Alex", "type": "project"}


def test_a_note_without_frontmatter_has_none():
    assert notes_parser.frontmatter("# Alex\n\njust a note") == {}


def test_a_frontmatter_that_is_never_closed_has_none():
    """A note that is being written right now is not a broken vault."""
    assert notes_parser.frontmatter("---\ntitle: Alex\n\nstill writing") == {}


def test_the_keys_are_lowercased_and_the_quotes_are_dropped():
    text = "---\nTitle: 'Alex'\nTYPE: project\n---\n"

    front = notes_parser.frontmatter(text)

    assert front == {"title": "Alex", "type": "project"}


def test_a_key_with_spaces_in_it_is_still_a_key():
    text = "---\nproject name: Alex\n---\n"

    assert notes_parser.frontmatter(text) == {"project name": "Alex"}


# --------------------------------------------------------------- wikilinks ---

def test_a_link_points_at_a_note():
    assert notes_parser.link_targets("see [[Alex]] for the rest") == {"Alex"}


def test_a_link_to_a_folder_is_a_link_to_the_note():
    """``folder/note.md`` and ``note`` are the same note."""
    assert notes_parser.link_targets("[[projects/alex.md]]") == {"alex"}
    assert notes_parser.link_targets("[[projects/alex]]") == {"alex"}


def test_the_alias_of_a_link_is_not_the_name_of_a_note():
    assert notes_parser.link_targets("[[alex|the first one]]") == {"alex"}


def test_a_link_to_a_section_is_a_link_to_no_note():
    assert notes_parser.link_targets("[[#a section]]") == set()


def test_the_same_note_linked_twice_is_linked_once():
    assert notes_parser.link_targets("[[alex]] and [[alex]] again") == {"alex"}


# ---------------------------------------------------------------- headings ---

def test_the_headings_are_their_names():
    text = "# Projects\n## Active\n### Details\n"

    assert notes_parser.headings(text) == ["Projects", "Active", "Details"]


def test_a_line_that_is_not_a_heading_is_not_one():
    text = "## Active\nnot a heading\n####### too deep\n"

    assert notes_parser.headings(text) == ["Active"]


def test_a_heading_is_found_whatever_the_case():
    assert notes_parser.is_heading("## Active", "active")
    assert notes_parser.is_heading("## Active", "  Active  ")


def test_a_line_that_is_not_that_heading_is_not_it():
    assert not notes_parser.is_heading("## Ideas", "Active")
    assert not notes_parser.is_heading("plain text", "Active")


# ---------------------------------------------------------------- sections ---

def test_a_section_knows_the_notes_it_lists():
    text = "## Active\n- [[alex]] — the first one\n- [[northwind]] — the second one\n"

    sections = notes_parser.sections_of(text)

    assert len(sections) == 1
    assert sections[0]["title"] == "Active"
    assert sections[0]["entries"] == ["alex", "northwind"]


def test_a_subsection_knows_the_group_it_belongs_to():
    text = "## Activos\n### SaaS\n- [[alex]]\n"

    sections = notes_parser.sections_of(text)

    assert sections[0]["group"] == "Activos"
    assert sections[1]["group"] == "Activos"


def test_a_line_before_the_first_section_lists_nothing():
    text = "- [[alex]]\n## Active\n- [[northwind]]\n"

    sections = notes_parser.sections_of(text)

    assert sections[0]["entries"] == ["northwind"]


def test_a_section_ends_where_a_heading_of_its_level_starts():
    text = "## Active\n- [[alex]]\n## Ideas\n- [[northwind]]\n"

    start, end = notes_parser.section_of(text, "Active")

    assert text.splitlines()[start] == "## Active"
    assert text.splitlines()[end] == "## Ideas"


def test_a_section_that_is_not_there_has_no_range():
    assert notes_parser.section_of("## Active\n", "Ideas") is None


def test_the_names_in_a_list_of_index_lines():
    lines = ["- [[alex]] — the first one", "- [[northwind]] — the second one", "not a line"]

    assert notes_parser.stems_in(lines) == ["alex", "northwind"]


# ------------------------------------------------------------------- tags ---

def test_the_tags_of_a_frontmatter_are_plain_names():
    front = {"tags": "[client, saas]"}

    assert notes_parser.tags_of(front) == ["client", "saas"]


def test_the_tags_may_be_written_in_several_ways():
    assert notes_parser.tags_of({"tags": "client saas"}) == ["client", "saas"]
    assert notes_parser.tags_of({"tags": "[#Client, #saas]"}) == ["client", "saas"]


def test_a_note_without_tags_has_none():
    assert notes_parser.tags_of({}) == []


# ------------------------------------------------------------- the notes ---

def test_every_note_of_the_vault_is_read(vault):
    notes = notes_parser.read_notes([vault])

    assert sorted(n["stem"] for n in notes) == [
        "2026-10-01", "_index", "alex", "architecture", "northwind"]


def test_a_note_says_what_it_is(vault):
    notes = {n["stem"]: n for n in notes_parser.read_notes([vault])}

    alex = notes["alex"]
    assert alex["type"] == "project"
    assert alex["status"] == "active"
    assert alex["title"] == "Alex"
    assert alex["tags"] == ["client", "saas"]


def test_a_note_says_what_it_points_at(vault):
    notes = {n["stem"]: n for n in notes_parser.read_notes([vault])}

    assert notes["alex"]["links"] == {"northwind"}


def test_a_note_says_how_it_is_laid_out(vault):
    notes = {n["stem"]: n for n in notes_parser.read_notes([vault])}

    assert notes["architecture"]["headings"] == [(6, "Architecture"), (8, "Details")]


def test_a_project_page_is_not_the_note_of_its_own_folder(vault):
    """The page of a project sits in the folder; its notes are inside it."""
    notes = {n["stem"]: n for n in notes_parser.read_notes([vault])}

    assert notes["alex"]["is_project_page"] is True
    assert notes["architecture"]["is_project_page"] is False


def test_a_note_knows_where_it_lives(vault):
    notes = {n["stem"]: n for n in notes_parser.read_notes([vault])}

    assert notes["architecture"]["rel"] == "projects/alex/architecture.md"
    assert notes["alex"]["in_projects"] is True
    assert notes["2026-10-01"]["in_projects"] is False


def test_a_folder_that_is_not_there_holds_no_notes(tmp_path):
    assert notes_parser.read_notes([tmp_path / "nowhere"]) == []

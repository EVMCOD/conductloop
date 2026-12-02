"""The graph of the notes: who points at whom, and what is missing.

``ops_dashboard/notes_graph.py`` was split out of ``notes_structure.py``.
These tests pin what the move must not change:

* ``notes_structure.py`` still re-exports the names, so every caller that
  reached for ``notes_structure.index_drift`` (or for the rest of the
  graph) keeps working -- and the implementation really lives in the
  new module now;
* the new module can be imported on its own (no circular import);
* a project that no index mentions is reported, and a link that points at
  a note that was never written is reported too;
* the notes of a project that its own page does not link are found, and
  a note that merely mentions the project is not one of its notes;
* a note that holds a copy of itself is reported, and two sections with
  the same name are not a copy.

The people in the fixtures are fictional on purpose (``alex``,
``northwind``): no name of the team is used here, and no real path.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from ops_dashboard import notes_graph

REEXPORTED = (
    ("_vault_roots", "vault_roots"),
    ("index_drift", "index_drift"),
    ("_notes_that_repeat_themselves", "notes_that_repeat_themselves"),
    ("unlinked_notes", "unlinked_notes"),
)


@pytest.fixture()
def vault(tmp_path):
    """A vault with a hand-made index, two projects and the notes of one."""
    root = tmp_path / "vault"
    (root / "projects" / "alex").mkdir(parents=True)
    (root / "daily").mkdir(parents=True)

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
- [[zephyr]] — a note that was never written
""")
    note("projects/alex.md", """---
title: Alex
type: project
status: active
---

# Alex

The notes of this project live in its own folder: [[roadmap]].
""")
    note("projects/northwind.md", """---
title: Northwind
type: project
status: idea
---

# Northwind

This one never made it into the index.
""")
    note("projects/alex/roadmap.md", """---
title: Roadmap
type: note
---

# Roadmap

The page of the project links this one.
""")
    note("projects/alex/architecture.md", """---
title: Architecture
type: note
---

# Architecture

The page of the project forgot this one.
""")
    note("daily/2026-10-01.md", """---
title: 2026-10-01
---

# Day one

Talked about alex today.
""")
    return root


@pytest.fixture()
def repeated(tmp_path):
    """A vault with a note that holds two of itself, and one that does not."""
    root = tmp_path / "repeated"

    def note(rel: str, text: str) -> Path:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    filler = "\n".join(f"line {i}" for i in range(120))
    note("long.md", f"""---
title: Long
type: note
---

# Long

## Details
{filler}

## Details
""")
    note("short.md", """---
title: Short
type: note
---

# Short

## Details
one line

## Details
another line
""")
    return root


# --------------------------------------------------------------- the move ---

def test_notes_structure_reexports_the_graph():
    """``notes_structure.<name>`` must keep working: the names are
    re-exported, and the implementation is the one of the new module (not a
    stale copy)."""
    from ops_dashboard import notes_structure

    for old_name, new_name in REEXPORTED:
        assert getattr(notes_structure, old_name) is getattr(notes_graph, new_name), (
            f"notes_structure.{old_name} is not the notes_graph one")
        assert getattr(notes_graph, new_name).__module__ == "ops_dashboard.notes_graph"


def test_the_new_module_is_imported_on_its_own():
    """``import ops_dashboard.notes_graph`` must not blow up.

    The module reads the vault and nothing else, so there is no circular
    import: importing it first cannot leave ``notes_structure`` importing
    names that do not exist yet.
    """
    repo = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [sys.executable, "-c",
         "import ops_dashboard.notes_graph as ng; "
         "import ops_dashboard.notes_structure as ns; "
         "print(ns.index_drift is ng.index_drift)"],
        cwd=repo, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "True"


# ----------------------------------------------------------------- drift ---

def test_a_project_is_a_note_that_says_so(vault):
    drift = notes_graph.index_drift(roots=[vault])

    assert drift["projects"] == 2            # alex and northwind
    assert drift["by_status"]["active"] == 1
    assert drift["by_status"]["idea"] == 1


def test_the_hubs_are_the_notes_that_index_other_notes(vault):
    drift = notes_graph.index_drift(roots=[vault])

    assert [h["stem"] for h in drift["hubs"]] == ["_index"]
    assert drift["hubs"][0]["links"] == 2


def test_a_project_that_is_not_in_the_index_is_reported(vault):
    drift = notes_graph.index_drift(roots=[vault])

    assert drift["missing_from_index"] == ["northwind"]
    assert "alex" not in drift["missing_from_index"]


def test_a_link_that_points_to_nothing_is_reported(vault):
    drift = notes_graph.index_drift(roots=[vault])

    assert drift["links_to_nothing"] == ["zephyr"]
    assert "alex" not in drift["links_to_nothing"]


def test_a_note_that_is_only_wanted_says_where_it_came_from(vault):
    """A link to a note that does not exist is an idea: the note that
    holds the link says where it came from."""
    drift = notes_graph.index_drift(roots=[vault])

    assert drift["wanted_notes"] == [{"stem": "zephyr", "from": ["_index"]}]


def test_the_ideas_are_counted_apart(vault):
    drift = notes_graph.index_drift(roots=[vault])

    assert drift["ideas"] == ["northwind"]
    assert drift["ideas_not_listed"] == ["northwind"]


def test_a_vault_without_notes_has_no_drift(tmp_path):
    drift = notes_graph.index_drift(roots=[tmp_path / "nowhere"])

    assert drift["notes"] == 0
    assert drift["projects"] == 0
    assert drift["missing_from_index"] == []


# -------------------------------------------------- the notes that repeat ---

def test_a_note_that_holds_two_of_itself_is_reported(repeated):
    drift = notes_graph.index_drift(roots=[repeated])

    repeats = drift["repeats_itself"]
    assert [r["stem"] for r in repeats] == ["long"]
    assert repeats[0]["heading"] == "Details"
    assert repeats[0]["lines"] >= 100


def test_two_sections_with_the_same_name_are_not_a_copy(repeated):
    """Two sections may have the same name: only a long copy is one."""
    drift = notes_graph.index_drift(roots=[repeated])

    assert "short" not in [r["stem"] for r in drift["repeats_itself"]]


def test_a_note_that_repeats_itself_is_told_where_it_is(repeated):
    from ops_dashboard import notes_parser

    repeats = notes_graph.notes_that_repeat_themselves(
        notes_parser.read_notes([repeated]))

    assert repeats[0]["path"].endswith("long.md")


# --------------------------------------------------------- unlinked notes ---

def test_a_note_of_a_project_that_its_page_does_not_link(vault):
    rows = notes_graph.unlinked_notes(roots=[vault])

    assert len(rows) == 1
    assert rows[0]["project"] == "alex"
    assert rows[0]["orphans"] == ["architecture"]
    assert rows[0]["count"] == 1


def test_a_note_that_the_page_links_is_not_an_orphan(vault):
    rows = notes_graph.unlinked_notes(roots=[vault])

    assert all("roadmap" not in row["orphans"] for row in rows)


def test_a_daily_note_that_mentions_a_project_is_not_one_of_its_notes(vault):
    """Mentioning a project is not belonging to it."""
    rows = notes_graph.unlinked_notes(roots=[vault])

    assert all("2026-10-01" not in row["orphans"] for row in rows)


def test_the_project_with_the_most_orphans_comes_first(tmp_path):
    """The project that forgot the most notes is the one to look at."""
    root = tmp_path / "vault"
    for project, notes in (("alex", 3), ("northwind", 1)):
        (root / "projects" / project).mkdir(parents=True)
        (root / "projects" / f"{project}.md").write_text(
            f"---\ntype: project\n---\n# {project}\n", encoding="utf-8")
        for i in range(notes):
            (root / "projects" / project / f"note-{i}.md").write_text(
                f"# Note {i}\n", encoding="utf-8")

    rows = notes_graph.unlinked_notes(roots=[root])

    assert [row["project"] for row in rows] == ["alex", "northwind"]
    assert rows[0]["count"] == 3


def test_the_orphans_are_capped_by_the_limit(tmp_path):
    """The list is for reading, not for counting: it is capped."""
    root = tmp_path / "vault"
    (root / "projects" / "alex").mkdir(parents=True)
    (root / "projects" / "alex.md").write_text(
        "---\ntype: project\n---\n# Alex\n", encoding="utf-8")
    for i in range(5):
        (root / "projects" / "alex" / f"note-{i}.md").write_text(
            f"# Note {i}\n", encoding="utf-8")

    rows = notes_graph.unlinked_notes(roots=[root], limit=2)

    assert rows[0]["count"] == 5
    assert rows[0]["orphans"] == ["note-0", "note-1"]


# --------------------------------------------------------- where it lives ---

def test_the_vault_and_the_folders_it_indexes_are_the_roots(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    extra = tmp_path / "extra"
    vault.mkdir()
    extra.mkdir()
    monkeypatch.setenv("OPS_VAULT_ROOT", str(vault))
    monkeypatch.setenv("OPS_EXTRA_VAULTS", str(extra))

    roots = notes_graph.vault_roots()

    assert roots == [vault, extra]


def test_a_folder_that_is_not_there_is_not_a_root(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("OPS_VAULT_ROOT", str(vault))
    monkeypatch.setenv("OPS_EXTRA_VAULTS", str(tmp_path / "nowhere"))

    assert notes_graph.vault_roots() == [vault]

"""The graph of the notes: who points at whom, and what is missing.

A vault is a set of notes and the links between them. The links are
written by hand, and so is the index of the projects, so the two drift
apart: a project note appears and no index mentions it, a link points at
a note that was never written, a project page forgets the notes that sit
in its own folder.

This module reads that graph and says what it finds. It never writes
anything: the index is the user's prose, and the product only points at
what is wrong with it.

Split out of ``notes_structure.py`` (2026-12-02). That module re-exports
the names, so every caller that reached for
``notes_structure.index_drift`` (or for the rest of the graph) keeps
working.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from . import db, notes_parser

# ── where the vault is ────────────────────────────────────────────────────

def vault_roots() -> list[Path]:
    """The folders the vault lives in.

    The vault itself, and the folders the library indexes: a note can be
    in the vault or next to it, and both are read the same way.
    """
    from . import library

    roots = [db.vault_root().expanduser()]
    for folder in library.index_folders():
        roots.append(folder.expanduser())
    return [r for r in roots if r.exists()]


# ── the relations between the notes ───────────────────────────────────────

def index_drift(*, roots: list[Path] | None = None) -> dict[str, Any]:
    """Where the vault's own index and the vault disagree.

    The index is written by hand, so it drifts: a project note appears and
    the index does not mention it, or the index counts thirty-three active
    projects and there are fifty. This reads the convention from the notes
    themselves — a project says what it is in its frontmatter, and the
    index says which notes belong — and reports the difference.
    """
    roots = roots if roots is not None else vault_roots()
    notes = notes_parser.read_notes(roots)
    by_stem: dict[str, list[dict[str, Any]]] = {}
    for note in notes:
        by_stem.setdefault(note["stem"], []).append(note)

    # The hubs: the notes that are indexes of other notes.
    hubs = sorted((n for n in notes if n["type"] == "hub"),
                  key=lambda n: -len(n["links"]))

    # A project page says so in its frontmatter and sits directly in the
    # projects folder. The notes inside a project's own folder are its
    # documentation — not projects — and they are what the "unlinked"
    # report is about.
    project_notes = [n for n in notes
                     if n["type"] == "project" and n["is_project_page"]]
    project_notes.sort(key=lambda n: n["stem"])

    listed: set[str] = set()
    for hub in hubs:
        listed |= hub["links"]

    by_status: dict[str, list[str]] = {}
    for note in project_notes:
        by_status.setdefault(note["status"] or "(no status)", []).append(note["stem"])

    missing = sorted(n["stem"] for n in project_notes if n["stem"] not in listed)
    ghosts = sorted(t for t in listed if t not in by_stem)

    # A link to a note that does not exist is an idea: you thought about it
    # enough to link it. The note that holds the link says where it came
    # from, which is what makes it actionable instead of broken.
    #
    # Some of them are the same note written with other separators
    # (example-app-static-site-seo-break / example_app_static_site_seo_break):
    # those are not ideas, they are a broken link with a twin.
    wanted: dict[str, list[str]] = {}
    for note in notes:
        for link in sorted(note["links"]):
            if link in by_stem:
                continue
            wanted.setdefault(link, []).append(note["stem"])

    # The ideas: the project notes that are waiting for a decision.
    ideas = sorted(by_status.get("idea", []) + by_status.get("open-decision", []))

    return {
        "notes": len(notes),
        "projects": len(project_notes),
        "by_status": {k: len(v) for k, v in sorted(by_status.items())},
        "hubs": [{"stem": h["stem"], "rel": h["rel"], "links": len(h["links"])}
                 for h in hubs],
        "listed": len(listed),
        "missing_from_index": missing,
        "links_to_nothing": ghosts,
        "wanted_notes": [{"stem": stem, "from": sorted(set(frm))[:3]}
                         for stem, frm in sorted(wanted.items())],
        "ideas": ideas,
        "ideas_not_listed": sorted(i for i in ideas if i not in listed),
        "repeats_itself": notes_that_repeat_themselves(notes),
    }


def notes_that_repeat_themselves(notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The notes that contain a copy of themselves.

    It happens when a file is pasted into itself, or when a sync writes
    the same block twice. The cost is not the size: it is that every
    pending shows up twice and nobody can tell which one is the real one.

    A heading that appears twice is not enough — two sections may have
    the same name — so the copy has to be a long one: the same heading a
    hundred lines further down means the note holds two of itself.
    """
    out: list[dict[str, Any]] = []
    for note in notes:
        heads = note.get("headings") or []
        seen: dict[str, int] = {}
        for line, head in heads:
            seen.setdefault(head, line)
        for head, first in seen.items():
            again = [line for line, h in heads if h == head and line != first]
            if not again:
                continue
            span = again[0] - first
            if span < 100:
                continue
            out.append({
                "stem": note["stem"],
                "path": note.get("path") or "",
                "heading": head,
                "lines": span,
            })
            break
    return out


def unlinked_notes(*, roots: list[Path] | None = None,
                   limit: int = 12) -> list[dict[str, Any]]:
    """The notes of a project that its own page does not link.

    A project keeps its documentation in its own folder — that is the
    convention — and its page links the notes that matter. The ones the
    page forgot are in the vault, the search finds them, and nobody sees
    them when they open the project.

    (A note that merely mentions the project is not one of its notes: a
    daily note that says "acme" is a daily note. What counts is the
    note that lives in the project's own folder.)
    """
    roots = roots if roots is not None else vault_roots()
    out: list[dict[str, Any]] = []
    for root in roots:
        projects_dir = root / "projects"
        if not projects_dir.is_dir():
            continue
        for page in sorted(projects_dir.glob("*.md")):
            if page.stem == "_index":
                continue
            try:
                text = page.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            fm = notes_parser.frontmatter(text)
            if fm.get("type", "").lower() not in ("project", ""):
                continue
            folder = projects_dir / page.stem
            if not folder.is_dir():
                continue
            linked = notes_parser.link_targets(text)
            orphans = sorted(p.stem for p in folder.glob("*.md") if p.stem not in linked)
            if orphans:
                out.append({
                    "project": page.stem,
                    "title": fm.get("title") or page.stem,
                    "path": str(page),
                    "folder": str(folder),
                    "orphans": orphans[:limit],
                    "count": len(orphans),
                })
    out.sort(key=lambda item: -item["count"])
    return out

"""How a note says what it is.

A vault is not a database: a note says what it is in its own words. The
frontmatter holds the facts (the type, the status, the title), the wikilinks
hold the relations, the headings hold the structure. This module is the
reader of that convention: it turns the text of a note into the pieces the
rest of the product works with.

It is deliberately not a YAML parser and not a Markdown parser. The values
here are a status, a type, a tag list — a note that does not fit is not
broken by it. What the convention does not say is simply not there.

Split out of ``notes_structure.py``. That module re-exports the names, so
every caller that reached for ``notes_structure._frontmatter`` (or for the
other helpers of the convention) keeps working.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import relpaths

# A wikilink: [[target]] or [[target|alias]]. The alias is the reader's
# convenience, not the name of the note.
WIKILINK_RE = re.compile(r"\[\[([^\]|]+)(?:\|[^\]]*)?\]\]")

# A frontmatter line: "key: value". The key is a word, the value anything.
FM_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_ -]*)\s*:\s*(.+?)\s*$")

# A heading, at any level. ``re.M`` so it can be read line by line or over
# a whole text at once.
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.M)

# The headings that open a section of an index: the ones two or three
# levels deep.
SECTION_HEADING_RE = re.compile(r"^(#{2,3})\s+(.+?)\s*$")

# The entries of a section: a bullet with a wikilink.
SECTION_ENTRY_RE = re.compile(r"^\s*[-*]\s+\[\[([^\]|]+)")

# The entries of an index line: a bullet with a wikilink, at the start of
# the line.
INDEX_ENTRY_RE = re.compile(r"^-\s+\[\[([^\]|]+)")

# The tags of a frontmatter line: a list, written in any of the ways a
# list is written.
TAGS_RE = re.compile(r"[^\[\],\s]+")


def frontmatter(text: str) -> dict[str, str]:
    """The frontmatter of a note, as plain strings.

    Deliberately not a YAML parser: the values here are a status, a type,
    a tag list. A note that does not fit is not broken by it.

    The keys are lowercased and the values are plain strings, so the
    frontmatter of a note can be compared with the frontmatter of another
    one without asking how either was written.
    """
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    out: dict[str, str] = {}
    for line in text[4:end].splitlines():
        m = FM_KEY_RE.match(line)
        if m:
            out[m.group(1).strip().lower()] = m.group(2).strip().strip("\"'")
    return out


def link_targets(text: str) -> set[str]:
    """The note names a piece of text links to.

    Only the name of the note matters: a link to ``folder/note.md`` and a
    link to ``note`` point at the same note. A link that is only an anchor
    (``[[#a section]]``) points at no note at all, and is left out.
    """
    out: set[str] = set()
    for m in WIKILINK_RE.finditer(text):
        target = m.group(1).strip().rstrip("\\")
        if not target or target.startswith("#"):
            continue
        out.add(target.split("/")[-1].removesuffix(".md"))
    return out


def headings(text: str) -> list[str]:
    """The headings of a text, in the order they appear.

    Without the hashes and without the spaces: the name of the heading is
    what the rest of the product compares.
    """
    return [m.group(2).strip() for m in HEADING_RE.finditer(text)]


def is_heading(line: str, heading: str) -> bool:
    """Whether a line is that heading.

    The comparison ignores the case and the surrounding spaces: the heading
    of a section is written by a person, and the product asks for it in
    another spelling.
    """
    m = HEADING_RE.match(line)
    if not m:
        return False
    return m.group(2).strip().lower() == heading.strip().lower()


def section_of(text: str, heading: str) -> tuple[int, int] | None:
    """The line range of a section: where it starts and where it ends.

    The section ends where a heading of the same level or shallower starts:
    a subsection belongs to the section above it.
    """
    lines = text.splitlines()
    start = None
    level = 0
    for i, line in enumerate(lines):
        m = HEADING_RE.match(line)
        if not m:
            continue
        if start is None and heading.lower() in m.group(2).lower():
            start = i
            level = len(m.group(1))
            continue
        if start is not None and len(m.group(1)) <= level:
            return (start, i)
    if start is None:
        return None
    return (start, len(lines))


def sections_of(text: str) -> list[dict[str, Any]]:
    """The sections of an index, with the notes each one lists.

    A heading opens a section; the entries under it are the notes it
    mentions. The heading hierarchy is kept, so a section knows the group
    it belongs to ("SaaS" under "🟢 Activos").
    """
    sections: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    group = ""
    for line in text.splitlines():
        heading = SECTION_HEADING_RE.match(line)
        if heading:
            level = len(heading.group(1))
            title = heading.group(2).strip()
            if level == 2:
                group = title
            current = {"title": title, "group": group, "entries": []}
            sections.append(current)
            continue
        entry = SECTION_ENTRY_RE.match(line)
        if entry and current is not None:
            target = entry.group(1).strip().rstrip("\\").split("/")[-1].removesuffix(".md")
            if target:
                current["entries"].append(target)
    return sections


def stems_in(lines: list[str]) -> list[str]:
    """The note names in a list of index lines."""
    out = []
    for line in lines:
        m = INDEX_ENTRY_RE.match(line)
        if m:
            out.append(m.group(1).strip())
    return out


def tags_of(front: dict[str, str]) -> list[str]:
    """The tags of a frontmatter, as a list of plain names.

    The list may be written in brackets, with commas or with spaces; the
    name of the tag is what matters, so the "#" and the case are dropped.
    """
    return [t.strip().lstrip("#").lower()
            for t in TAGS_RE.findall(front.get("tags", ""))]


def read_notes(roots: list[Path]) -> list[dict[str, Any]]:
    """Every note of the vault, with what its frontmatter says about it.

    The note is read as the vault writes it: the frontmatter says what it
    is (the type, the status, the title), the body says what it points at
    (the links) and how it is laid out (the headings).

    A file that cannot be read is left out: a note that is being written
    right now is not a broken vault.
    """
    out: list[dict[str, Any]] = []
    for root in roots:
        for path in root.rglob("*.md"):
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            fm = frontmatter(text)
            try:
                # The paths of the vault are the same on every platform: the
                # separator is always "/", so a note of the vault is the same
                # note everywhere (Windows would write "projects\alex\x.md").
                rel = relpaths.relative(path, root)
            except ValueError:
                rel = path.name
            out.append({
                "stem": path.stem,
                "rel": rel,
                "path": str(path),
                "frontmatter": fm,
                "type": (fm.get("type") or "").lower(),
                "status": (fm.get("status") or "").lower(),
                "tags": tags_of(fm),
                "title": fm.get("title") or path.stem,
                "links": link_targets(text),
                "headings": [(i + 1, line.lstrip("#").strip())
                             for i, line in enumerate(text.splitlines())
                             if line.startswith("#")],
                "mtime": int(path.stat().st_mtime),
                "in_projects": rel.startswith("projects/"),
                # A project page sits directly in the projects folder; the
                # notes inside its own folder are its documentation.
                "is_project_page": rel.startswith("projects/")
                and rel.count("/") == 1,
            })
    return out

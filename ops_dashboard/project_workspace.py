"""The workspace of a project: its instructions and its memory (task #272).

ChatGPT-style projects: a project is not only a folder of chats, it is a
small workspace with two texts of its own:

* **custom instructions** — how the owner wants the agents of this project
  to work ("answer in Spanish, never promise a date, ask before spending").
* **memory notes** — what is already known about the project ("the launch
  is on the 12th", "the client wants weekly reports").

The chat reads the two texts of the project the conversation belongs to and
puts them in the prompt of the turn, so the agent answers with the context
of the project and not only with the words of the person.

The storage is the table ``project_workspaces`` (migration 61): one row per
project key, with the two texts and the moment they were last written.

Every refusal of this module is a ``WorkspaceError``: it carries the code and
the status the route answers with (400), so a body that a person wrote wrong
is a clean answer and never a 500 of the server.
"""
from __future__ import annotations

import re
import sqlite3
import time
from typing import Any

from . import db

# How long each text may be. The instructions are the rules of a project
# (a page); the memory is what the project knows (a few pages).
MAX_INSTRUCTIONS = 4000
MAX_MEMORY = 8000
# The key of a project is a slug: the name the registry of the projects uses.
MAX_KEY = 120

_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")

# The marker of a field that was not given: the field keeps what it had.
_KEEP = object()


class WorkspaceError(ValueError):
    """A workspace the app cannot do. Carries the code and the status."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _now() -> int:
    return int(time.time())


def valid_key(project_key: Any) -> str:
    """The key of a project, as the app writes it.

    A key that is not a slug is not a project of the app: the answer is a
    400 of the route, never a row with a strange name in it.
    """
    key = str(project_key or "").strip()
    if not key:
        raise WorkspaceError("bad_request", "project_key is required")
    if len(key) > MAX_KEY or not _KEY_RE.match(key):
        raise WorkspaceError("bad_request", "project_key is not a valid project key")
    return key


def _text(value: Any, field: str, limit: int) -> str:
    """A field of the workspace, as the text it is stored as.

    A value that is not text (a number, a list, an object, a null) is
    refused here: the column is TEXT, and the refusal is a 400 of the
    route, never a 500 of the server and never a value that is quietly
    dropped.
    """
    if not isinstance(value, str):
        raise WorkspaceError("bad_request", field + " must be text")
    if len(value) > limit:
        raise WorkspaceError("bad_request",
                             field + " is too long (max " + str(limit) + ")")
    return value


def ensure_schema(conn: sqlite3.Connection) -> None:
    """The table of the workspaces, if it is not there yet.

    The migration creates it; this is the belt to its braces, for a
    database that was made before the migration existed.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS project_workspaces ("
        "  project_key TEXT PRIMARY KEY,"
        "  custom_instructions TEXT NOT NULL DEFAULT '',"
        "  memory_notes TEXT NOT NULL DEFAULT '',"
        "  updated_at INTEGER NOT NULL)")


def _empty(project_key: str) -> dict:
    """The workspace of a project that has none yet: two empty texts."""
    return dict(project_key=project_key, custom_instructions="",
                memory_notes="", updated_at=0)


def get_workspace(project_key: Any) -> dict:
    """The workspace of a project.

    A project that was never configured answers with two empty texts and no
    date: the panel of the chat opens on an empty page, and that is the
    truth (there is nothing written yet).
    """
    key = valid_key(project_key)
    try:
        with db.db() as conn:
            ensure_schema(conn)
            row = conn.execute(
                "SELECT custom_instructions, memory_notes, updated_at "
                "FROM project_workspaces WHERE project_key = ?", (key,)).fetchone()
    except sqlite3.Error:
        return _empty(key)
    if row is None:
        return _empty(key)
    return dict(project_key=key,
                custom_instructions=str(row["custom_instructions"] or ""),
                memory_notes=str(row["memory_notes"] or ""),
                updated_at=int(row["updated_at"] or 0))


def update_workspace(project_key: Any, *, custom_instructions: Any = _KEEP,
                     memory_notes: Any = _KEEP) -> dict:
    """Write the workspace of a project and give it back.

    Only the texts that are given are written: a body with just
    ``memory_notes`` leaves the instructions as they were. A text that is
    given and is not text (or is too long) is refused with a 400.
    """
    key = valid_key(project_key)
    instructions = (None if custom_instructions is _KEEP
                    else _text(custom_instructions, "custom_instructions", MAX_INSTRUCTIONS))
    memory = (None if memory_notes is _KEEP
              else _text(memory_notes, "memory_notes", MAX_MEMORY))
    now = _now()
    with db.db() as conn:
        ensure_schema(conn)
        row = conn.execute(
            "SELECT custom_instructions, memory_notes FROM project_workspaces "
            "WHERE project_key = ?", (key,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO project_workspaces (project_key, custom_instructions, "
                "memory_notes, updated_at) VALUES (?, ?, ?, ?)",
                (key, instructions or "", memory or "", now))
        else:
            new_instructions = (str(row["custom_instructions"] or "")
                                if instructions is None else instructions)
            new_memory = str(row["memory_notes"] or "") if memory is None else memory
            conn.execute(
                "UPDATE project_workspaces SET custom_instructions = ?, "
                "memory_notes = ?, updated_at = ? WHERE project_key = ?",
                (new_instructions, new_memory, now, key))
    return get_workspace(key)


def workspace_block(project_key: Any, project_name: str = "") -> str:
    """The two texts of a project, as a block of the prompt.

    Empty when the project has no workspace or when it is empty: a chat
    without a project pays nothing for a feature it does not use.
    """
    try:
        workspace = get_workspace(project_key)
    except WorkspaceError:
        return ""
    instructions = str(workspace.get("custom_instructions") or "").strip()
    memory = str(workspace.get("memory_notes") or "").strip()
    if not instructions and not memory:
        return ""
    name = str(project_name or "").strip()
    title = ("the project " + name) if name else "this project"
    parts = ["\n\nPROJECT INSTRUCTIONS (the rules of " + title +
             "; they come before anything else):\n" + (instructions or "(none)")]
    if memory:
        parts.append("\n\nPROJECT MEMORY (what is already known about " + title +
                     "; it is true even when the person does not say it):\n" + memory)
    return "".join(parts)

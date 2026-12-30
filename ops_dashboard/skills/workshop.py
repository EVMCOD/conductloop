"""The Skill Workshop: the reusable skills of the owner (task #271).

The workshop is the place where a skill is written, edited, switched on and
switched off — the idea of the OpenClaw 2.0 Skill Workshop: the skills of
an agent are not a pile of files but a list of things the person can read,
change and retire.

Two kinds of skill live in the workshop, and they are not the same thing:

* **Built-in** — the skills that ship with the app (the packs of
  ``ops_dashboard/skills/packs/``). Their text lives in the package, so the
  workshop cannot rewrite it: they can be switched on and off, and that is
  all. Their id is ``builtin-<pack>-<skill>``.
* **Custom** — the skills the owner wrote. They live in the table
  ``skill_workshop_skills`` (migration 60) and the workshop owns them: they
  can be created, edited and deleted.

Nothing here touches the network (D16) and nothing here executes a skill
file: a skill is text the owner wrote, and it is read as text.

A skill can also leave the app and come back: it is written as a standard
``SKILL.md`` (the shape Claude Code, OpenClaw 2.0, Hermes and Antigravity
all read) and it is read back from a file of that shape (task #293).

Every refusal of this module is a ``WorkshopError``: it carries the code and
the status the route answers with (400, 404 or 409), so a bad body is a
clean answer and never a 500 of the server.
"""
from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from .. import db
from . import packs

# How long each field may be. A skill is a page of text, not a novel.
MAX_NAME = 120
MAX_DESCRIPTION = 600
MAX_INSTRUCTIONS = 20000
# The text of a built-in skill is shown in the workshop, not edited: it is
# cut so the list of the skills stays light.
MAX_BUILTIN_INSTRUCTIONS = 4000

_SLUG_RE = re.compile(r"[^a-z0-9]+")
# The id of a built-in skill: 'builtin-<pack>-<skill>'.
BUILTIN_PREFIX = "builtin-"
# How long the built-in skills are kept before they are read again.
BUILTIN_TTL = 30.0
# The budget of a skill, in estimated tokens: above this the doctor says
# the skill is heavy (it eats the context window of the agent).
DEFAULT_WARN_TOKENS = 1500
# The characters per token of the estimate: four is the usual rule of the
# thumb, and it is an estimate and not a count of a tokenizer.
CHARS_PER_TOKEN = 4
# The cache of the built-in skills: the folder they were read from and the
# moment they were read.
_BUILTIN_CACHE: dict[str, Any] = {"key": None, "at": 0.0, "skills": []}


class WorkshopError(ValueError):
    """A skill the workshop cannot do. Carries the code and the status."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _now() -> int:
    return int(time.time())


def slugify(name: str) -> str:
    """The slug of a skill: its name in lower case, with dashes."""
    slug = _SLUG_RE.sub("-", (name or "").strip().lower()).strip("-")
    return slug[:60].strip("-") or "skill"


def _text(value: Any, field: str, limit: int, *, required: bool = False) -> str:
    """A field of the workshop, as the text it is stored as.

    A value that is not text (a number, a list, an object) is refused here:
    the column is TEXT and the refusal is a 400 of the route, never a 500 of
    the server and never a value that is quietly dropped.
    """
    if value is None:
        if required:
            raise WorkshopError("bad_request", field + " is required", 400)
        return ""
    if not isinstance(value, str):
        raise WorkshopError("bad_request", field + " must be text", 400)
    if len(value) > limit:
        raise WorkshopError("bad_request", field + " is too long (max " + str(limit) + ")", 400)
    if required and not value.strip():
        raise WorkshopError("bad_request", field + " is required", 400)
    return value.strip() if required else value


def _flag(value: Any, field: str) -> bool:
    """A field that is a yes or a no. Anything else is a 400."""
    if not isinstance(value, bool):
        raise WorkshopError("bad_request", field + " must be true or false", 400)
    return value


def _row_to_skill(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "slug": row["slug"],
        "name": row["name"],
        "description": row["description"],
        "instructions": row["instructions"],
        "enabled": bool(row["enabled"]),
        "built_in": False,
        "updated_at": int(row["updated_at"]),
        "created_at": int(row["created_at"]),
    }


def _instructions_of(path: Any, limit: int = MAX_BUILTIN_INSTRUCTIONS) -> str:
    """The body of a built-in skill (the text under its frontmatter)."""
    if not path:
        return ""
    try:
        from .parse import parse_skill_file
        parsed = parse_skill_file(Path(str(path)))
    except Exception:
        return ""
    return (parsed.body or "").strip()[:limit]


def builtin_skills() -> list[dict[str, Any]]:
    """The skills that ship with the app, one row per skill of every pack.

    The list is cached for a short while: the built-in skills only change
    when the app is updated, and reading them means parsing one SKILL.md
    per skill — the dashboard asks for them on every visit.
    """
    base = str(getattr(packs, "PACKS_DIR", ""))
    now = time.monotonic()
    if _BUILTIN_CACHE["key"] == base and now - _BUILTIN_CACHE["at"] < BUILTIN_TTL:
        return [dict(skill) for skill in _BUILTIN_CACHE["skills"]]
    out = _read_builtin_skills()
    _BUILTIN_CACHE.update({"key": base, "at": now, "skills": out})
    return [dict(skill) for skill in out]


def _read_builtin_skills() -> list[dict[str, Any]]:
    """The built-in skills, read from the packs of the app."""
    out: list[dict[str, Any]] = []
    try:
        discovered = packs.discover_packs()
    except Exception:
        return out
    for pack in discovered:
        for skill in pack.get("skills") or []:
            name = str(skill.get("name") or "").strip()
            if not name:
                continue
            skill_id = BUILTIN_PREFIX + str(pack.get("id") or "") + "-" + name
            out.append({
                "id": skill_id,
                "slug": skill_id,
                "name": name,
                "description": str(skill.get("description") or ""),
                "instructions": _instructions_of(skill.get("path")),
                "enabled": True,
                "built_in": True,
                "pack": str(pack.get("id") or ""),
                "pack_title": str(pack.get("title") or ""),
                "updated_at": 0,
                "created_at": 0,
            })
    return sorted(out, key=lambda s: s["name"])


def _builtin_states(conn: sqlite3.Connection) -> dict[str, bool]:
    """What the owner decided about the built-in skills (on or off)."""
    try:
        rows = conn.execute(
            "SELECT skill_id, enabled FROM skill_workshop_builtin_state").fetchall()
    except sqlite3.Error:
        return {}
    return {str(r["skill_id"]): bool(r["enabled"]) for r in rows}


def _custom_skills(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    try:
        rows = conn.execute(
            "SELECT id, slug, name, description, instructions, enabled, created_at, updated_at "
            "FROM skill_workshop_skills ORDER BY name COLLATE NOCASE, id").fetchall()
    except sqlite3.Error:
        return []
    return [_row_to_skill(r) for r in rows]


def list_skills() -> list[dict[str, Any]]:
    """Every skill of the workshop: the custom ones and the built-in ones."""
    with db.db() as conn:
        custom = _custom_skills(conn)
        states = _builtin_states(conn)
    builtins = builtin_skills()
    for skill in builtins:
        skill["enabled"] = states.get(str(skill["id"]), True)
    return custom + builtins


def _unique_slug(conn: sqlite3.Connection, base: str) -> str:
    """A slug that is not taken yet ('my-skill', 'my-skill-2', ...)."""
    slug = base
    number = 1
    while conn.execute(
            "SELECT 1 FROM skill_workshop_skills WHERE slug = ?", (slug,)).fetchone():
        number += 1
        slug = base + "-" + str(number)
    return slug


def _select_custom(conn: sqlite3.Connection, skill_id: str) -> sqlite3.Row | None:
    """The custom skill of an id (a number) or of a slug (a text)."""
    text = (skill_id or "").strip()
    if not text:
        return None
    if text.isdigit():
        try:
            number = int(text)
        except ValueError:
            return None
        if number <= 0 or number > 2 ** 63 - 1:
            return None
        return conn.execute(
            "SELECT id, slug, name, description, instructions, enabled, created_at, updated_at "
            "FROM skill_workshop_skills WHERE id = ?", (number,)).fetchone()
    return conn.execute(
        "SELECT id, slug, name, description, instructions, enabled, created_at, updated_at "
        "FROM skill_workshop_skills WHERE slug = ?", (text,)).fetchone()


def create_skill(*, name: Any, description: Any = "", instructions: Any = "",
                 enabled: Any = True) -> dict[str, Any]:
    """A new custom skill, and the row it is stored as."""
    clean_name = _text(name, "name", MAX_NAME, required=True)
    clean_description = _text(description, "description", MAX_DESCRIPTION)
    clean_instructions = _text(instructions, "instructions", MAX_INSTRUCTIONS)
    clean_enabled = _flag(enabled, "enabled")
    try:
        with db.db() as conn:
            slug = _unique_slug(conn, slugify(clean_name))
            now = _now()
            cur = conn.execute(
                "INSERT INTO skill_workshop_skills "
                "(slug, name, description, instructions, enabled, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (slug, clean_name, clean_description, clean_instructions,
                 1 if clean_enabled else 0, now, now))
            row = conn.execute(
                "SELECT id, slug, name, description, instructions, enabled, created_at, updated_at "
                "FROM skill_workshop_skills WHERE id = ?", (cur.lastrowid,)).fetchone()
    except sqlite3.Error as e:
        # The database refused the row: the answer is a clean JSON one, not
        # the traceback of the server.
        raise WorkshopError("storage_error", "the skill could not be saved: " + str(e), 500) from e
    if row is None:  # pragma: no cover - the row was written a line ago
        raise WorkshopError("storage_error", "the skill could not be saved", 500)
    return _row_to_skill(row)


def get_skill(skill_id: str) -> dict[str, Any]:
    """One skill of the workshop, or the 404 of a skill that is not there."""
    text = (skill_id or "").strip()
    if not text:
        raise WorkshopError("not_found", "no such skill", 404)
    with db.db() as conn:
        row = _select_custom(conn, text)
        if row is not None:
            return _row_to_skill(row)
        states = _builtin_states(conn)
    for skill in builtin_skills():
        if str(skill["id"]) == text:
            skill["enabled"] = states.get(text, True)
            return skill
    raise WorkshopError("not_found", "no such skill", 404)


def validate_changes(changes: dict[str, Any]) -> dict[str, Any]:
    """The fields of a change, checked once and for all.

    A body is checked before the skill it talks about is looked up: a body
    that is wrong is wrong whatever the id of the skill is, and the caller
    learns it is the body that has to be fixed.
    """
    known = ("name", "description", "instructions", "enabled")
    if not any(key in changes for key in known):
        raise WorkshopError("bad_request",
                            "name, description, instructions or enabled is required", 400)
    out: dict[str, Any] = {}
    if "name" in changes:
        out["name"] = _text(changes["name"], "name", MAX_NAME, required=True)
    if "description" in changes:
        out["description"] = _text(changes["description"], "description", MAX_DESCRIPTION)
    if "instructions" in changes:
        out["instructions"] = _text(changes["instructions"], "instructions", MAX_INSTRUCTIONS)
    if "enabled" in changes:
        out["enabled"] = _flag(changes["enabled"], "enabled")
    return out


def update_skill(skill_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Change a skill: its name, its description, its instructions or its state.

    A built-in skill is read-only: only its state can be changed, because
    its text lives in the package and not in the database of the owner.
    """
    text = (skill_id or "").strip()
    if not text:
        raise WorkshopError("not_found", "no such skill", 404)
    clean = validate_changes(changes)
    try:
        with db.db() as conn:
            row = _select_custom(conn, text)
            if row is not None:
                values: dict[str, Any] = {}
                if "name" in clean:
                    values["name"] = clean["name"]
                if "description" in clean:
                    values["description"] = clean["description"]
                if "instructions" in clean:
                    values["instructions"] = clean["instructions"]
                if "enabled" in clean:
                    values["enabled"] = 1 if clean["enabled"] else 0
                values["updated_at"] = _now()
                sets = ", ".join(key + " = ?" for key in values)
                conn.execute("UPDATE skill_workshop_skills SET " + sets + " WHERE id = ?",
                             (*values.values(), int(row["id"])))
                fresh = conn.execute(
                    "SELECT id, slug, name, description, instructions, enabled, created_at, updated_at "
                    "FROM skill_workshop_skills WHERE id = ?", (int(row["id"]),)).fetchone()
                if fresh is None:  # pragma: no cover - the row was there a line ago
                    raise WorkshopError("storage_error", "the skill could not be saved", 500)
                return _row_to_skill(fresh)
    except sqlite3.Error as e:
        # The database refused the change: a clean JSON answer, not a traceback.
        raise WorkshopError("storage_error", "the skill could not be saved: " + str(e), 500) from e
    # A built-in skill: only its state can be changed.
    builtin = None
    for skill in builtin_skills():
        if str(skill["id"]) == text:
            builtin = skill
            break
    if builtin is None:
        raise WorkshopError("not_found", "no such skill", 404)
    for key in ("name", "description", "instructions"):
        if key in clean:
            raise WorkshopError("built_in", "a built-in skill cannot be edited", 409)
    if "enabled" in clean:
        enabled = 1 if clean["enabled"] else 0
        try:
            with db.db() as conn:
                conn.execute(
                    "INSERT INTO skill_workshop_builtin_state (skill_id, enabled, updated_at) "
                    "VALUES (?, ?, ?) ON CONFLICT(skill_id) DO UPDATE SET "
                    "enabled = excluded.enabled, updated_at = excluded.updated_at",
                    (text, enabled, _now()))
        except sqlite3.Error as e:
            raise WorkshopError("storage_error",
                                "the state of the skill could not be saved: " + str(e), 500) from e
        builtin["enabled"] = bool(enabled)
    return builtin


def estimate_tokens(text: str) -> int:
    """The tokens a text costs, roughly: four characters per token.

    It is an estimate and not a count of a tokenizer: the app has no
    tokenizer of the model in here, and the doctor only has to say "this
    one is heavy" and "this one is not". A text that is empty still costs
    something (the name of the skill is always there), so the answer is
    never zero.
    """
    return max(1, (len(text or "") + 3) // CHARS_PER_TOKEN)


def skill_text(skill: dict[str, Any]) -> str:
    """The text of a skill that reaches the context window of the agent.

    It is the name (the agent reads it to know what the skill is), the
    description (it is what the model picks the skill by) and the
    instructions (what the skill tells the agent to do). The three are
    added one after the other: the estimate is of the characters, and a
    separator would be a character nobody wrote.
    """
    return (str(skill.get("name") or "")
            + str(skill.get("description") or "")
            + str(skill.get("instructions") or ""))


def diagnose_skills(warn_tokens: int = DEFAULT_WARN_TOKENS) -> dict[str, Any]:
    """The Skill Doctor: the token budget and the health of the workshop.

    Every skill of the workshop is looked at — the built-in ones and the
    custom ones, the ones that are on and the ones that are off — and
    three things are said about each of them:

    * ``heavy``: the skill costs more than ``warn_tokens`` tokens, so it
      eats the context window of the agent;
    * ``empty_instructions``: the skill has no text to follow (a skill
      that says nothing teaches nothing);
    * ``duplicate_name``: two skills share the same name (without regard
      to the case), so the agent cannot tell which one it is using.

    The answer always has the same shape::

        total_skills, enabled_skills, enabled_tokens, total_tokens,
        warn_tokens, warning_count, warnings, skills

    ``warning_count`` is the number of skills with at least one issue
    (``warnings`` holds one entry per such skill) and ``skills`` holds
    every skill with its estimate and its issues, the heaviest first.

    Nothing here touches the network and nothing can crash the caller:
    a skill that is not text is read as an empty text.
    """
    try:
        limit = int(warn_tokens)
    except (TypeError, ValueError):
        limit = DEFAULT_WARN_TOKENS
    if limit <= 0:
        limit = DEFAULT_WARN_TOKENS
    try:
        rows = list_skills()
    except Exception:
        # The storage is not answering: the doctor says so with an empty
        # report instead of taking the server down.
        rows = []

    # The names that are said twice (without regard to the case): every
    # skill of a repeated name is a duplicate.
    seen: dict[str, int] = {}
    for skill in rows:
        key = str(skill.get("name") or "").strip().lower()
        if key:
            seen[key] = seen.get(key, 0) + 1

    out: list[dict[str, Any]] = []
    for skill in rows:
        name = str(skill.get("name") or "")
        instructions = str(skill.get("instructions") or "")
        tokens = estimate_tokens(skill_text(skill))
        issues: list[str] = []
        if tokens > limit:
            issues.append("heavy")
        if not instructions.strip():
            issues.append("empty_instructions")
        if seen.get(name.strip().lower(), 0) > 1:
            issues.append("duplicate_name")
        out.append({
            "id": skill.get("id"),
            "slug": skill.get("slug"),
            "name": name,
            "enabled": bool(skill.get("enabled")),
            "built_in": bool(skill.get("built_in")),
            "est_tokens": tokens,
            "issues": issues,
        })

    out.sort(key=lambda row: (-int(row["est_tokens"]), str(row["name"]).lower()))
    warnings = [row for row in out if row["issues"]]
    enabled = [row for row in out if row["enabled"]]
    return {
        "total_skills": len(out),
        "enabled_skills": len(enabled),
        "enabled_tokens": sum(int(row["est_tokens"]) for row in enabled),
        "total_tokens": sum(int(row["est_tokens"]) for row in out),
        "warn_tokens": limit,
        "warning_count": len(warnings),
        "warnings": warnings,
        "skills": out,
    }


def delete_skill(skill_id: str) -> dict[str, Any]:
    """Delete a custom skill. A built-in one is refused (409)."""
    text = (skill_id or "").strip()
    if not text:
        raise WorkshopError("not_found", "no such skill", 404)
    try:
        with db.db() as conn:
            row = _select_custom(conn, text)
            if row is None:
                for skill in builtin_skills():
                    if str(skill["id"]) == text:
                        raise WorkshopError("built_in", "a built-in skill cannot be deleted", 409)
                raise WorkshopError("not_found", "no such skill", 404)
            skill = _row_to_skill(row)
            conn.execute("DELETE FROM skill_workshop_skills WHERE id = ?", (int(row["id"]),))
    except sqlite3.Error as e:
        raise WorkshopError("storage_error",
                            "the skill could not be retired: " + str(e), 500) from e
    return skill


# ── The portable skill: SKILL.md (task #293) ───────────────────────────────
#
# A skill of the workshop can leave the app: it is written as a standard
# ``SKILL.md`` — YAML frontmatter (``name`` and ``description``) and the
# instructions below it — the shape Claude Code, OpenClaw 2.0, Hermes and
# Antigravity all read. And it can come back: a ``SKILL.md`` that somebody
# else wrote is read here and becomes a skill of the workshop.
#
# Nothing of this touches the network and nothing of it executes a skill:
# a skill is text, and it is read as text.

# The fence of the frontmatter: three dashes, the fields, three dashes.
FRONTMATTER_FENCE = "---"
# How long the whole file may be: the name, the description and the
# instructions, plus the fence and the empty lines between them.
MAX_MARKDOWN = MAX_NAME + MAX_DESCRIPTION + MAX_INSTRUCTIONS + 4096
# The escapes of a value between double quotes.
_ESCAPES = {"\\": "\\", '"': '"', "n": "\n", "t": "\t", "r": "\r"}


def _yaml_escape(text: str) -> str:
    """A text between double quotes: the quote and the backslash are
    escaped, and the line breaks are written as the letters YAML reads."""
    out: list[str] = []
    for char in text:
        if char == "\\":
            out.append("\\\\")
        elif char == '"':
            out.append('\\"')
        elif char == "\n":
            out.append("\\n")
        elif char == "\r":
            out.append("\\r")
        elif char == "\t":
            out.append("\\t")
        else:
            out.append(char)
    return "".join(out)


def _yaml_scalar(value: str) -> str:
    """A value of the frontmatter, as the frontmatter writes it.

    A value that is plain (a name, a sentence) is written as it is. A value
    that YAML would read as something else (it holds a colon, it starts
    with a dash, it is empty) is written between double quotes, so the
    file that is written is the file that is read back.
    """
    text = str(value or "")
    if text == "":
        return '""'
    if text != text.strip() or any(ch in text for ch in ":#\n\r\t\"'\\"):
        return '"' + _yaml_escape(text) + '"'
    return text


def _split_frontmatter(text: str) -> tuple[list[str], str]:
    """The lines of the frontmatter and the body of a ``SKILL.md``.

    The frontmatter opens on the first line with three dashes and closes
    with the next three dashes. A file that does not open it (or that
    opens it and never closes it) is a file without frontmatter: all of
    it is the body, and the name is looked for in the body.
    """
    lines = text.split("\n")
    if not lines or lines[0].strip() != FRONTMATTER_FENCE:
        return [], text
    for index in range(1, len(lines)):
        if lines[index].strip() == FRONTMATTER_FENCE:
            return lines[1:index], "\n".join(lines[index + 1:])
    return [], text


def _unescape_quoted(text: str) -> str:
    """The text between double quotes, with its escapes read."""
    out: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text):
            out.append(_ESCAPES.get(text[index + 1], text[index + 1]))
            index += 2
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _frontmatter_value(raw: str) -> str:
    """The value of a field of the frontmatter: quoted or plain, on one line.

    Only single-line values are read, and they are read by hand: the file
    is text the owner wrote, and it is not run as a program. A value that
    is not quoted stops at a comment (`` #``), the way YAML does.
    """
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        inner = value[1:-1]
        if value[0] == '"':
            return _unescape_quoted(inner)
        return inner.replace("''", "'")
    if " #" in value:
        value = value.split(" #", 1)[0].strip()
    return value


def _heading_name(body: str) -> tuple[str, str]:
    """The name of a skill without frontmatter, and the body without it.

    A file that opens with a heading (``# Deploy checklist``) is a skill
    whose name is that heading. A file without a heading has no name: the
    caller says so with a clean 400.
    """
    lines = body.split("\n")
    index = 0
    while index < len(lines) and not lines[index].strip():
        index += 1
    if index >= len(lines):
        return "", body
    heading = lines[index].strip()
    if not heading.startswith("#"):
        return "", body
    name = heading.lstrip("#").strip()
    return name, "\n".join(lines[index + 1:])


def _builtin_instructions(skill: dict[str, Any]) -> str:
    """The whole text of a built-in skill, read from the pack it ships in.

    The list of the workshop cuts the text of the built-in skills (they
    are shown, never edited), but an export carries the whole skill: a
    file with half of a procedure is worse than no file at all.
    """
    skill_id = str(skill.get("id") or "")
    try:
        discovered = packs.discover_packs()
    except Exception:
        return ""
    for pack in discovered:
        prefix = BUILTIN_PREFIX + str(pack.get("id") or "") + "-"
        if not skill_id.startswith(prefix):
            continue
        name = skill_id[len(prefix):]
        for entry in pack.get("skills") or []:
            if str(entry.get("name") or "") == name:
                return _instructions_of(entry.get("path"), MAX_INSTRUCTIONS)
    return ""


def export_skill_markdown(skill_id: str) -> dict[str, Any]:
    """One skill of the workshop, as a standard ``SKILL.md``.

    The answer carries the skill itself, the name of the file it is
    written to (``<slug>-SKILL.md``) and the text of the file::

        ---
        name: Deploy checklist
        description: How a deploy goes
        ---

        1. read the diff
        2. deploy

    A custom skill (its number or its slug) and a built-in one (its
    ``builtin-...`` id) are both written: a built-in skill is read whole
    from the pack it ships in.

    A skill that is not there is a ``WorkshopError`` of 404: there is
    nothing to export.
    """
    skill = get_skill(str(skill_id or "").strip())
    name = str(skill.get("name") or "").strip()
    if not name:
        raise WorkshopError("bad_request", "the skill has no name", 400)
    description = str(skill.get("description") or "").strip()
    instructions = str(skill.get("instructions") or "").strip()
    if skill.get("built_in"):
        instructions = _builtin_instructions(skill) or instructions
    front = [FRONTMATTER_FENCE,
             "name: " + _yaml_scalar(name),
             "description: " + _yaml_scalar(description),
             FRONTMATTER_FENCE]
    markdown = "\n".join(front) + "\n\n" + instructions + "\n"
    if skill.get("built_in"):
        base = slugify(name)
    else:
        base = str(skill.get("slug") or "").strip() or slugify(name)
    return {"skill": skill, "filename": base + "-SKILL.md", "markdown": markdown}


def parse_skill_markdown(markdown: str) -> dict[str, str]:
    """The fields of a ``SKILL.md``: its name, its description and its text.

    The frontmatter is read by hand — a ``name:`` and an optional
    ``description:``, quoted or plain, one line each — and the body is
    the instructions. A file without frontmatter is read the other way
    round: a heading at the top is the name, and the rest is the
    instructions.

    Everything that is not a skill is refused here with a clean 400: a
    text that is not a text, an empty file, a file without a name, a file
    without instructions and a file that is too long. Never a 500.
    """
    if not isinstance(markdown, str):
        raise WorkshopError("bad_request", "the SKILL.md must be text", 400)
    text = markdown.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise WorkshopError("bad_request", "the SKILL.md is empty", 400)
    if len(text) > MAX_MARKDOWN:
        raise WorkshopError("bad_request",
                            "the SKILL.md is too long (max " + str(MAX_MARKDOWN) + ")", 400)
    fields, body = _split_frontmatter(text)
    name = ""
    description = ""
    if fields:
        for line in fields:
            key, sep, raw = line.partition(":")
            if not sep:
                continue
            key = key.strip().lower()
            if key not in ("name", "description"):
                continue
            value = _frontmatter_value(raw)
            if key == "name" and not name:
                name = value
            elif key == "description" and not description:
                description = value
    else:
        name, body = _heading_name(body)
    instructions = body.strip()
    name = name.strip()
    description = description.strip()
    if not name:
        raise WorkshopError("bad_request", "the SKILL.md has no name", 400)
    if not instructions:
        raise WorkshopError("bad_request", "the SKILL.md has no instructions", 400)
    if len(name) > MAX_NAME:
        raise WorkshopError("bad_request",
                            "the name is too long (max " + str(MAX_NAME) + ")", 400)
    if len(description) > MAX_DESCRIPTION:
        raise WorkshopError("bad_request",
                            "the description is too long (max " + str(MAX_DESCRIPTION) + ")", 400)
    if len(instructions) > MAX_INSTRUCTIONS:
        raise WorkshopError("bad_request",
                            "the instructions are too long (max " + str(MAX_INSTRUCTIONS) + ")", 400)
    return {"name": name, "description": description, "instructions": instructions}


def import_skill_markdown(markdown: str, *, enabled: bool = True) -> dict[str, Any]:
    """A ``SKILL.md`` that came from somewhere else, as a skill of the workshop.

    The file is read (the frontmatter, the name, the description and the
    instructions) and a new custom skill is written with it. The skill
    starts switched on, unless the caller says otherwise.

    A file that is not a skill is refused with a clean 400, and never
    with a 500 of the server.

    The answer is the skill itself — and, under ``skill``, the same
    skill: the callers that expect the row of a skill and the ones that
    expect a wrapper around it both find what they came for.
    """
    fields = parse_skill_markdown(markdown)
    skill = create_skill(name=fields["name"], description=fields["description"],
                         instructions=fields["instructions"], enabled=enabled)
    out = dict(skill)
    out["skill"] = skill
    return out

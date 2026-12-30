"""The manager of the saved memories (task #299).

The brain already had a key/value memory (``brain_memory``): the preferences
the owner wrote down. This module turns that store into a manager:

* every memory carries a **category** (``preference``, ``fact``, ``rule``,
  ``goal``, ``context``) and a **pinned** flag;
* the pinned memories are the ones the owner always wants in the prompt of
  the brain and of the team chat: ``pinned_context_block()`` writes them as
  a compact, deterministic block of the system prompt;
* everything the owner writes goes through a strict validation: a key that
  is empty or too long, a value that is empty or too long, a category that
  is not one of the five, a pinned flag that is not a yes or a no — all of
  them are refused with a clean error, never with a crash.

The old chain (``db.memory_list()``, ``db.memory_set()``) keeps working: the
manager reads and writes the same table.
"""
from __future__ import annotations

import logging
import re
import sqlite3
import time
import unicodedata
from typing import Any

log = logging.getLogger("conductloop.brain_memories")

# The categories a saved memory can carry. The order is the order the pills
# of the manager of /brain show them in.
CATEGORIES: tuple[str, ...] = ("preference", "fact", "rule", "goal", "context")

# The category a memory gets when the owner does not choose one.
DEFAULT_CATEGORY = "fact"

# How long a key and a value may be. A key is a name ("db", "tone"), a value
# is a sentence or two.
MAX_KEY = 120
MAX_VALUE = 4000

# How many characters the pinned block of the prompt may take. A prompt that
# grows without a bound is a prompt that costs money and says less.
MAX_BLOCK_CHARS = 2400

# How long the readable part of a derived key may be: the name of a memory
# is a name, not a sentence.
MAX_KEY_BASE = 60

# The name a derived key gets when the text has no word in it at all.
FALLBACK_KEY_BASE = "memory"


class MemoryValidationError(ValueError):
    """The memory the owner sent cannot be stored (a bad key, a bad value).

    The routes turn it into a 400 with the reason; the module never raises
    it at the owner.
    """


class MemoryNotFound(LookupError):
    """There is no memory with that key."""


# ---- the validation --------------------------------------------------------

def _clean_text(value: Any, what: str, limit: int) -> str:
    """A text the owner sent: a string, trimmed, not empty, not too long."""
    if not isinstance(value, str):
        raise MemoryValidationError(what + " must be a string")
    text = value.strip()
    if not text:
        raise MemoryValidationError(what + " is required")
    if len(text) > limit:
        raise MemoryValidationError(what + " must be at most " + str(limit) + " characters")
    return text


def _clean_key(value: Any) -> str:
    """The key of a memory: 1..120 characters."""
    return _clean_text(value, "key", MAX_KEY)


def _clean_value(value: Any) -> str:
    """The value of a memory: 1..4000 characters."""
    return _clean_text(value, "value", MAX_VALUE)


def _clean_category(value: Any) -> str:
    """The category of a memory: one of the five."""
    if not isinstance(value, str):
        raise MemoryValidationError("category must be a string")
    category = value.strip().lower()
    if not category:
        raise MemoryValidationError("category is required")
    if category not in CATEGORIES:
        raise MemoryValidationError(
            "category must be one of " + ", ".join(CATEGORIES))
    return category


def _clean_pinned(value: Any) -> bool:
    """The pinned flag: a yes or a no (a number is not a yes or a no)."""
    if isinstance(value, bool):
        return value
    raise MemoryValidationError("pinned must be true or false")


# ---- the name of a memory --------------------------------------------------
#
# The owner does not have to write a key to save a memory: the name of a
# memory can be read out of the text itself (the "Remember" of the chat
# does exactly that). The name it reads is:
#
#   * a readable slug of the first durable fact of the text when the
#     extractor finds one ("the-db-is-postgresql"), of the first clause of
#     the text otherwise;
#   * plus a short, stable hash of the whole text, so two different
#     messages never land on the same memory, and the same message always
#     lands on the same one (clicking "Remember" twice updates a memory
#     instead of making a second one).

def _normalized(text: str) -> str:
    """A text ready to become a name: no accents, no extra spaces."""
    s = unicodedata.normalize("NFD", str(text or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", s).strip().lower()


def _slug(text: str, limit: int = MAX_KEY_BASE) -> str:
    """A readable name for a text: its words, in lowercase, joined by dashes."""
    s = re.sub(r"[^a-z0-9]+", "-", _normalized(text)).strip("-")
    s = re.sub(r"-{2,}", "-", s)
    if len(s) > limit:
        s = s[:limit].rstrip("-")
    return s


def _chunks(text: str) -> list[str]:
    """The sentences of a text: the parts a fact can hide in.

    The split is the one of ``memory_ai.propose_from_text``: a sentence
    ends at a full stop (and what follows it), and a line ends at a line
    break.
    """
    return re.split(r"(?<=[.!?])\s+|\n+", str(text or ""))


def _first_clause(text: str) -> str:
    """The first sentence of a text: the part that names it best."""
    for chunk in _chunks(text):
        chunk = chunk.strip(" -*\t")
        if chunk:
            return chunk[:120]
    return ""


def _first_fact(text: str) -> str:
    """The first durable fact of a text, when the extractor finds one.

    The extractor is the one of ``memory_ai``: it knows the cues of a fact
    in English and in Spanish. A text it cannot read (an old database, a
    broken module) simply has no fact.
    """
    try:
        from . import memory_ai
        proposals = memory_ai.propose_from_text(text)
    except Exception:
        log.debug("the facts of the text could not be read", exc_info=True)
        return ""
    return proposals[0] if proposals else ""


def _hash_of(text: str) -> str:
    """A short, stable hash of a text (FNV-1a): the suffix of a derived key.

    The same eight characters in Python and in the browser: the chat names
    a memory the way the server names it.
    """
    h = 0x811C9DC5
    for byte in _normalized(text).encode("utf-8"):
        h ^= byte
        h = (h * 0x01000193) & 0xFFFFFFFF
    return format(h, "08x")


def derive_key(text: str) -> str:
    """The key of a memory read out of the text of a message.

    It never grows past the limit of a key, and it is never empty: a
    message with no word in it still gets a name.
    """
    base = _slug(_first_fact(text) or _first_clause(text)) or FALLBACK_KEY_BASE
    return (base + "-" + _hash_of(text))[:MAX_KEY]


# ---- the store --------------------------------------------------------------

def _table_columns(conn: sqlite3.Connection) -> set[str]:
    """The columns of the table of the memories (empty when it is not there)."""
    try:
        return {str(row[1]) for row in conn.execute("PRAGMA table_info(brain_memory)")}
    except sqlite3.Error:
        return set()


def _has_the_new_columns(conn: sqlite3.Connection) -> bool:
    """Does the table already carry ``pinned`` and ``category``?

    A database whose migration has not run yet (an old file, or one that was
    opened offline) still answers: the manager reads it as it is, with every
    memory unpinned and of the default category.
    """
    columns = _table_columns(conn)
    return "pinned" in columns and "category" in columns


def _memory_of(row: sqlite3.Row, *, has_new: bool) -> dict:
    """A row of the table, as the memory the manager answers with."""
    memory = {
        "key": str(row["key"]),
        "value": str(row["value"]),
        "updated_at": int(row["updated_at"] or 0),
        "pinned": False,
        "category": DEFAULT_CATEGORY,
    }
    if has_new:
        memory["pinned"] = bool(int(row["pinned"] or 0))
        category = str(row["category"] or DEFAULT_CATEGORY).strip().lower()
        memory["category"] = category if category in CATEGORIES else DEFAULT_CATEGORY
    return memory


def _rows_of(conn: sqlite3.Connection, where: list[str], params: list[Any]) -> list[dict]:
    """The memories of the table that match the filter, in the order of the
    manager: the pinned ones first, then the ones touched last."""
    has_new = _has_the_new_columns(conn)
    if has_new:
        sql = ("SELECT key, value, updated_at, pinned, category FROM brain_memory")
    else:
        sql = "SELECT key, value, updated_at FROM brain_memory"
    if where:
        sql += " WHERE " + " AND ".join(where)
    if has_new:
        sql += " ORDER BY pinned DESC, updated_at DESC, key ASC"
    else:
        sql += " ORDER BY updated_at DESC, key ASC"
    rows = conn.execute(sql, params).fetchall()
    return [_memory_of(row, has_new=has_new) for row in rows]


def _one_of(conn: sqlite3.Connection, key: str) -> dict | None:
    """The memory of that key, or None when there is none."""
    rows = _rows_of(conn, ["key = ?"], [key])
    return rows[0] if rows else None


def _ensure_table(conn: sqlite3.Connection) -> None:
    """The table of the memories, created when it is not there.

    The schema of the app creates it, and the migration of the task adds the
    two columns to it. This is the third line of defence: a database that
    was never initialised still answers a write instead of failing.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS brain_memory ("
        "  key TEXT PRIMARY KEY,"
        "  value TEXT NOT NULL,"
        "  updated_at INTEGER NOT NULL,"
        "  pinned INTEGER NOT NULL DEFAULT 0,"
        "  category TEXT NOT NULL DEFAULT 'fact')")


def list_memories(*, q: str = "", category: str = "",
                  pinned_only: bool = False) -> dict:
    """Every saved memory, and a summary of them.

    ``q`` filters on the key and on the value (a plain "contains", in
    either case). ``category`` keeps only the memories of that category and
    ``pinned_only`` keeps only the pinned ones.

    The answer is ``{"memories": [...], "summary": {...}}``: the summary
    counts the memories of the answer (the total, how many of them are
    pinned and how many of each category).
    """
    if category:
        category = _clean_category(category)
    if not isinstance(q, str):
        raise MemoryValidationError("q must be a string")
    needle = q.strip().lower()
    from . import db
    with db.db() as conn:
        if not _table_columns(conn):
            # No table yet (a database that was never initialised): the
            # manager answers with nothing instead of failing.
            memories: list[dict] = []
        else:
            has_new = _has_the_new_columns(conn)
            where: list[str] = []
            params: list[Any] = []
            if has_new:
                if category:
                    where.append("LOWER(category) = ?")
                    params.append(category)
                if pinned_only:
                    where.append("pinned = 1")
            rows = _rows_of(conn, where, params)
            if needle:
                rows = [m for m in rows
                        if needle in m["key"].lower() or needle in m["value"].lower()]
            memories = rows
    by_category = {name: 0 for name in CATEGORIES}
    for memory in memories:
        by_category[memory["category"]] = by_category.get(memory["category"], 0) + 1
    return {
        "memories": memories,
        "summary": {
            "total": len(memories),
            "pinned": sum(1 for m in memories if m["pinned"]),
            "by_category": by_category,
        },
    }


def upsert_memory(key: str, value: str, *, category: str = DEFAULT_CATEGORY,
                  pinned: bool | None = None) -> dict:
    """Save a memory (or save it again, with a new value).

    The pinned flag is only changed when the owner says so: saving the value
    of a pinned memory again does not unpin it.
    """
    key = _clean_key(key)
    value = _clean_value(value)
    category = _clean_category(category)
    if pinned is not None:
        pinned = _clean_pinned(pinned)
    from . import db
    now = int(time.time())
    with db.db() as conn:
        _ensure_table(conn)
        current = _one_of(conn, key)
        was_pinned = bool(current["pinned"]) if current else False
        is_pinned = was_pinned if pinned is None else bool(pinned)
        has_new = _has_the_new_columns(conn)
        if has_new:
            conn.execute(
                "INSERT INTO brain_memory (key, value, updated_at, pinned, category) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                "updated_at = excluded.updated_at, pinned = excluded.pinned, "
                "category = excluded.category",
                (key, value, now, 1 if is_pinned else 0, category))
        else:
            conn.execute(
                "INSERT INTO brain_memory (key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                "updated_at = excluded.updated_at",
                (key, value, now))
        memory = _one_of(conn, key) or {
            "key": key, "value": value, "updated_at": now,
            "pinned": is_pinned, "category": category}
    return memory


def update_memory(key: str, *, value: str | None = None,
                  category: str | None = None,
                  pinned: bool | None = None) -> dict:
    """Change one memory and leave the rest of it alone.

    Only the fields the owner sends are changed. A memory that is not there
    is a ``MemoryNotFound`` (the route answers a 404).
    """
    key = _clean_key(key)
    if value is not None:
        value = _clean_value(value)
    if category is not None:
        category = _clean_category(category)
    if pinned is not None:
        pinned = _clean_pinned(pinned)
    from . import db
    with db.db() as conn:
        _ensure_table(conn)
        current = _one_of(conn, key)
        if not current:
            raise MemoryNotFound(key)
        has_new = _has_the_new_columns(conn)
        if not has_new:
            # A database whose migration has not run yet: only the value can
            # be changed (the pinned flag and the category are not there).
            if value is not None:
                conn.execute(
                    "UPDATE brain_memory SET value = ?, updated_at = ? WHERE key = ?",
                    (value, int(time.time()), key))
            return _one_of(conn, key) or current
        new_value = current["value"] if value is None else value
        new_category = current["category"] if category is None else category
        new_pinned = bool(current["pinned"]) if pinned is None else bool(pinned)
        conn.execute(
            "UPDATE brain_memory SET value = ?, category = ?, pinned = ?, "
            "updated_at = ? WHERE key = ?",
            (new_value, new_category, 1 if new_pinned else 0,
             int(time.time()), key))
        memory = _one_of(conn, key) or current
    return memory


def forget_memory(key: str) -> bool:
    """Forget a memory: it is gone, and so is its embedding.

    ``False`` when there was no memory with that key (the route answers a
    404).
    """
    key = _clean_key(key)
    from . import db
    with db.db() as conn:
        _ensure_table(conn)
        cur = conn.execute("DELETE FROM brain_memory WHERE key = ?", (key,))
        deleted = bool(cur.rowcount)
        # The cached embedding of a memory that is gone is noise: it would
        # be embedded again and again for a memory that no longer exists.
        try:
            conn.execute("DELETE FROM memory_embeddings WHERE key = ?", (key,))
        except sqlite3.Error:
            pass    # the table of the embeddings may not be there yet
    return deleted


def _pinned_rows() -> list[dict]:
    """The pinned memories, in a deterministic order (by key)."""
    from . import db
    with db.db() as conn:
        if not _table_columns(conn):
            return []
        if not _has_the_new_columns(conn):
            return []
        rows = _rows_of(conn, ["pinned = 1"], [])
    return sorted(rows, key=lambda m: m["key"])


def _one_line(text: str) -> str:
    """A text in one line: a memory with a line break in it would break the
    block of the prompt."""
    return " ".join(str(text).split())


def _cut(text: str, room: int) -> str:
    """The text, cut to the room it has."""
    if room <= 0:
        return ""
    return text[:room]


def pinned_context_block(*, max_chars: int = MAX_BLOCK_CHARS) -> str:
    """The pinned memories, as a block of the system prompt.

    The block is empty when no memory is pinned (there is nothing to say),
    and it never grows past ``max_chars``: a prompt that grows without a
    bound is a prompt that costs money and says less.

    It never raises: a database that cannot be read (an offline machine, a
    file that is not there yet) answers with an empty block instead of
    losing the turn.
    """
    try:
        limit = int(max_chars)
    except (TypeError, ValueError):
        limit = MAX_BLOCK_CHARS
    if limit <= 0:
        return ""
    try:
        rows = _pinned_rows()
    except Exception:
        log.debug("the pinned memories could not be read", exc_info=True)
        return ""
    if not rows:
        return ""
    header = ("## Pinned Owner Memories\n"
              "These are the memories the owner pinned: they are always true "
              "and always apply.")
    lines: list[str] = []
    used = len(header)
    for memory in rows:
        line = "- " + _one_line(memory["key"]) + ": " + _one_line(memory["value"])
        if used + len(line) + 1 > limit:
            break
        lines.append(line)
        used += len(line) + 1
    if not lines:
        # Not even one line fits: the first memory is cut short, but the
        # block still says that a memory is pinned.
        room = limit - len(header) - 1
        if room <= 4:
            return _cut(header, limit).rstrip()
        first = "- " + _one_line(rows[0]["key"]) + ": " + _one_line(rows[0]["value"])
        lines.append(_cut(first, room - 3).rstrip() + "...")
    return header + "\n" + "\n".join(lines)


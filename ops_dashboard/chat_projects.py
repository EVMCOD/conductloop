"""Which project a chat belongs to.

The sidebar groups the conversations by project, so a person with many of them
finds them by topic and not by date. Nobody is asked: the project is read from
the ones the app already knows — the registry (``projects.local.json``), the
repositories marked for code sessions — and from what the thread says: its
title and its first messages.

Text in, text out: no model, no network.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import db, projects

# The group of the chats that talk about no project in particular.
GENERAL = "general"

# A word has to be long enough to be a word of its own: a project called "ai"
# would otherwise swallow every chat that says "ai" in passing.
MIN_WORD = 3


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").strip().lower()).strip("-")


def _marked_repos() -> list[dict]:
    """The repositories marked for code sessions: their path and their project."""
    try:
        with db.db() as conn:
            rows = conn.execute(
                "SELECT repo_path, project_key FROM session_repos WHERE enabled = 1").fetchall()
    except Exception:
        return []          # an old database without the table: no repos, no groups
    return [dict(r) for r in rows]


def _words() -> list[tuple[str, str]]:
    """(word, group key): every word of the app that means a project."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(word: str, key: str) -> None:
        w = str(word or "").strip().lower()
        if len(w) < MIN_WORD or w in seen or not key:
            return
        seen.add(w)
        out.append((w, key))

    for p in projects.PROJECTS:
        add(p.key, p.key)
        add(p.name, p.key)
        for alias in p.aliases or []:
            add(alias, p.key)
    for repo in _marked_repos():
        name = Path(str(repo.get("repo_path") or "")).name
        key = str(repo.get("project_key") or "").strip() or _slug(name)
        add(name, key)
        add(key, key)
    # The longest word wins: "conduct loop" before "conduct".
    out.sort(key=lambda pair: -len(pair[0]))
    return out


def _says(text: str, word: str) -> bool:
    """Whether the text says the word as a word of its own."""
    pattern = r"(?<![\w-])" + re.escape(word) + r"(?![\w-])"
    return re.search(pattern, text, re.I) is not None


def classify(text: str) -> str:
    """The project a text talks about, or ``general``."""
    if not text or not str(text).strip():
        return GENERAL
    body = str(text)
    for word, key in _words():
        if _says(body, word):
            return key
    return GENERAL


def classify_thread(title: str, messages: list[str]) -> str:
    """The project of a thread: its title first, then its first messages."""
    key = classify(title or "")
    if key != GENERAL:
        return key
    for message in messages or []:
        key = classify(message or "")
        if key != GENERAL:
            return key
    return GENERAL


def group_name(key: str) -> str:
    """The name of a group, for the header of the sidebar."""
    if not key or key == GENERAL:
        return ""
    for p in projects.PROJECTS:
        if p.key == key:
            return p.name
    return key


def known_groups() -> list[dict]:
    """The groups the app knows: the projects, and the marked repositories."""
    out: list[dict] = []
    seen: set[str] = set()
    for p in projects.PROJECTS:
        if p.key in seen:
            continue
        seen.add(p.key)
        out.append(dict(key=p.key, name=p.name))
    for repo in _marked_repos():
        name = Path(str(repo.get("repo_path") or "")).name
        key = str(repo.get("project_key") or "").strip() or _slug(name)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(dict(key=key, name=group_name(key) or key))
    return out

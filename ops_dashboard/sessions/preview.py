"""The preview of a task: what it would touch, what it would cost (task #307).

Before a task is queued, the owner can ask what it would do: which files it
would touch (do they exist, does another session hold them, does the policy
forbid them), what it would cost at most, and what it would have to pass.

It is the "behavior preview" the field points at as P2 and that only Dust
answers with the preview of its configuration: **the action is shown before
it is allowed to happen**. Here the preview is real, not a simulation: the
files are the files of the repository, the claims are the claims in flight,
the policy is the policy that will be applied and the cap is the cap of the
day.

What it does not do: it does not promise what the agent will do. An agent
writes what it decides to write. The preview answers what the task *names*
and what the product would *allow* — the honest half of the question.
"""
from __future__ import annotations

import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .. import privacy
from . import limits, paths

# The words of the task that are looked for in the files it names. Four
# letters is the floor: a shorter word is in every sentence.
MIN_WORD = 4

# How many words of the task are looked for.
MAX_WORDS = 8

# How many lines of a file the preview names.
MAX_MATCHES = 5

# A file bigger than this is not read (the preview is a reading, not a copy).
MAX_BYTES = 1_000_000

# How long a line of a match may be.
MAX_LINE = 160

# The gates every session of the loop has to pass, in the order they come.
GATES = ("the gate of the branch (the dry-merge against the base)",
         "the evals of the repository, if it has them",
         "the cap of the day",
         "the review of the person")


def _words(text: str) -> list[str]:
    """The words of a task that are worth looking for in a file."""
    seen: list[str] = []
    for raw in re.split(r"[^A-Za-z0-9_]+", str(text or "")):
        word = raw.strip().lower()
        if len(word) < MIN_WORD or word in seen:
            continue
        seen.append(word)
        if len(seen) >= MAX_WORDS:
            break
    return seen


def _matches(path: Path, words: list[str]) -> list[dict[str, Any]]:
    """The lines of a file that mention the words of the task.

    The line that mentions the most words of the task comes first: the
    docstring of a file mentions "code" and "session" in every line of its
    first paragraph, and the line that really matters is the one that names
    the thing the task is about.
    """
    try:
        if path.stat().st_size > MAX_BYTES:
            return []
        text = path.read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return []
    scored: list[tuple[int, int, int]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        low = line.lower()
        hits = sum(1 for word in words if word in low)
        if hits:
            scored.append((-hits, number, hits))
    scored.sort()
    out: list[dict[str, Any]] = []
    for _negative, number, hits in scored[:MAX_MATCHES]:
        line = text.splitlines()[number - 1]
        out.append({"line": number, "hits": hits,
                    "text": privacy.shorten(privacy.scrub(line.strip()), MAX_LINE)})
    return out


def _inside(repo: Path, relative: str) -> Path | None:
    """The file of the repository a path names, or None when it is outside."""
    try:
        candidate = (repo / relative).resolve()
        root = repo.resolve()
    except (OSError, ValueError):
        return None
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def _protected(protected: list[str], relative: str) -> str:
    """The rule of the policy that forbids a path (empty when none does)."""
    for rule in protected or []:
        try:
            if paths.covers(str(rule), relative):
                return str(rule)
        except Exception:
            continue
    return ""


def _conflict(claims: list[dict[str, Any]], relative: str, own_session: int | None) -> dict[str, Any]:
    """Who holds a path right now, and whether that is a conflict."""
    for claim in claims:
        pattern = str(claim.get("pattern") or "")
        if not pattern:
            continue
        try:
            if not paths.covers(pattern, relative) and not paths.overlaps(pattern, relative):
                continue
        except Exception:
            continue
        raw_holder = claim.get("session_id")
        holder: int | None = None
        try:
            holder = int(raw_holder) if raw_holder is not None else None
        except (TypeError, ValueError):
            holder = None
        return {"claimed_by": holder,
                "conflict": bool(holder is not None and holder != own_session)}
    return {"claimed_by": None, "conflict": False}


def preview(store: Any, *, title: str = "", prompt: str = "", path_list: Iterable[str] = (),
            repo_path: str | None = None, session: dict[str, Any] | None = None) -> dict[str, Any]:
    """What a task would touch and what it would cost, before it is queued.

    It never raises: a repository that cannot be read is a note in the
    answer, not a failure of the page.
    """
    out: dict[str, Any] = {"paths": [], "cost": {}, "policy": {}, "gates": list(GATES), "notes": []}
    try:
        from .. import loop_budget, safety_policy
    except Exception:
        return out
    # The cost: the cap of the day and what is left of it.
    try:
        budget = loop_budget.state()
        out["cost"] = {
            "cap_cents": budget.get("cap_cents"),
            "left_cents": budget.get("left_cents"),
            "spent_cents": budget.get("spent_cents"),
            "currency": limits.BUDGET_CURRENCY,
            "session_cents": (session or {}).get("budget_cost_cents"),
        }
    except Exception:
        out["cost"] = {"currency": limits.BUDGET_CURRENCY}
    # The policy: the seven flags and the paths nobody may touch.
    try:
        policy = safety_policy.get_policy()
        rules = safety_policy.get_block_rules()
        out["policy"] = {
            "preset": policy.get("preset"),
            "flags": dict(policy.get("flags") or {}),
            "protected_paths": list(rules.get("protected_paths") or []),
        }
    except Exception:
        out["policy"] = {}
        rules = {"protected_paths": []}
    protected = list((out["policy"] or {}).get("protected_paths") or [])
    # The claims of the repository that are alive right now.
    claims: list[dict[str, Any]] = []
    if repo_path:
        try:
            claims = store.active_claims(repo_path=repo_path)
        except Exception:
            claims = []
    own_session: int | None = None
    try:
        raw_id = (session or {}).get("id")
        own_session = int(raw_id) if raw_id is not None else None
    except (TypeError, ValueError):
        own_session = None
    words = _words(f"{title} {prompt}")
    repo = Path(repo_path).resolve() if repo_path else None
    for raw in path_list or ():
        relative = str(raw or "").strip()
        if not relative:
            continue
        item: dict[str, Any] = {"path": relative, "exists": False, "size": 0,
                                 "matches": [], "claimed_by": None, "conflict": False,
                                 "blocked": False, "why": ""}
        target = _inside(repo, relative) if repo else None
        if target is not None and target.is_file():
            item["exists"] = True
            try:
                item["size"] = target.stat().st_size
            except OSError:
                item["size"] = 0
            item["matches"] = _matches(target, words)
        rule = _protected(protected, relative)
        if rule:
            item["blocked"] = True
            item["why"] = f"the policy protects {rule}"
        holder = _conflict(claims, relative, own_session)
        item["claimed_by"] = holder["claimed_by"]
        item["conflict"] = holder["conflict"]
        if holder["conflict"]:
            item["why"] = (item["why"] + "; " if item["why"] else "") + \
                f"another session holds it (session #{holder['claimed_by']})"
        out["paths"].append(item)
    if not out["paths"]:
        out["notes"].append("the task names no path: the preview says nothing about the files")
    if repo_path and not os.path.isdir(repo_path):
        out["notes"].append(f"the repository {repo_path} is not there any more")
    return out

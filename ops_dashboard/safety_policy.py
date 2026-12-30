"""The safety policy of the agents: the tools they are allowed to use (#277).

OpenClaw 2.0 asks every agent for an **allowlist** of tools, and the
enterprise guardrails of a deployment put a fence around them: an agent
that may read the workspace may not write to it, an agent that may run a
command may not send an email. ConductLoop has the same tools and the same
need: the owner has to be able to say, in one click, *what the agents are
allowed to do here*.

This module is that fence. It holds:

* the **capabilities** — the seven flags the policy is made of, and the
  value each one has on a fresh install;
* the **presets** — the three 1-click profiles of the product
  (``strict_readonly``, ``balanced_builder``, ``autonomous_dev``);
* the **storage** — one row of the table ``safety_policy`` (migration 64),
  written by the owner and read by the app;
* the **custom block rules** — the fence of the owner: the files that are
  not the agents' to touch (``protected_paths``) and the commands that are
  not theirs to run (``blocked_commands``), the two short answers
  :func:`is_path_blocked` and :func:`is_command_blocked` (task #282).

The policy is written once and read everywhere: :func:`get_policy` is the
one door, and :func:`allows` is the short answer for the code that has to
know whether an agent may do something.

Every refusal of the module is a :class:`PolicyError`: it carries the
message and the code the route answers with (a 400), so a body that a
person wrote wrong is a clean answer and never a 500 of the server.
"""
from __future__ import annotations

import fnmatch
import json
import sqlite3
import time
from typing import Any

from . import db

# ── the capabilities ───────────────────────────────────────────────────────
#
# The tools an agent may use. The order is the order the page shows them
# in, and the defaults are the ones a fresh install starts with: the agents
# read, they write their own workspace and they run commands, but the
# world outside the machine (the browser that clicks, the email that
# leaves, the webhook that calls a third party) stays closed until the
# owner opens it.
CAPABILITIES: dict[str, bool] = {
    "read_files": True,
    "write_workspace": True,
    "run_shell": True,
    "browser_read": True,
    "browser_write": False,
    "send_email": False,
    "external_webhooks": False,
}

# ── the presets ───────────────────────────────────────────────────────────
#
# The three 1-click profiles. Each one is the whole set of the seven
# flags: a preset is not a set of changes over the current policy but the
# policy itself, so the answer of the app is always the same shape.
PRESETS: dict[str, dict[str, bool]] = {
    # The agents look, they do not touch: nothing is written, nothing is run.
    "strict_readonly": {
        "read_files": True,
        "write_workspace": False,
        "run_shell": False,
        "browser_read": True,
        "browser_write": False,
        "send_email": False,
        "external_webhooks": False,
    },
    # The default of the product: the agents read and write their own
    # workspace and run commands, but the world outside stays closed.
    "balanced_builder": {
        "read_files": True,
        "write_workspace": True,
        "run_shell": True,
        "browser_read": True,
        "browser_write": False,
        "send_email": False,
        "external_webhooks": False,
    },
    # The agents do everything: they write, they run, they browse, they
    # send and they call the webhooks of other services.
    "autonomous_dev": {
        "read_files": True,
        "write_workspace": True,
        "run_shell": True,
        "browser_read": True,
        "browser_write": True,
        "send_email": True,
        "external_webhooks": True,
    },
}

# The presets, in the order the page shows them.
PRESET_IDS: tuple[str, ...] = ("strict_readonly", "balanced_builder", "autonomous_dev")

# The preset of a fresh install: the same flags as CAPABILITIES.
DEFAULT_PRESET = "balanced_builder"

# The name of a policy that is not one of the presets (the owner moved one
# flag by hand). It is a name of its own, not a preset: applying it is
# refused like any other unknown preset.
CUSTOM = "custom"

# ── the custom block rules (task #282) ─────────────────────────────────────
#
# The allowlist says what the agents *may* do. The block rules say what
# they may **never** do, whatever the allowlist says (this is the idea of
# the block rules of Claude Code's autoMode): the files that are not
# theirs to touch and the commands that are not theirs to run.
#
# The two lists are written by the owner in /settings, one rule per line.
DEFAULT_PROTECTED_PATHS: list[str] = [".env", "*.env", "*.sqlite", "*.db"]
DEFAULT_BLOCKED_COMMANDS: list[str] = ["rm -rf /", "git push --force", "DROP TABLE"]

# The most rules of one list. A fence of a thousand rules is not a fence,
# it is a list nobody reads.
MAX_RULES = 100

# The most characters of one rule. A rule that long is not a rule, it is a
# paragraph pasted by mistake.
MAX_RULE_LENGTH = 200


class PolicyError(ValueError):
    """A policy the app cannot do. Carries the code and the status."""

    def __init__(self, message: str, code: str = "bad_request", status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status


def _now() -> int:
    return int(time.time())


# ── the shapes ─────────────────────────────────────────────────────────────

def default_policy() -> dict:
    """The policy of a fresh install: the defaults, and no date."""
    return {"preset": DEFAULT_PRESET, "flags": dict(CAPABILITIES), "updated_at": 0}


def preset_flags(preset_id: Any) -> dict:
    """The flags of a preset.

    A preset that does not exist is refused here (a 400 of the route): the
    app never invents a policy of its own for a name it does not know.
    """
    if not isinstance(preset_id, str) or preset_id not in PRESETS:
        raise PolicyError(f"unknown preset: {preset_id}", "unknown_preset")
    return dict(PRESETS[preset_id])


def match_preset(flags: dict) -> str:
    """The name of the preset the flags are, or ``custom``.

    A policy the owner moved by hand is not one of the presets any more:
    the app says so instead of pretending it is one.
    """
    for name in PRESET_IDS:
        if dict(PRESETS[name]) == dict(flags):
            return name
    return CUSTOM


# ── the storage ────────────────────────────────────────────────────────────

def ensure_schema(conn: sqlite3.Connection) -> None:
    """The table of the policy, if it is not there yet.

    The migration creates it; this is the belt to its braces, for a
    database that was made before the migration existed.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS safety_policy ("
        "  id INTEGER PRIMARY KEY CHECK (id = 1),"
        "  preset TEXT NOT NULL DEFAULT 'balanced_builder',"
        "  flags TEXT NOT NULL DEFAULT '{}',"
        "  updated_at INTEGER NOT NULL)")


def _clean_flags(raw: Any) -> dict:
    """The flags that are stored, with the defaults for the missing ones.

    A flag that was never written keeps its default, and a flag that was
    written with something that is not a boolean keeps its default too:
    the policy of the app is always the seven flags, never six.
    """
    flags = dict(CAPABILITIES)
    if isinstance(raw, dict):
        for name in CAPABILITIES:
            value = raw.get(name)
            if isinstance(value, bool):
                flags[name] = value
    return flags


def get_policy() -> dict:
    """The policy of the machine: the preset, the seven flags and the date.

    A policy that was never written answers with the defaults (that is the
    truth: nothing was chosen yet), and a database that cannot be read
    answers with the defaults too: the page opens instead of breaking.
    """
    try:
        with db.db() as conn:
            ensure_schema(conn)
            row = conn.execute(
                "SELECT preset, flags, updated_at FROM safety_policy WHERE id = 1"
            ).fetchone()
    except sqlite3.Error:
        return default_policy()
    if row is None:
        return default_policy()
    try:
        stored = json.loads(row["flags"] or "{}")
    except (TypeError, ValueError):
        stored = {}
    flags = _clean_flags(stored)
    preset = str(row["preset"] or DEFAULT_PRESET)
    if preset not in PRESETS:
        preset = match_preset(flags)
    return {"preset": preset, "flags": flags, "updated_at": int(row["updated_at"] or 0)}


def _write(preset: str, flags: dict) -> int:
    """Write the policy of the machine. One row: the policy is one thing."""
    now = _now()
    with db.db() as conn:
        ensure_schema(conn)
        conn.execute(
            "INSERT OR REPLACE INTO safety_policy (id, preset, flags, updated_at) "
            "VALUES (1, ?, ?, ?)",
            (preset, json.dumps(flags, sort_keys=True), now))
    return now


# ── the writes ────────────────────────────────────────────────────────────

def update_policy(patch: Any) -> dict:
    """Write a patch over the policy and give the new policy back.

    The patch is an object with a ``preset`` (a name of one of the presets)
    and/or the flags themselves (booleans). Every field of it is checked
    before anything is written:

    * a name that is not a preset is refused;
    * a flag the app does not know is refused;
    * a flag that is not a boolean is refused (a number is not a boolean);
    * a patch with nothing in it is refused: there is nothing to write.

    A preset and flags in the same patch: the preset is the base and the
    flags are the last word.
    """
    if not isinstance(patch, dict):
        raise PolicyError("body must be a JSON object", "bad_json")
    if not patch:
        raise PolicyError("no changes given", "empty_patch")

    preset_id = None
    if "preset" in patch:
        value = patch["preset"]
        if not isinstance(value, str):
            raise PolicyError("preset must be a string", "bad_preset")
        preset_id = value.strip()
        if preset_id not in PRESETS:
            raise PolicyError(f"unknown preset: {preset_id}", "unknown_preset")

    flags_patch: dict[str, bool] = {}
    for key, value in patch.items():
        if key == "preset":
            continue
        if key not in CAPABILITIES:
            raise PolicyError(f"unknown flag: {key}", "unknown_flag")
        if not isinstance(value, bool):
            raise PolicyError(f"{key} must be a boolean", "bad_flag")
        flags_patch[key] = value

    if preset_id is None and not flags_patch:
        raise PolicyError("no changes given", "empty_patch")

    if preset_id is not None:
        flags = preset_flags(preset_id)
    else:
        flags = dict(get_policy()["flags"])
    flags.update(flags_patch)
    preset = preset_id if preset_id is not None else match_preset(flags)
    now = _write(preset, flags)
    return {"preset": preset, "flags": flags, "updated_at": now}


def apply_preset(preset_id: Any) -> dict:
    """Put one of the presets in place, whole, and give it back."""
    flags = preset_flags(preset_id)
    now = _write(preset_id, flags)
    return {"preset": preset_id, "flags": flags, "updated_at": now}


# ── the short answers ─────────────────────────────────────────────────────

def allows(capability: str) -> bool:
    """May the agents use this tool?

    The short answer for the code that has to know: a capability the app
    does not know is not allowed (the safe answer).
    """
    if capability not in CAPABILITIES:
        return False
    try:
        policy = get_policy()
    except Exception:
        return False
    return bool(policy["flags"].get(capability, False))


def describe() -> dict:
    """The whole policy, as the API answers it.

    ``policy`` is the seven flags (the allowlist itself), ``preset`` is the
    name of the preset in place (``custom`` when the owner moved a flag by
    hand), ``presets`` are the names of the three profiles and
    ``preset_flags`` says what each one of them allows.
    """
    policy = get_policy()
    return {
        "policy": dict(policy["flags"]),
        "preset": policy["preset"],
        "presets": list(PRESET_IDS),
        "preset_flags": {name: dict(flags) for name, flags in PRESETS.items()},
        "updated_at": policy["updated_at"],
    }


# ── the custom block rules (task #282) ─────────────────────────────────────

def default_block_rules() -> dict:
    """The block rules of a fresh install: the defaults, and no date."""
    return {
        "protected_paths": list(DEFAULT_PROTECTED_PATHS),
        "blocked_commands": list(DEFAULT_BLOCKED_COMMANDS),
        "updated_at": 0,
    }


def ensure_block_schema(conn: sqlite3.Connection) -> None:
    """The table of the block rules, if it is not there yet.

    The migration creates it; this is the belt to its braces, for a
    database that was made before the migration existed.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS safety_block_rules ("
        "  id INTEGER PRIMARY KEY CHECK (id = 1),"
        "  protected_paths TEXT NOT NULL DEFAULT '[]',"
        "  blocked_commands TEXT NOT NULL DEFAULT '[]',"
        "  updated_at INTEGER NOT NULL)")


def _clean_rules(raw: Any, default: list[str]) -> list[str]:
    """The rules that are read, with the defaults for the missing ones.

    A rule that is not a string is not a rule: it is dropped. A database
    that cannot be read answers with the defaults, so the fence of the
    machine is never left open because of a broken row.
    """
    if not isinstance(raw, list):
        return list(default)
    out: list[str] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
    return out


def get_block_rules() -> dict:
    """The block rules of the machine: the two lists and the date.

    A machine that never chose anything answers with the defaults (that is
    the truth: nothing was chosen yet), and a database that cannot be read
    answers with the defaults too: the page opens instead of breaking.
    """
    try:
        with db.db() as conn:
            ensure_block_schema(conn)
            row = conn.execute(
                "SELECT protected_paths, blocked_commands, updated_at "
                "FROM safety_block_rules WHERE id = 1"
            ).fetchone()
    except sqlite3.Error:
        return default_block_rules()
    if row is None:
        return default_block_rules()
    try:
        paths = json.loads(row["protected_paths"] or "[]")
    except (TypeError, ValueError):
        paths = []
    try:
        commands = json.loads(row["blocked_commands"] or "[]")
    except (TypeError, ValueError):
        commands = []
    return {
        "protected_paths": _clean_rules(paths, DEFAULT_PROTECTED_PATHS),
        "blocked_commands": _clean_rules(commands, DEFAULT_BLOCKED_COMMANDS),
        "updated_at": int(row["updated_at"] or 0),
    }


def _validate_rules(value: Any, name: str) -> list[str]:
    """The rules of one list, or a refusal.

    The list has to be a list of strings, each one short enough to be a
    rule, and there cannot be more than MAX_RULES of them. Anything else
    is a mistake of the caller, and the app says so (a 400 of the route).
    """
    if not isinstance(value, list):
        raise PolicyError(f"{name} must be a list of strings", "bad_rules")
    if len(value) > MAX_RULES:
        raise PolicyError(f"{name} accepts at most {MAX_RULES} rules", "too_many_rules")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise PolicyError(f"{name} must hold only strings", "bad_rules")
        rule = item.strip()
        if not rule:
            raise PolicyError(f"{name} holds an empty rule", "bad_rules")
        if len(rule) > MAX_RULE_LENGTH:
            raise PolicyError(
                f"{name} accepts rules of at most {MAX_RULE_LENGTH} characters",
                "bad_rules")
        out.append(rule)
    return out


def update_block_rules(protected_paths: Any = None,
                       blocked_commands: Any = None) -> dict:
    """Write the block rules of the machine and give the new ones back.

    ``None`` means "leave this list as it is"; a list (even an empty one)
    replaces it. Every rule is checked before anything is written:

    * a list that is not a list is refused;
    * a rule that is not a string is refused;
    * an empty rule is refused;
    * a rule longer than MAX_RULE_LENGTH is refused;
    * a list with more than MAX_RULES rules is refused;
    * a call that changes nothing is refused: there is nothing to write.
    """
    if protected_paths is None and blocked_commands is None:
        raise PolicyError("no changes given", "empty_patch")
    current = get_block_rules()
    paths = (current["protected_paths"] if protected_paths is None
             else _validate_rules(protected_paths, "protected_paths"))
    commands = (current["blocked_commands"] if blocked_commands is None
                else _validate_rules(blocked_commands, "blocked_commands"))
    now = _now()
    with db.db() as conn:
        ensure_block_schema(conn)
        conn.execute(
            "INSERT OR REPLACE INTO safety_block_rules "
            "(id, protected_paths, blocked_commands, updated_at) VALUES (1, ?, ?, ?)",
            (json.dumps(paths), json.dumps(commands), now))
    return {"protected_paths": paths, "blocked_commands": commands, "updated_at": now}


def describe_block_rules() -> dict:
    """The block rules, as the API answers them."""
    rules = get_block_rules()
    return {
        "protected_paths": list(rules["protected_paths"]),
        "blocked_commands": list(rules["blocked_commands"]),
    }


def _rules_of(rules: Any, key: str, default: list[str]) -> list[str]:
    """The rules a helper has to look at.

    ``None`` means the rules of this machine (read from the disk). A list
    is the rules themselves, and an object is the whole block rules (the
    one :func:`get_block_rules` gives back).
    """
    if rules is None:
        return list(get_block_rules()[key])
    if isinstance(rules, dict):
        return _clean_rules(rules.get(key), default)
    if isinstance(rules, (list, tuple)):
        return _clean_rules(list(rules), default)
    return []


def is_path_blocked(path: str, rules: Any = None) -> bool:
    """Is this path one the agents may not touch?

    The rules are globs (``fnmatch``): they are tried against the whole
    path and against its last part, so ``*.db`` catches
    ``/home/me/notes.db`` and ``.env`` catches ``/home/me/app/.env``.
    """
    if not isinstance(path, str) or not path.strip():
        return False
    patterns = _rules_of(rules, "protected_paths", DEFAULT_PROTECTED_PATHS)
    if not patterns:
        return False
    full = path.strip().replace("\\", "/")
    base = full.rsplit("/", 1)[-1]
    for pattern in patterns:
        pat = pattern.replace("\\", "/")
        if fnmatch.fnmatch(full, pat) or fnmatch.fnmatch(base, pat):
            return True
    return False


def is_command_blocked(command: str, rules: Any = None) -> bool:
    """Is this command one the agents may not run?

    The rules are substrings, compared without case: ``rm -rf /`` blocks
    ``sudo rm -rf /`` and ``RM -RF /`` too.
    """
    if not isinstance(command, str) or not command.strip():
        return False
    patterns = _rules_of(rules, "blocked_commands", DEFAULT_BLOCKED_COMMANDS)
    if not patterns:
        return False
    low = command.lower()
    for pattern in patterns:
        if pattern.lower() in low:
            return True
    return False


# ── the runtime: the one door an action goes through (task #287) ───────────
#
# The allowlist and the block rules were written and read, but nothing asked
# them before an agent wrote a file, ran a command, opened a browser or sent
# an email. :func:`check_tool_action` is that question, asked in one place:
# the tools call it before they do anything, and the answer is either "go on"
# or a sentence that says what was refused and where the decision lives.

# The code every refusal carries, so a caller (an HTTP route, a tool) can
# answer with it and the person can recognise it.
REFUSAL_CODE = "safety_policy"

# How much of a path or a command travels in the reason. Enough to know what
# was refused, short enough to be a sentence.
MAX_REASON_DETAIL = 120


def _detail(value: str) -> str:
    """The part of a path or a command that travels in a reason."""
    text = " ".join(str(value or "").split())
    if len(text) > MAX_REASON_DETAIL:
        text = text[:MAX_REASON_DETAIL - 1] + "…"
    return text


def check_tool_action(*, capability: str | None = None, path: str | None = None,
                      command: str | None = None) -> tuple[bool, str]:
    """May this action happen? The answer is ``(allowed, reason)``.

    The one door of the runtime. It asks the three questions of the policy
    of this machine, in this order:

    * ``capability`` — the flag of the allowlist that the action needs
      (``write_workspace``, ``run_shell``, ``browser_write``…). A flag that
      is closed is a refusal;
    * ``path`` — the file the action touches. A path that matches the
      ``protected_paths`` of the owner is a refusal;
    * ``command`` — the command the action runs. A command that matches the
      ``blocked_commands`` of the owner is a refusal.

    ``(True, "")`` when the action may go on. The reason is a sentence the
    agent (or the person) can act on: it says what was refused and that the
    decision lives in Settings → Safety.
    """
    if capability:
        if not allows(capability):
            return False, (
                f"the safety policy of this machine does not allow '{capability}' "
                "(Settings → Safety)")
    if path and is_path_blocked(path):
        return False, (
            f"the path '{_detail(path)}' is protected by the block rules of this "
            "machine (Settings → Safety)")
    if command and is_command_blocked(command):
        return False, (
            f"the command '{_detail(command)}' is blocked by the block rules of this "
            "machine (Settings → Safety)")
    return True, ""


def refusal(reason: str) -> dict:
    """The refusal of an action, in the shape the tools answer in.

    ``error`` carries the reason (the agent reads it) and ``code`` the
    constant that says where the refusal came from.
    """
    return {"ok": False, "error": reason, "code": REFUSAL_CODE}


# The connector actions that send an email. The agents may not ask for one
# of them unless the policy opens the door (the capability ``send_email``).
MAIL_ACTIONS: dict[str, tuple[str, ...]] = {
    "gmail": ("send_message",),
    "microsoft365": ("send_mail",),
}


def is_mail_action(connector_id: str, action: str) -> bool:
    """Is this connector action one that sends an email?"""
    return str(action or "") in MAIL_ACTIONS.get(str(connector_id or ""), ())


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
  written by the owner and read by the app.

The policy is written once and read everywhere: :func:`get_policy` is the
one door, and :func:`allows` is the short answer for the code that has to
know whether an agent may do something.

Every refusal of the module is a :class:`PolicyError`: it carries the
message and the code the route answers with (a 400), so a body that a
person wrote wrong is a clean answer and never a 500 of the server.
"""
from __future__ import annotations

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


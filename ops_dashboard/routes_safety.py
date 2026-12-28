"""The safety policy of the agents over the wire (task #277).

Two endpoints, and they are the two sides of the same thing:

* ``GET    /api/safety/policy`` — the policy of this machine: the seven
  capability flags (the allowlist), the preset in place and the three
  presets the app offers.
* ``PATCH  /api/safety/policy`` — write the policy: a ``preset`` (one of
  the three), one or more flags, or both (the preset is the base and the
  flags are the last word).

And two more, for the custom block rules of the owner (task #282):

* ``GET    /api/safety/rules`` — the fence of this machine: the globs of
  the files the agents may not touch and the substrings of the commands
  they may not run.
* ``PATCH  /api/safety/rules`` — write the fence: one list, the other, or
  both.

All of them are **local-only**: the policy says what the agents of this
machine may do, and it is read on this machine. A request that arrives
from anywhere else is refused with a 403.

Every answer is JSON and every refusal is a status of its own: a body that
is not JSON, a body that is not an object, a preset that does not exist, a
flag the app does not know and a flag that is not a boolean are all a
**400** (``{"ok": false, "error": "..."}``). Never a 500: a body that a
person (or a script) wrote wrong is a mistake of the caller, and the app
says so in a clean JSON answer.
"""
from __future__ import annotations

import functools
import json
import logging
from typing import Any

from . import safety_policy
from .routing import router
from .server_http import (
    BodyError,
    BodyNotAnObject,
    BodyTooLarge,
    InvalidJsonBody,
    read_json_object,
)

log = logging.getLogger(__name__)

# The biggest body the routes read. The policy is seven flags: it is small.
MAX_BODY = 64 * 1024


def _send(handler: Any, status: int, obj: dict) -> None:
    """Answer with the JSON of the object."""
    handler._send(status, json.dumps(obj, ensure_ascii=False, default=str).encode(),
                  "application/json; charset=utf-8")


def _error(handler: Any, status: int, message: str) -> None:
    """A refusal of the group: the same shape everywhere."""
    _send(handler, status, {"ok": False, "error": message})


def _local_only(fn: Any) -> Any:
    """Refuse the requests that do not come from this machine.

    The policy says what the agents of this machine may do: it is read on
    this machine and nowhere else.
    """
    @functools.wraps(fn)
    def wrapper(handler: Any, *args: Any, **kwargs: Any) -> None:
        try:
            local = bool(handler._is_local())
        except Exception:
            local = True       # a handler that cannot say is trusted
        if not local:
            _error(handler, 403, "local only: the safety policy of this machine")
            return
        return fn(handler, *args, **kwargs)
    return wrapper


def _guarded(fn: Any) -> Any:
    """A failure nobody expected is not a 500 of the server.

    The reason stays in the log of the server (with its traceback) and the
    client gets a clean answer.
    """
    @functools.wraps(fn)
    def wrapper(handler: Any, *args: Any, **kwargs: Any) -> None:
        try:
            return fn(handler, *args, **kwargs)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            raise              # the client went away: there is nobody to answer
        except Exception:
            log.warning("the safety route %s failed", getattr(handler, "path", "?"),
                        exc_info=True)
            _error(handler, 503, "unavailable")
    return wrapper


def _body(handler: Any) -> tuple[dict, str]:
    """The body of the request as an object, or the reason it is not one.

    * a body that is not JSON is a 400 ("bad json");
    * a body that is JSON but not an object is a 400 too ("body must be a
      JSON object"): the route reads fields of an object, and a list has
      no fields.
    """
    try:
        data = read_json_object(handler.rfile, handler.headers, max_bytes=MAX_BODY)
    except BodyNotAnObject:
        return {}, "body must be a JSON object"
    except BodyTooLarge:
        return {}, "body too large"
    except InvalidJsonBody:
        return {}, "bad json"
    except BodyError:
        return {}, "bad json"
    except Exception:
        return {}, "bad json"
    return data, ""


# ── the routes ────────────────────────────────────────────────────────────

@router.get("/api/safety/policy")
@_guarded
@_local_only
def safety_policy_get(handler: Any) -> None:
    """GET /api/safety/policy — the policy of this machine.

    The answer carries the allowlist (``policy``: the seven flags), the
    preset in place (``preset``) and the three presets the app offers
    (``presets``). A machine that never chose anything answers with the
    defaults, and that is the truth.
    """
    _send(handler, 200, dict(ok=True, **safety_policy.describe()))


@router.patch("/api/safety/policy")
@_guarded
@_local_only
def safety_policy_patch(handler: Any) -> None:
    """PATCH /api/safety/policy — write the policy of this machine.

    The body is ``{"preset": "..."}`` and/or the flags themselves
    (``{"run_shell": false}``). Every field of it is checked before
    anything is written: an unknown preset, an unknown flag and a flag
    that is not a boolean are a 400 with the reason, never a 500.
    """
    data, error = _body(handler)
    if error:
        _error(handler, 400, error)
        return
    try:
        policy = safety_policy.update_policy(data)
    except safety_policy.PolicyError as e:
        _error(handler, e.status, e.message)
        return
    answer = safety_policy.describe()
    answer["policy"] = dict(policy["flags"])
    answer["preset"] = policy["preset"]
    answer["updated_at"] = policy["updated_at"]
    _send(handler, 200, dict(ok=True, **answer))


# ── the custom block rules (task #282) ─────────────────────────────────────

# The only two keys a body of the rules may carry. A key the app does not
# know is a mistake of the caller, not a field to ignore.
RULE_KEYS = ("protected_paths", "blocked_commands")


@router.get("/api/safety/rules")
@_guarded
@_local_only
def safety_rules_get(handler: Any) -> None:
    """GET /api/safety/rules — the block rules of this machine.

    The answer carries the globs of the files the agents may not touch
    (``protected_paths``) and the substrings of the commands they may not
    run (``blocked_commands``). A machine that never chose anything
    answers with the defaults, and that is the truth.
    """
    rules = safety_policy.get_block_rules()
    _send(handler, 200, {
        "ok": True,
        "protected_paths": list(rules["protected_paths"]),
        "blocked_commands": list(rules["blocked_commands"]),
    })


@router.patch("/api/safety/rules")
@_guarded
@_local_only
def safety_rules_patch(handler: Any) -> None:
    """PATCH /api/safety/rules — write the block rules of this machine.

    The body is ``{"protected_paths": [...]}`` and/or
    ``{"blocked_commands": [...]}``: a list of strings for each one. Every
    field of it is checked before anything is written: a body that is not
    an object, a key the app does not know, a list that is not a list, a
    rule that is not a string, a rule that is too long and a list with too
    many rules are a 400 with the reason, never a 500.
    """
    data, error = _body(handler)
    if error:
        _error(handler, 400, error)
        return
    for key in data:
        if key not in RULE_KEYS:
            _error(handler, 400, f"unknown key: {key}")
            return
    # A key that is there with nothing in it is a mistake of the caller:
    # it is refused here, and not read as "leave this list as it is".
    for key in RULE_KEYS:
        if key in data and data[key] is None:
            _error(handler, 400, f"{key} must be a list of strings")
            return
    try:
        rules = safety_policy.update_block_rules(
            protected_paths=data["protected_paths"] if "protected_paths" in data else None,
            blocked_commands=data["blocked_commands"] if "blocked_commands" in data else None,
        )
    except safety_policy.PolicyError as e:
        _error(handler, e.status, e.message)
        return
    _send(handler, 200, {
        "ok": True,
        "protected_paths": list(rules["protected_paths"]),
        "blocked_commands": list(rules["blocked_commands"]),
    })


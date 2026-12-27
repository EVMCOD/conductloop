"""Approved limits (design doc D4/D5) and input validation for sessions."""
from __future__ import annotations

import os
import re

DEFAULT_MAX_ACTIVE_SESSIONS = 3   # D4: 3 concurrent sessions by default…
HARD_MAX_ACTIVE_SESSIONS = 8      # …configurable up to a hard maximum of 8.
DEFAULT_MAX_ITERATIONS = 120      # D4: iterations per session by default…
# …and, unless configured, also the largest value a session may ask for. The
# limit lives in code (not in the schema CHECK) so raising it needs no
# migration: pass ``max_iterations_limit`` to SessionStore or set the env var.
MAX_ITERATIONS_ENV = "CONDUCTLOOP_SESSIONS_MAX_ITERATIONS"
# The output budget of ONE model turn of a session. It used to be 1500
# tokens, which is less than a reasoning model spends before it writes a
# single line of code: the model ran out of room mid-answer and the session
# spent its turns reading instead of writing. 32k is what the same model gets
# through Claude Code, on the same endpoint.
DEFAULT_MAX_TOKENS_OUT = 32000
MIN_MAX_TOKENS_OUT = 2000
HARD_MAX_TOKENS_OUT = 64000
MAX_TOKENS_OUT_ENV = "CONDUCTLOOP_SESSIONS_MAX_TOKENS_OUT"
# How long the CLI of a code session may say nothing before the session calls
# it idle (task #161). A CLI that is quiet because it is running the test
# suite is working, not idle: the quiet time is never shorter than the time a
# full test run needs (the suite of this repository takes about 15 minutes on
# this machine), and the default leaves a margin over it.
DEFAULT_QUIET_S = 20 * 60
MIN_QUIET_S = 15 * 60
HARD_MAX_QUIET_S = 6 * 60 * 60
QUIET_ENV = "CONDUCTLOOP_SESSIONS_QUIET_S"
# The same setting in the config of the app (config.json).
QUIET_CONFIG_KEY = "code_agent_quiet_s"
# How many cycles a session may run (task #169). A cycle is one run of the
# CLI plus the gate at its end. The default is 1: the behaviour of today — a
# session that ends when its run ends, whatever the gate says.
DEFAULT_MAX_CYCLES = 1
# …and the largest value a session may be given. A cycle is 45 minutes of
# work: ten of them is a session of a working day, and no more.
HARD_MAX_CYCLES = 10
MAX_CYCLES_ENV = "CONDUCTLOOP_SESSIONS_MAX_CYCLES"
# The same setting in the config of the app (config.json).
MAX_CYCLES_CONFIG_KEY = "code_agent_max_cycles"
BUDGET_CURRENCY = "EUR"           # D4: budget is mandatory and in EUR.

SESSION_STATUSES = ("created", "provisioning", "idle", "running", "waiting_human",
                    "paused", "stalled", "closing", "closed", "failed")
# Sessions that hold a concurrency slot (everything not terminal).
ACTIVE_SESSION_STATUSES = tuple(s for s in SESSION_STATUSES if s not in ("closed", "failed"))
# The statuses that hold a concurrency slot on their own. ``idle`` is not one
# of them: an idle session is waiting for a human (a task to review, a
# question to answer), not working, and it must not stop another session from
# starting. It holds a slot only when it still has a task in flight (see
# ``WORKING_TASK_STATUSES``): the session itself decides, in the store.
SLOT_HOLDING_SESSION_STATUSES = tuple(s for s in ACTIVE_SESSION_STATUSES if s != "idle")
# Sessions allowed to pick up work.
CLAIMING_SESSION_STATUSES = ("created", "provisioning", "idle", "running")
TASK_STATUSES = ("queued", "claimed", "running", "needs_review", "done", "blocked",
                 "failed", "cancelled")
IN_FLIGHT_TASK_STATUSES = ("claimed", "running", "needs_review")
# The task states that mean the session is working right now. A task in
# ``needs_review`` is finished work waiting for a human: it does not make the
# session hold a concurrency slot.
WORKING_TASK_STATUSES = ("claimed", "running")
# ``steer`` is the course correction of the owner (task #269): a note that
# goes to a session that is working, ahead of everything else it had planned.
MESSAGE_KINDS = ("info", "request", "handoff", "conflict", "system", "steer")

# D5: sessions store a secrets_store item NAME, never a key value. Same shape as
# byok_keys.default_ref() ("byok.<provider>.<label>").
_KEY_REF_RE = re.compile(r"^byok\.[a-z0-9_-]{1,32}\.[A-Za-z0-9_-]{1,48}$")
# Shapes of real provider secrets; used to reject them as key_ref and to redact
# them from free text (events, messages) before anything is persisted.
SECRET_PATTERNS = re.compile(
    r"(sk-(?:ant-|proj-)?[A-Za-z0-9_\-]{16,}"      # Anthropic / OpenAI
    r"|AIza[0-9A-Za-z_\-]{30,}"                     # Google
    r"|gh[pousr]_[A-Za-z0-9]{30,}"                  # GitHub tokens
    r"|xox[abpr]-[A-Za-z0-9-]{10,}"                 # Slack
    r"|eyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{10,})"  # JWT
)
REDACTED = "[redacted-secret]"


class SessionValidationError(ValueError):
    def __init__(self, field: str, message: str):
        super().__init__(f"{field}: {message}")
        self.field = field


class SessionLimitError(RuntimeError):
    """Concurrency limit reached (D4)."""


def key_ref_provider(key_ref: str) -> str:
    """The <provider> segment of a ``byok.<provider>.<label>`` reference."""
    return key_ref.split(".")[1]


def validate_key_ref(key_ref: str | None, provider: str | None = None) -> str | None:
    if key_ref is None:
        return None
    if not isinstance(key_ref, str) or SECRET_PATTERNS.search(key_ref) or not _KEY_REF_RE.match(key_ref):
        # Never echo the value back: it might be a real key pasted by mistake.
        raise SessionValidationError(
            "key_ref", "must be a keychain reference like 'byok.<provider>.<label>', "
                       "never a key value")
    # A key stored for one provider must never be sent to another one (e.g. an
    # OpenAI key to Anthropic, or to a user-configured gateway URL).
    if provider is not None and key_ref_provider(key_ref) != provider.strip().lower():
        raise SessionValidationError(
            "key_ref", f"belongs to provider {key_ref_provider(key_ref)!r}, "
                       f"not {provider.strip().lower()!r}")
    return key_ref


def resolve_max_active(max_active: int | None) -> int:
    if max_active is None:
        return DEFAULT_MAX_ACTIVE_SESSIONS
    if not isinstance(max_active, int) or not 1 <= max_active <= HARD_MAX_ACTIVE_SESSIONS:
        raise SessionValidationError(
            "max_active", f"must be between 1 and {HARD_MAX_ACTIVE_SESSIONS}")
    return max_active


def validate_budget(budget_cost_cents: object, currency: str, budget_tokens: object) -> None:
    if currency != BUDGET_CURRENCY:
        raise SessionValidationError("budget_currency", "budget must be in EUR")
    if not isinstance(budget_cost_cents, int) or isinstance(budget_cost_cents, bool) \
            or budget_cost_cents < 0:
        raise SessionValidationError("budget_cost_cents",
                                     "must be a non-negative integer in EUR cents (0 = unlimited / token plan)")
    if budget_tokens is not None and (not isinstance(budget_tokens, int)
                                      or isinstance(budget_tokens, bool) or budget_tokens <= 0):
        raise SessionValidationError("budget_tokens", "must be a positive integer or None")


def resolve_max_iterations_limit(limit: int | None = None) -> int:
    """Upper bound for ``max_iterations``: explicit value, else the env var,
    else DEFAULT_MAX_ITERATIONS."""
    if limit is None:
        raw = os.environ.get(MAX_ITERATIONS_ENV, "").strip()
        if not raw:
            return DEFAULT_MAX_ITERATIONS
        try:
            limit = int(raw)
        except ValueError:
            raise SessionValidationError("max_iterations_limit",
                                         f"{MAX_ITERATIONS_ENV} must be an integer") from None
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise SessionValidationError("max_iterations_limit", "must be a positive integer")
    return limit


def validate_iterations(max_iterations: object, limit: int | None = None) -> int:
    cap = resolve_max_iterations_limit(limit)
    if not isinstance(max_iterations, int) or isinstance(max_iterations, bool) \
            or not 1 <= max_iterations <= cap:
        raise SessionValidationError("max_iterations", f"must be between 1 and {cap}")
    return max_iterations


def resolve_max_tokens_out(value: int | None = None) -> int:
    """The output budget of one model turn of a session.

    An explicit value, else the env var, else the default. The model that
    writes the code needs room to write it: 1500 tokens is less than a
    reasoning model spends before the first line, and the session then spends
    its turns reading instead of writing.
    """
    if value is None:
        raw = os.environ.get(MAX_TOKENS_OUT_ENV, "").strip()
        if not raw:
            return DEFAULT_MAX_TOKENS_OUT
        try:
            value = int(raw)
        except ValueError:
            raise SessionValidationError(MAX_TOKENS_OUT_ENV, "must be an integer") from None
    if not isinstance(value, int) or isinstance(value, bool) \
            or not MIN_MAX_TOKENS_OUT <= value <= HARD_MAX_TOKENS_OUT:
        raise SessionValidationError(
            "max_tokens_out",
            f"must be between {MIN_MAX_TOKENS_OUT} and {HARD_MAX_TOKENS_OUT}")
    return value


def redact(text: str) -> str:
    return SECRET_PATTERNS.sub(REDACTED, text)


def resolve_max_cycles(value: object = None) -> int:
    """How many cycles a session may run (task #169).

    The value comes from the setting (``code_agent_max_cycles`` in the config
    of the app, or the environment variable
    ``CONDUCTLOOP_SESSIONS_MAX_CYCLES``); without it the default is one
    cycle, which is the behaviour of today: the session ends when its run
    ends, and the gate says what is red.

    It is never more than ``HARD_MAX_CYCLES``: a cycle is 45 minutes of
    work, and a session that never comes back to the person is not a
    session.
    """
    if value is None or value == "":
        return DEFAULT_MAX_CYCLES
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise SessionValidationError("max_cycles", "must be a number of cycles")
    try:
        cycles = int(value)
    except ValueError:
        raise SessionValidationError("max_cycles", "must be a number of cycles") from None
    if cycles < 1:
        raise SessionValidationError("max_cycles", "must be at least one cycle")
    return min(cycles, HARD_MAX_CYCLES)


def resolve_quiet_s(value: object = None) -> int:
    """How long a session waits for a CLI that says nothing, in seconds.

    The value comes from the setting (``code_agent_quiet_s`` in the config of
    the app, or the environment variable ``CONDUCTLOOP_SESSIONS_QUIET_S``);
    without it the default is 20 minutes.

    It is never shorter than ``MIN_QUIET_S``: a CLI that is quiet because it
    is running the test suite of the repository is working, not idle, and a
    session that cuts it off loses the run of the tests. It is never longer
    than ``HARD_MAX_QUIET_S``: a session must come back to the person.
    """
    if value is None:
        value = os.environ.get(QUIET_ENV, "").strip() or None
    if value is None or value == "":
        return DEFAULT_QUIET_S
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise SessionValidationError("quiet_s", "must be a number of seconds")
    try:
        seconds = int(value)
    except ValueError:
        raise SessionValidationError("quiet_s", "must be a number of seconds") from None
    if seconds < 1:
        raise SessionValidationError("quiet_s", "must be at least one second")
    return max(MIN_QUIET_S, min(seconds, HARD_MAX_QUIET_S))

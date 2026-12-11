"""Provider adapter for session runners (multi-agent PR 6, D1/D5).

A session always uses its OWN explicit provider + model; it never falls back
to another provider. ``resolve_for_session`` is the single place that turns a
session row into a ``brain.Provider``:

* With #15 merged, ``brain.resolve_provider(name, model=…, strict=True)``
  already refuses a provider in cooldown and pins the model; we call it as is.
* On a base without #15 (this branch), a minimal shim gives the same contract
  without duplicating #15: refuse if brain's cooldown is active, call the old
  ``resolve_provider(name)``, refuse if it returned a different provider, pin
  the model on the instance. When #15 lands the shim branch is dead code and
  can be deleted (the signature probe picks #15's path automatically).
* ``key_ref`` (D5) names a secrets_store item; its value is set on the
  provider instance only (never env/config/DB) and only for providers whose
  ``ask`` reads ``self.api_key`` at call time.

Also here: one global semaphore per LOCAL provider (Ollama runs one request
at a time across all sessions) and a small per-key_ref cooldown so a key
that just failed with auth/balance/rate errors isn't hammered by every session.

And the quota of the provider: when it answers "usage limit reached" (429)
that is not a failure of the task, it is the answer "do not start now". The
sessions that follow wait instead of starting tasks that will fail the same
way (task #157).
"""
from __future__ import annotations

import inspect
import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from . import limits

LOCAL_PROVIDERS = ("ollama",)
FREE_PROVIDERS = ("ollama",)          # cost 0 (matches SessionStore.record_event)
_KEY_ATTR_PROVIDERS = ("anthropic", "openai", "minimax", "gateway")
COOLDOWN_SECONDS = {"invalid_key": 600, "insufficient_credit": 600, "rate_limited": 60}


class ProviderUnavailable(RuntimeError):
    def __init__(self, provider: str, reason: str, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.provider, self.reason, self.retry_after = provider, reason, retry_after


def _brain() -> Any:
    from .. import brain
    return brain


# A session nobody gave a budget to: enough for a real task on a pay-per-token
# model, small enough that a runaway loop stops early.
DEFAULT_BUDGET_CENTS = 500


def flat_rate(provider: str | None) -> bool:
    """True when a call costs nothing per token: a local model, or MiniMax
    through its Coding Plan (a monthly subscription).

    Those sessions need no price per million tokens: asking for one only
    stopped them before they started. They are still bounded by their
    iteration limit. The Coding Plan is recognised by the base URL the chat
    uses for MiniMax, the one place it is configured.
    """
    name = (provider or "").lower()
    if name in FREE_PROVIDERS:
        return True
    if name != "minimax":
        return False
    brain = _brain()
    try:
        cfg = brain._load_config()
    except Exception:
        cfg = {}
    base = (os.environ.get("MINIMAX_BASE_URL") or cfg.get("minimax_base_url") or "").rstrip("/")
    return bool(base) and base == getattr(brain, "MINIMAX_CODING_PLAN_URL", "").rstrip("/")


def session_defaults() -> dict:
    """What a new session uses when the person does not say: the provider and
    the model the chat already uses, with the chat's own key.

    The person set a provider up once, in Credentials; a session asking for a
    provider, a model and a keychain reference again was the most tedious
    part of starting one. ``provider`` is None when nothing is set up yet
    (only the offline mock answers): then there is nothing to default to.
    """
    brain = _brain()
    try:
        cfg = brain._load_config()
    except Exception:
        cfg = {}
    name = (os.environ.get("BRAIN_PROVIDER") or cfg.get("default_provider") or "").lower()
    if not name or name == "auto":
        try:
            name = str(getattr(brain.resolve_provider(), "name", "") or "").lower()
        except Exception:
            name = ""
    if name in ("", "auto", "mock"):
        return {"provider": None, "model": None, "flat_rate": False,
                "budget_cost_cents": DEFAULT_BUDGET_CENTS}
    model = (cfg.get(f"{name}_model") or getattr(brain, "DEFAULT_MODELS", {}).get(name) or "")
    return {"provider": name, "model": model or None, "flat_rate": flat_rate(name),
            "budget_cost_cents": DEFAULT_BUDGET_CENTS}


def default_model(provider: str) -> str:
    """The model a session on ``provider`` uses when none is given."""
    brain = _brain()
    try:
        cfg = brain._load_config()
    except Exception:
        cfg = {}
    return str(cfg.get(f"{provider}_model") or getattr(brain, "DEFAULT_MODELS", {}).get(provider) or "")


def resolve_for_session(session: dict) -> Any:
    brain = _brain()
    name, model = str(session["provider"]).lower(), session["model"]
    key_ref = session.get("key_ref")
    if key_ref and name not in _KEY_ATTR_PROVIDERS:
        raise ProviderUnavailable(name, "key_ref_unsupported",
                                  f"key_ref is not supported for provider {name!r}")
    # Rows written before the create-time check (or edited by hand) are
    # re-checked before anything else, so the secret is never read for them.
    if key_ref and limits.key_ref_provider(str(key_ref)) != name:
        raise ProviderUnavailable(name, "key_ref_mismatch",
                                  f"key_ref belongs to another provider, not {name!r}")
    params = inspect.signature(brain.resolve_provider).parameters
    if "strict" in params and "model" in params:                     # #15 behaviour
        try:
            p = brain.resolve_provider(name, model=model, strict=True)
        except brain.ProviderError as e:
            raise ProviderUnavailable(name, getattr(e, "reason", e.code), e.message,
                                      getattr(e, "retry_after", None)) from e
    else:                                                            # minimal shim
        if brain._provider_is_in_cooldown(name):
            raise ProviderUnavailable(name, "cooldown",
                                      f"provider {name!r} is cooling down after a failure; "
                                      "sessions never switch providers")
        p = brain.resolve_provider(name)
        if getattr(p, "name", None) != name:
            raise ProviderUnavailable(name, "mismatch", f"provider {name!r} could not be resolved")
        if model:
            p.model = model
    if key_ref:
        from .. import secrets_store
        key = secrets_store.get_secret(key_ref)
        if not key:
            raise ProviderUnavailable(name, "key_missing", f"no key stored under {key_ref!r}")
        p.api_key = key
    return p


ProviderFactory = Callable[[dict], Any]

# ── Ollama: one request at a time, process-wide ───────────────────────────

_LOCAL_SEMAPHORES: dict[str, threading.Semaphore] = {n: threading.Semaphore(1)
                                                     for n in LOCAL_PROVIDERS}


@contextmanager
def provider_slot(provider: str, cancel: threading.Event | None = None) -> Iterator[bool]:
    """Yields True once the caller may call ``provider``; False if cancelled
    while waiting. Cloud providers never wait."""
    sem = _LOCAL_SEMAPHORES.get(provider.lower())
    if sem is None:
        yield True
        return
    while not sem.acquire(timeout=0.2):
        if cancel is not None and cancel.is_set():
            yield False
            return
    try:
        yield True
    finally:
        sem.release()


# ── per-key_ref cooldown ──────────────────────────────────────────────────

_COOLDOWN: dict[str, float] = {}
_COOLDOWN_LOCK = threading.Lock()


def cooldown_key(session: dict) -> str:
    return session.get("key_ref") or f"{session['provider']}:default"


def mark_failure(session: dict, code: str, now: float | None = None) -> int | None:
    secs = COOLDOWN_SECONDS.get(code)
    if not secs:
        return None
    with _COOLDOWN_LOCK:
        _COOLDOWN[cooldown_key(session)] = (now or time.time()) + secs
    return secs


def cooldown_remaining(session: dict, now: float | None = None) -> int:
    with _COOLDOWN_LOCK:
        until = _COOLDOWN.get(cooldown_key(session), 0.0)
    return max(0, int(until - (now or time.time())))


def reset_cooldowns() -> None:
    with _COOLDOWN_LOCK:
        _COOLDOWN.clear()


# ── the quota of the provider (task #157) ───────────────────────────────────

# What the provider says when its quota is spent. A plan with a usage window
# (MiniMax's Coding Plan has a five-hour window per model) answers with a 429
# and these words: it is not a failure of the task, it is "do not start now".
QUOTA_MARKERS = (
    "usage limit",
    "quota exceeded",
    "quota exhausted",
    "exceeded your quota",
    "exceeded your current quota",
    "insufficient_quota",
)
# How long the sessions wait when the provider says its quota is spent. The
# window of a plan is longer than this, but nobody is told to wait for hours
# without trying: after this the sessions try again and the provider answers
# if the window is open again.
QUOTA_SECONDS = 30 * 60

_QUOTA: dict[str, float] = {}
_QUOTA_LOCK = threading.Lock()


def is_quota_answer(text: str) -> bool:
    """Whether the provider answered "do not start now" (its quota is spent)."""
    low = (text or "").lower()
    return any(marker in low for marker in QUOTA_MARKERS)


def mark_quota_exhausted(session: dict, *, retry_after: int | None = None,
                         now: float | None = None) -> int:
    """Remember that the quota of this provider (or key) is spent.

    The wait is per key, like the cooldown: a session with another key of the
    same provider may still work. Returns the seconds to wait."""
    secs = max(QUOTA_SECONDS, int(retry_after or 0))
    with _QUOTA_LOCK:
        _QUOTA[cooldown_key(session)] = (now or time.time()) + secs
    return secs


def quota_remaining(session: dict, now: float | None = None) -> int:
    """The seconds the sessions of this provider (or key) have to wait."""
    with _QUOTA_LOCK:
        until = _QUOTA.get(cooldown_key(session), 0.0)
    return max(0, int(until - (now or time.time())))


def reset_quotas() -> None:
    with _QUOTA_LOCK:
        _QUOTA.clear()

"""The caches of the brain: what it remembers between calls.

Two of them, and they are not the same kind of thing.

The prompt cache lives in the provider: the system prompt and the task of a
conversation do not change from one turn to the next, so an endpoint that
speaks Anthropic's API can keep that prefix and charge only for what is new.
The markers that ask for it are set here.

The models cache lives here: which models an OpenAI-compatible server has is
asked once and remembered for a minute, so pointing the brain at a local
runtime does not ask the server on every call.

It was part of ``brain.py``. It lives here because it is a piece with its own
rules — what is worth remembering, for how long, and what must never be
cached — and none of the provider plumbing. ``brain.py`` re-exports the
names, so every caller that reached for ``brain._cached_system`` (or for the
models cache) keeps working.

It also knows what a cached token is worth: the provider charges less for the
tokens it serves from its cache, and the difference is money the person did
not spend. ``savings_usd`` turns the tokens the cache served into dollars,
and ``record_usage`` writes down what every call did, so the analytics can
say how much the cache saved.
"""
from __future__ import annotations

import logging
import time
from typing import Any

log = logging.getLogger("conductloop.brain_cache")

# ---------- the prompt cache (Anthropic and the endpoints that speak its API) --

# The marker that asks the provider to keep the block. It is ephemeral: the
# provider forgets it on its own, so a stale prefix is never served.
_CACHE_CONTROL = {"type": "ephemeral"}


def _cached_system(system: str) -> list[dict]:
    """The system prompt, marked for the cache.

    It is the same in every turn of a conversation: the provider keeps it,
    and the input tokens of the later turns are only the part that is new.
    """
    return [{"type": "text", "text": system, "cache_control": dict(_CACHE_CONTROL)}]


def _mark_cache(messages: list[dict]) -> list[dict]:
    """The first user message, marked for the cache.

    Only the first one: it is the task, and it does not change. What comes
    after it does (the ledger of what the agent has already done), and a
    marker there would be invalidated on every turn.
    """
    out: list[dict] = []
    done = False
    for m in messages:
        content = m.get("content")
        if not done and m.get("role") == "user" and content:
            blocks: list[dict] = ([{"type": "text", "text": content}] if isinstance(content, str)
                                  else [dict(b) for b in content])
            if blocks and blocks[-1].get("type") == "text":
                blocks[-1]["cache_control"] = dict(_CACHE_CONTROL)
            out.append({"role": m["role"], "content": blocks})
            done = True
            continue
        out.append(m)
    return out


# ---------- what the cache saves ----------

# What an input token costs, in US dollars per million tokens. The number of
# a family of models is the one of its cheapest member, so the estimate is
# the one that does not promise more than it is: the point of the number is
# to say how much the cache saved, not to be the invoice of the month.
#
# The list is read in order and the first name that is in the model wins, so
# the specific ones come before the general ones ("gpt-4o-mini" before
# "gpt-4o").
_INPUT_PRICE_USD_PER_MTOK: tuple[tuple[str, float], ...] = (
    ("opus", 15.0),
    ("sonnet", 3.0),
    ("haiku", 0.8),
    ("gpt-4o-mini", 0.15),
    ("gpt-4o", 2.5),
    ("gpt-4.1-mini", 0.4),
    ("gpt-4.1", 2.0),
    ("gpt-5", 1.25),
    ("o4-mini", 1.1),
    ("o3", 2.0),
    ("gemini-flash", 0.3),
    ("gemini", 1.25),
    ("deepseek", 0.27),
    ("mistral", 0.25),
    ("minimax", 0.3),
    # A model that runs on this machine costs nothing: the cache of a local
    # runtime saves time, not money.
    ("ollama", 0.0),
    ("llama", 0.0),
    ("lm-studio", 0.0),
    ("lmstudio", 0.0),
    ("local", 0.0),
)

# What a model nobody knows costs: a middle price, so the estimate is a
# number and not a zero that would say the cache saved nothing.
_DEFAULT_PRICE_USD_PER_MTOK = 1.0


def price_usd_per_mtok(model: str | None) -> float:
    """What an input token of ``model`` costs, in dollars per million tokens."""
    name = str(model or "").lower()
    if not name:
        return _DEFAULT_PRICE_USD_PER_MTOK
    for needle, price in _INPUT_PRICE_USD_PER_MTOK:
        if needle in name:
            return price
    return _DEFAULT_PRICE_USD_PER_MTOK


def savings_usd(tokens_saved: int, model: str | None = None) -> float:
    """What ``tokens_saved`` tokens were worth, in dollars.

    A token the provider serves from its cache is a token it does not charge
    the full price for: this is what the cache saved.
    """
    try:
        tokens = int(tokens_saved or 0)
    except (TypeError, ValueError):
        return 0.0
    if tokens <= 0:
        return 0.0
    return round(tokens / 1_000_000 * price_usd_per_mtok(model), 4)


# ---------- what every call did ----------

def cache_tokens(usage: dict | None) -> tuple[int, int]:
    """The tokens the cache served and the ones it kept, of one call.

    ``(read, write)``: the tokens the provider took from its cache (they
    were not charged the full price) and the tokens it wrote into it (they
    will be, the next time).
    """
    if not isinstance(usage, dict):
        return 0, 0

    def _int(value) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    return (_int(usage.get("cache_read_input_tokens")),
            _int(usage.get("cache_creation_input_tokens")))


def record_usage(provider: str, model: str | None, usage: dict | None) -> None:
    """Write down what one call cost, and what the prompt cache did.

    The row is what the analytics of the cache read: the request, the
    tokens that came from the cache and the ones that went into it. A
    failure here is never a failure of the call: the answer of the provider
    is already in the hands of the person who asked for it.
    """
    if not isinstance(usage, dict):
        return
    read, write = cache_tokens(usage)

    def _int(value) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    try:
        from . import db
        db.log_usage(provider=str(provider or "unknown"),
                     model=str(model) if model else None,
                     prompt_tokens=_int(usage.get("input_tokens")),
                     completion_tokens=_int(usage.get("output_tokens")),
                     cache_read_tokens=read,
                     cache_write_tokens=write)
    except Exception:
        log.debug("the usage of the call could not be written", exc_info=True)


# ---------- the models cache ----------


class TTLCache:
    """What the brain remembers, and for how long.

    A tiny cache with a time to live, per key. The value may be ``None``:
    "asked, and the answer was nothing" is not the same as "never asked",
    so ``get`` says whether it found anything at all.
    """

    def __init__(self, ttl: float) -> None:
        self.ttl = ttl
        self._entries: dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> tuple[bool, Any]:
        """``(found, value)`` — the value only means something when found."""
        entry = self._entries.get(key)
        if entry is None:
            return False, None
        stored_at, value = entry
        if time.monotonic() - stored_at >= self.ttl:
            # It expired: it is dropped, so the next ask goes to the server.
            self._entries.pop(key, None)
            return False, None
        return True, value

    def set(self, key: str, value: Any) -> None:
        self._entries[key] = (time.monotonic(), value)

    def clear(self) -> None:
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)


# Which models an OpenAI-compatible server has, asked once and remembered.
MODELS_TTL = 60.0
MODELS_CACHE = TTLCache(MODELS_TTL)

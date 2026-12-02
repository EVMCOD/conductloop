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
"""
from __future__ import annotations

import time
from typing import Any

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

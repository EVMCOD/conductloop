"""Self-observability for the Brain.

Rolls up what ConductLoop already logs — LLM usage (usage_log), spend (costs),
memory size, decisions, and inbox — into one snapshot so you can see how the
second brain is actually being used and what it costs.

    GET /api/brain/analytics?days=30

It also answers for the prompt cache: how many calls were served from the
cache of the provider, how many tokens that saved, and what those tokens
were worth.

    GET /api/brain/cache-stats?days=30
"""
from __future__ import annotations

import logging

from . import brain_cache, db

log = logging.getLogger("conductloop.brain_analytics")

# The window of the cache: a month by default, a year at most. A day is the
# smallest one anybody asks for.
MIN_DAYS = 1
MAX_DAYS = 365


def _safe(fn, default):
    try:
        return fn()
    except Exception:
        log.debug("analytics section failed", exc_info=True)
        return default


def analytics(days: int = 30) -> dict:
    usage = _safe(lambda: db.usage_summary(days=days), {})
    costs = _safe(db.cost_summary, {})
    memory_count = _safe(lambda: len(db.memory_list()), 0)
    decisions = _safe(lambda: len(db.list_decisions(limit=100000)), 0)

    def _captures():
        from . import capture
        return capture.stats()

    return {
        "days": days,
        "llm": {
            "calls": usage.get("calls", 0),
            "total_tokens": usage.get("total_tokens", 0),
            "prompt_tokens": usage.get("prompt_tokens", 0),
            "completion_tokens": usage.get("completion_tokens", 0),
            "by_provider": usage.get("by_provider", []),
        },
        "spend": {
            "total_cents": costs.get("total_cents", 0),
            "by_provider": costs.get("by_provider", []),
        },
        "memory_entries": memory_count,
        "decisions": decisions,
        "inbox": _safe(_captures, {"open": 0, "total": 0}),
    }


def _window(days) -> int:
    """The window of the analytics: a number of days that makes sense."""
    try:
        value = int(days)
    except (TypeError, ValueError):
        return 30
    return max(MIN_DAYS, min(value, MAX_DAYS))


def cache_stats(days: int = 30) -> dict:
    """What the prompt cache saved, over the last days.

    The numbers come from the usage log: the calls that were made, the ones
    the provider served from its cache, the tokens that were not charged
    again because of it, and what those tokens were worth.

    A brain that has not called a provider with a cache yet answers with
    zeros: the cache of a provider that does not have one saved nothing, and
    that is what the page says.
    """
    days = _window(days)
    summary = _safe(lambda: db.cache_summary(days=days), {}) or {}
    total = int(summary.get("total_requests", 0) or 0)
    hits = int(summary.get("cache_hits", 0) or 0)
    tokens = int(summary.get("tokens_saved", 0) or 0)

    by_model: list[dict] = []
    savings = 0.0
    for row in summary.get("by_model") or []:
        model = str(row.get("model") or "")
        model_tokens = int(row.get("tokens_saved", 0) or 0)
        savings += brain_cache.savings_usd(model_tokens, model)
        by_model.append({
            "model": model,
            "requests": int(row.get("requests", 0) or 0),
            "cache_hits": int(row.get("cache_hits", 0) or 0),
            "tokens_saved": model_tokens,
        })

    if not by_model and tokens:
        # The log knows the tokens but not the model that served them.
        savings = brain_cache.savings_usd(tokens)

    return {
        "days": days,
        "total_requests": total,
        "cache_hits": hits,
        "hit_rate_pct": round(hits * 100.0 / total, 1) if total else 0.0,
        "tokens_saved": tokens,
        "est_savings_usd": round(savings, 2),
        "by_model": by_model,
    }

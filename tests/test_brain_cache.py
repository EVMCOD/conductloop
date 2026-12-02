"""The caches of the brain, in their own module.

Two of them, and they are not the same kind of thing:

* the prompt cache — the provider keeps the stable part of a conversation
  (the system prompt and the task) and charges only for what is new. The
  markers that ask for it are set here.
* the models cache — which models an OpenAI-compatible server has, asked
  once and remembered for a minute.

Both used to live inside brain.py, next to the provider plumbing. They are
now ops_dashboard/brain_cache.py, and brain.py re-exports the names it had —
this file pins both halves of that move:

* the behaviour (what is marked, what is remembered, and for how long), and
* the compatibility of the re-exports, so no caller has to change.

Everything in here is generic on purpose: a server that exists nowhere, a
model called northwind-1, and no person.
"""
from __future__ import annotations

import pytest

from ops_dashboard import brain, brain_cache

# A server that is not there: the connection is refused, so nothing waits.
_NO_SERVER = "http://127.0.0.1:9/v1"


class _Clock:
    """A clock the test moves by hand."""

    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture()
def models_cache():
    """The models cache, empty before and after the test."""
    cache = brain_cache.MODELS_CACHE
    cache.clear()
    yield cache
    cache.clear()


# ── the move itself ───────────────────────────────────────────────────────

def test_the_caches_live_in_their_own_module():
    assert brain._cached_system is brain_cache._cached_system
    assert brain._mark_cache is brain_cache._mark_cache
    assert brain._OPENAI_MODELS_CACHE is brain_cache.MODELS_CACHE
    assert brain._OPENAI_MODELS_TTL == brain_cache.MODELS_TTL


def test_the_provider_asks_with_the_markers_of_the_module():
    # The Anthropic provider goes through the re-exported names on purpose:
    # a caller that swaps brain._cached_system has to be heard.
    globals_ = brain.AnthropicProvider._create.__globals__
    assert globals_["_cached_system"] is brain_cache._cached_system
    assert globals_["_mark_cache"] is brain_cache._mark_cache


def test_the_models_cache_is_the_one_the_provider_reads(models_cache):
    assert brain._OPENAI_MODELS_CACHE is models_cache


# ── the prompt cache ──────────────────────────────────────────────────────

def test_the_system_prompt_is_marked_for_the_cache():
    blocks = brain_cache._cached_system("you are an agent")
    assert blocks == [{"type": "text", "text": "you are an agent",
                       "cache_control": {"type": "ephemeral"}}]


def test_the_first_user_message_is_marked_for_the_cache():
    out = brain_cache._mark_cache([{"role": "user", "content": "the task"},
                                   {"role": "assistant", "content": "ok"}])
    assert out[0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert out[0]["content"][0]["text"] == "the task"
    # The rest is not marked: it changes on every turn.
    assert out[1] == {"role": "assistant", "content": "ok"}


def test_only_the_first_user_message_is_marked():
    out = brain_cache._mark_cache([{"role": "user", "content": "the task"},
                                   {"role": "user", "content": "the ledger"}])
    assert "cache_control" in out[0]["content"][0]
    assert "cache_control" not in out[1]["content"][0]


def test_a_message_that_is_already_blocks_keeps_its_shape():
    out = brain_cache._mark_cache([{"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "a", "content": "x"}]}])
    assert out[0]["content"][0]["type"] == "tool_result"
    assert "cache_control" not in out[0]["content"][0]


def test_no_user_message_leaves_the_conversation_alone():
    messages = [{"role": "assistant", "content": "ok"}]
    assert brain_cache._mark_cache(messages) == messages


def test_the_marker_of_one_turn_is_not_the_marker_of_the_next():
    # Every turn gets its own marker: a provider that changes the marker of
    # one turn must not change the marker of the next.
    first = brain_cache._cached_system("you are an agent")[0]["cache_control"]
    first["type"] = "changed"
    second = brain_cache._cached_system("you are an agent")[0]["cache_control"]
    assert second == {"type": "ephemeral"}


# ── the models cache ──────────────────────────────────────────────────────

def test_the_cache_remembers_what_it_was_told():
    cache = brain_cache.TTLCache(ttl=60)
    assert cache.get("northwind") == (False, None)
    cache.set("northwind", ["northwind-1"])
    assert cache.get("northwind") == (True, ["northwind-1"])


def test_an_empty_answer_is_remembered_too():
    # "asked, and the server said nothing" is not the same as "never asked":
    # a server that is down must not look like a server with no models.
    cache = brain_cache.TTLCache(ttl=60)
    cache.set("northwind", None)
    found, value = cache.get("northwind")
    assert found is True
    assert value is None


def test_what_expired_is_forgotten(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(brain_cache.time, "monotonic", clock)
    cache = brain_cache.TTLCache(ttl=60)
    cache.set("northwind", ["northwind-1"])

    clock.advance(59)
    assert cache.get("northwind") == (True, ["northwind-1"])

    clock.advance(2)
    assert cache.get("northwind") == (False, None)
    # And it is gone, not just hidden.
    assert len(cache) == 0


def test_clearing_forgets_everything():
    cache = brain_cache.TTLCache(ttl=60)
    cache.set("northwind", ["northwind-1"])
    cache.clear()
    assert cache.get("northwind") == (False, None)


def test_the_provider_reads_the_models_of_the_cache(models_cache):
    models_cache.set(_NO_SERVER, ["northwind-1"])
    provider = brain.OpenAIProvider(base_url=_NO_SERVER)
    # The server is not there: the answer comes from the cache.
    assert provider._server_models() == ["northwind-1"]
    assert provider.model == "northwind-1"


def test_a_server_that_cannot_be_asked_has_no_models(models_cache):
    provider = brain.OpenAIProvider(base_url=_NO_SERVER)
    assert provider._server_models() is None
    # The answer (there is none) is remembered, so the server is not asked
    # again on every call.
    assert models_cache.get(_NO_SERVER) == (True, None)


def test_without_a_base_url_there_is_no_server_to_ask():
    assert brain.OpenAIProvider(base_url="")._server_models() is None

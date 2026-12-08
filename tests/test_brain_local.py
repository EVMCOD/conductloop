"""The providers of this machine, in their own module.

Three pieces used to live inside brain.py, next to the resolution of which
provider to use:

* the protocol every provider speaks (``Provider`` and the pieces it needs:
  the shape of a tool-using turn in each API's dialect, the numbers of a
  call, and the rule that says when a failed call is worth one more try),
* the mock — the provider that needs no key and no network, which answers
  with the lines of the notes that match the question,
* Ollama — the provider that runs on this machine, and the helpers that ask
  it what it has.

They are now ops_dashboard/brain_local.py, and brain.py re-exports the names
they had — this file pins both halves of that move:

* the behaviour (what the protocol does, what the mock answers, what the
  local provider asks for), and
* the compatibility of the re-exports, so no caller has to change.

Everything in here is generic on purpose: a note about northwind, a model
called northwind-1, a person called alex, and no path of anybody's disk.
"""
from __future__ import annotations

import json
import urllib.request

import pytest

from ops_dashboard import brain, brain_local, i18n


@pytest.fixture(autouse=True)
def isolated_config(tmp_path, monkeypatch):
    """The language of the app lives in its configuration: the tests must not
    write to the real one."""
    monkeypatch.setattr(brain, "CONFIG_PATH", tmp_path / "config.json")
    i18n.set_locale("en")
    yield


class _Response:
    """The answer of the local server, as the mocked urllib returns it."""

    def __init__(self, payload: dict):
        self._payload = payload

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def _urlopen(payload: dict):
    """A mocked urllib.request.urlopen that answers with a payload."""
    def _mock(request, timeout=None):
        return _Response(payload)
    return _mock


def _system(*lines: str, title: str = "northwind") -> str:
    """A prompt with a context block, the way the prompt builders write it."""
    return (
        "You are the user's ops brain.\n\n"
        "Relevant context (cite with [N]):\n"
        f"[1] (obsidian) {title}\n"
        "content:\n"
        + "\n".join(lines)
        + "\n"
    )


# ── the move itself ───────────────────────────────────────────────────────

def test_the_protocol_and_the_local_providers_live_in_their_own_module():
    assert brain.Provider is brain_local.Provider
    assert brain.MockProvider is brain_local.MockProvider
    assert brain.OllamaProvider is brain_local.OllamaProvider


def test_brain_still_answers_to_the_names_it_always_had():
    # The routes, the team chat and the sessions reach for these names:
    # they are part of the app's surface.
    for name in ("Provider", "MockProvider", "OllamaProvider", "extract_usage",
                 "is_transient_error", "_retry_transient", "_attempt_gate",
                 "_openai_messages", "_openai_tools", "_anthropic_messages",
                 "ollama_base_url", "ollama_models", "ollama_pick", "_terms"):
        assert hasattr(brain, name), name


def test_the_mock_asks_with_the_names_of_the_module():
    assert brain.MockProvider.ask.__globals__["_matching_lines"] is brain_local._matching_lines
    assert brain.MockProvider.ask.__globals__["_answer_language"] is brain_local._answer_language


def test_the_local_provider_asks_with_the_names_of_the_module():
    assert brain.OllamaProvider.ask.__globals__["extract_usage"] is brain_local.extract_usage


def test_the_providers_that_need_a_key_ask_with_the_names_of_the_module():
    # The Anthropic provider lives in brain.py and goes through the
    # re-exported names on purpose: a caller that swaps brain.extract_usage
    # has to be heard.
    assert brain.AnthropicProvider.ask.__globals__["extract_usage"] is brain_local.extract_usage
    assert brain.AnthropicProvider.ask.__globals__["_anthropic_messages"] is brain_local._anthropic_messages


def test_the_default_of_the_local_one_is_the_one_of_the_module():
    # The brain keeps its own table of default models per provider; the local
    # one has its default next to the provider. The two must not drift.
    assert brain.DEFAULT_MODELS["ollama"] == brain_local.DEFAULT_OLLAMA_MODEL
    assert brain.RECOMMENDED_BASE_URLS["ollama"] == brain_local.DEFAULT_OLLAMA_BASE_URL


# ── the protocol every provider speaks ────────────────────────────────────

def test_the_two_local_providers_are_providers():
    assert issubclass(brain_local.MockProvider, brain_local.Provider)
    assert issubclass(brain_local.OllamaProvider, brain_local.Provider)


def test_a_provider_is_available_and_speaks_no_tools():
    provider = brain_local.Provider()
    assert provider.available() is True
    assert provider.supports_tools() is False
    assert provider.last_usage is None


def test_a_provider_has_no_answer_of_its_own():
    with pytest.raises(NotImplementedError):
        brain_local.Provider().ask("sys", [{"role": "user", "content": "hi"}])


class _One(brain_local.Provider):
    """A provider with one answer."""

    def ask(self, system: str, messages: list[dict], **kwargs) -> str:
        return "the answer"


def test_the_stream_of_a_provider_is_its_answer():
    assert list(_One().stream("sys", [])) == ["the answer"]


def test_a_provider_that_speaks_no_tools_answers_plainly():
    out = _One().ask_with_tools("sys", [{"role": "user", "content": "hi"}],
                                [{"name": "lookup", "description": "", "input_schema": {}}])
    assert out == "the answer"


def test_one_turn_of_a_tool_using_conversation_is_the_text_and_no_calls():
    out = _One().ask_step("sys", [{"role": "user", "content": "hi"}], [])
    assert out == {"text": "the answer", "tool_calls": []}


# ── the numbers of a call ─────────────────────────────────────────────────

def test_the_numbers_of_an_anthropic_call():
    assert brain_local.extract_usage({"input_tokens": 10, "output_tokens": 4}) == {
        "input_tokens": 10, "output_tokens": 4, "source": "input_output"}


def test_the_numbers_of_an_openai_call():
    assert brain_local.extract_usage({"prompt_tokens": 10, "completion_tokens": 4}) == {
        "input_tokens": 10, "output_tokens": 4, "source": "prompt_completion"}


def test_the_numbers_of_a_local_call():
    assert brain_local.extract_usage({"prompt_eval_count": 10, "eval_count": 4}) == {
        "input_tokens": 10, "output_tokens": 4, "source": "ollama_eval_count"}


def test_the_tokens_of_the_prompt_cache_are_reported_apart():
    usage = brain_local.extract_usage({"input_tokens": 10, "output_tokens": 4,
                                       "cache_read_input_tokens": 6,
                                       "cache_creation_input_tokens": 2})
    assert usage["cache_read_input_tokens"] == 6
    assert usage["cache_creation_input_tokens"] == 2


def test_a_call_that_only_counts_the_total_is_an_estimate():
    # "Only the total" is not the same as "the input was 0": the output is
    # the pricier side, so it is the one that is counted.
    usage = brain_local.extract_usage({"total_tokens": 9})
    assert usage["output_tokens"] == 9
    assert usage["split_estimated"] is True


def test_a_call_with_no_numbers_has_none():
    assert brain_local.extract_usage(None) is None
    assert brain_local.extract_usage({}) is None


def test_a_number_written_as_text_is_read_as_a_number():
    assert brain_local.extract_usage({"prompt_tokens": "7", "completion_tokens": None}) == {
        "input_tokens": 7, "output_tokens": 0, "source": "prompt_completion"}


def test_a_flag_is_not_a_number():
    # A flag is not a count: the input is counted as nothing.
    usage = brain_local.extract_usage({"input_tokens": True, "output_tokens": 4})
    assert usage == {"input_tokens": 0, "output_tokens": 4, "source": "input_output"}


# ── the shape of a turn, in each API's dialect ────────────────────────────

def test_the_conversation_in_the_shape_the_openai_api_takes():
    messages = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "calling", "tool_calls": [
            {"id": "1", "name": "lookup", "args": {"q": "northwind"}}]},
        {"role": "tool", "tool_call_id": "1", "content": "the answer"},
    ]
    out = brain_local._openai_messages(messages)
    call = out[1]["tool_calls"][0]["function"]
    assert call["name"] == "lookup"
    assert call["arguments"] == '{"q": "northwind"}'
    assert out[2] == {"role": "tool", "tool_call_id": "1", "content": "the answer"}


def test_the_tools_in_the_shape_the_openai_api_takes():
    native = {"type": "function", "function": {"name": "lookup", "description": "d",
                                               "parameters": {"type": "object"}}}
    assert brain_local._openai_tools([native]) == [native]
    # A tool written the Anthropic way is translated, not dropped.
    assert brain_local._openai_tools([{"name": "lookup", "description": "d",
                                       "input_schema": {"type": "object"}}]) == [
        {"type": "function", "function": {"name": "lookup", "description": "d",
                                          "parameters": {"type": "object"}}}]


def test_the_results_of_one_turn_travel_together_in_the_anthropic_shape():
    messages = [
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "1", "name": "lookup", "args": {}}]},
        {"role": "tool", "tool_call_id": "1", "content": "the answer"},
    ]
    out = brain_local._anthropic_messages(messages)
    assert out[0]["content"][0]["type"] == "tool_use"
    # The results of one turn go in ONE user message.
    assert [m["role"] for m in out] == ["assistant", "user"]
    assert out[1]["content"][0]["type"] == "tool_result"


# ── when a failed call is worth one more try ─────────────────────────────

@pytest.mark.parametrize("raw", ["read timeout", "Connection refused",
                                 "503 service unavailable", "529 overloaded"])
def test_a_transient_failure_is_worth_another_try(raw):
    assert brain_local.is_transient_error(RuntimeError(raw))


@pytest.mark.parametrize("raw", ["401 invalid_api_key", "429 rate_limit_error",
                                 "402 insufficient_balance"])
def test_a_refusal_is_not_worth_another_try(raw):
    assert not brain_local.is_transient_error(RuntimeError(raw))


def test_a_transient_failure_is_retried_once(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _s: None)
    calls: list[int] = []

    @brain_local._retry_transient
    def _ask() -> str:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("503 service unavailable")
        return "the answer"

    assert _ask() == "the answer"
    assert len(calls) == 2


def test_a_refusal_is_not_retried(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _s: None)
    calls: list[int] = []

    @brain_local._retry_transient
    def _ask() -> str:
        calls.append(1)
        raise RuntimeError("401 invalid_api_key")

    with pytest.raises(RuntimeError):
        _ask()
    assert len(calls) == 1


def test_the_gate_is_offered_the_retry_before_it_happens(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _s: None)
    seen: list[Exception] = []

    @brain_local._retry_transient
    def _ask() -> str:
        raise RuntimeError("503 service unavailable")

    token = brain_local._attempt_gate.set(seen.append)
    try:
        with pytest.raises(RuntimeError):
            _ask()
    finally:
        brain_local._attempt_gate.reset(token)
    assert len(seen) == 1


def test_the_gate_stops_the_sdk_clients_from_retrying_behind_its_back():
    assert brain_local._sdk_retry_kwargs() == {}
    token = brain_local._attempt_gate.set(lambda e: None)
    try:
        assert brain_local._sdk_retry_kwargs() == {"max_retries": 0}
    finally:
        brain_local._attempt_gate.reset(token)


# ── the mock: no key, no network ──────────────────────────────────────────

def test_the_mock_needs_no_key_and_no_network():
    provider = brain_local.MockProvider()
    assert provider.available() is True
    assert provider.last_usage is None
    assert provider.model is None


def test_the_mock_can_be_given_a_model_label():
    assert brain_local.MockProvider(model="northwind-1").model == "northwind-1"


def test_the_mock_quotes_the_line_that_matches_the_question():
    out = brain_local.MockProvider().ask(
        _system("Alex decided to keep the yearly plan as the default."),
        [{"role": "user", "content": "what did alex decide about the yearly plan?"}])
    assert "**northwind** [1]" in out
    assert "> Alex decided to keep the yearly plan as the default." in out
    assert "Credentials" in out  # and how to get a written answer


def test_the_mock_says_so_when_nothing_matches():
    out = brain_local.MockProvider().ask(
        _system("Alex decided to keep the yearly plan as the default."),
        [{"role": "user", "content": "what is the weather on Mars?"}])
    assert "nothing in your notes matches" in out


def test_the_mock_answers_in_the_language_of_the_app():
    # The app speaks the language the person chose, not the one of the
    # question: this answer is the first thing a first run shows.
    i18n.set_locale("es")
    out = brain_local.MockProvider().ask(
        _system("Alex decided to keep the yearly plan as the default."),
        [{"role": "user", "content": "what did alex decide?"}])
    assert "No hay ninguna clave de IA" in out
    assert "Credenciales" in out


def test_the_mock_answers_in_english_when_the_app_is_in_english():
    i18n.set_locale("en")
    out = brain_local.MockProvider().ask(
        _system("Alex decided to keep the yearly plan as the default."),
        [{"role": "user", "content": "what did alex decide?"}])
    assert "No AI key is set up" in out


# ── the local one ─────────────────────────────────────────────────────────

def test_the_local_provider_listens_on_the_loopback():
    provider = brain_local.OllamaProvider(model="northwind-1")
    assert provider.base_url == "http://127.0.0.1:11434"
    assert provider.name == "ollama"
    assert provider.supports_tools() is True


def test_the_local_provider_falls_back_to_its_default_model(monkeypatch):
    monkeypatch.setattr(brain_local.OllamaProvider, "_pick_best_local_model",
                        staticmethod(lambda *a, **k: None))
    assert brain_local.OllamaProvider().model == brain_local.DEFAULT_OLLAMA_MODEL


def test_the_local_provider_picks_the_biggest_model_it_has(monkeypatch):
    models = [
        {"name": "northwind:1b", "size": 1000, "details": {"family": "llama"}},
        {"name": "northwind:14b", "size": 9000, "details": {"family": "llama"}},
        {"name": "northwind:embed", "size": 9000, "details": {"family": "llama"}},
        {"name": "other:7b", "size": 5000, "details": {"family": "gpt2"}},
    ]
    monkeypatch.setattr(urllib.request, "urlopen", _urlopen({"models": models}))
    # The biggest chat-capable one: not the embedding model, not the one of a
    # family the brain cannot talk to.
    assert brain_local.OllamaProvider._pick_best_local_model() == "northwind:14b"


def test_the_models_of_a_local_server_that_is_not_there(monkeypatch):
    def _refused(request, timeout=None):
        raise ConnectionRefusedError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", _refused)
    # Ollama not being there is an answer, not an error.
    assert brain_local.ollama_models() == []
    assert brain_local.ollama_pick() == ""


def test_the_models_of_a_local_server(monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", _urlopen(
        {"models": [{"name": "northwind-1"}, {"name": ""}]}))
    assert brain_local.ollama_models() == ["northwind-1"]


def test_where_the_local_server_listens(monkeypatch):
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    assert brain_local.ollama_base_url() == "http://127.0.0.1:11434"
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:1234/")
    assert brain_local.ollama_base_url() == "http://127.0.0.1:1234"


def test_the_local_provider_answers_with_the_numbers_of_the_call(monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", _urlopen(
        {"message": {"content": "the answer"},
         "prompt_eval_count": 11, "eval_count": 4}))
    provider = brain_local.OllamaProvider(model="northwind-1")
    assert provider.ask("sys", [{"role": "user", "content": "hi"}]) == "the answer"
    assert provider.last_usage == {"input_tokens": 11, "output_tokens": 4,
                                    "source": "ollama_eval_count"}

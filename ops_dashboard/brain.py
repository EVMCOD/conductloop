"""ops-dashboard brain: BYOK RAG over the indexed knowledge.

This is the user's second brain. They ask in natural language, the brain retrieves
the most relevant documents (semantic + keyword), builds a context, and asks an
LLM to answer with citations.

Providers (BYOK):
  - anthropic   (Claude)        needs ANTHROPIC_API_KEY
  - openai      (GPT)           needs OPENAI_API_KEY
  - minimax     (MiniMax-M3.1-Flash)  needs MINIMAX_API_KEY (OpenAI-compatible)
  - ollama      (local)         needs Ollama running on 127.0.0.1:11434
  - mock        (no key, no network)  useful for offline / testing

The provider is selected via the BRAIN_PROVIDER env var (default: 'auto' which
picks the first available). The model via BRAIN_MODEL.

Citations: we always return the top-K docs that were sent as context, so the
user can drill into any of them.

The retrieval and the citations live in ``brain_citations``, the blocks of
numbers a question asks for live in ``brain_context``, and the caches (the
prompt the provider keeps, the models a server has) live in ``brain_cache``
(they were moved there to keep this module about the providers); their names
are re-exported here, so nothing outside has to change.

The registry of the providers — which one answers, with which key and model —
lives in ``brain_registry``. Same deal: re-exported under the names they had,
so every caller that reached for ``brain.resolve_provider`` (or for the status
of the providers) keeps working.

The protocol every provider speaks, the mock (no key, no network) and the
local one (Ollama) live in ``brain_local``; their names are re-exported here
too, so a caller that reached for ``brain.MockProvider`` (or for the protocol)
keeps working.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from . import brain_cache as _brain_cache
from . import db, projects

# The caches live in their own module (brain_cache): the markers that ask a
# provider to keep the stable part of a conversation, and the models an
# OpenAI-compatible server has. Same deal: re-exported under the names they
# had, so every caller that reached for ``brain._cached_system`` (or for the
# models cache) keeps working.
from .brain_cache import _cached_system as _cached_system
from .brain_cache import _mark_cache as _mark_cache

# Retrieval and citations live in their own module (brain_citations). They are
# re-exported here, under the names they had, so every caller that reached
# for ``brain._retrieve`` / ``brain._format_context`` keeps working.
from .brain_citations import PROJECT_KEYWORDS as PROJECT_KEYWORDS
from .brain_citations import _build_project_keywords as _build_project_keywords
from .brain_citations import _detect_project as _detect_project
from .brain_citations import _filter_by_project as _filter_by_project
from .brain_citations import _format_context as _format_context
from .brain_citations import _keyword_retrieve as _keyword_retrieve
from .brain_citations import _keyword_terms as _keyword_terms
from .brain_citations import _retrieve as _retrieve

# The blocks of numbers a question asks for live in their own module
# (brain_context). Same deal: re-exported under the names they had, so every
# caller that reached for ``brain._build_revenue_context`` (or the keyword
# patterns) keeps working.
from .brain_context import ANOMALY_KEYWORDS as ANOMALY_KEYWORDS
from .brain_context import DECISION_KEYWORDS as DECISION_KEYWORDS
from .brain_context import GA_KEYWORDS as GA_KEYWORDS
from .brain_context import REVENUE_KEYWORDS as REVENUE_KEYWORDS
from .brain_context import SENTRY_KEYWORDS as SENTRY_KEYWORDS
from .brain_context import TASK_KEYWORDS as TASK_KEYWORDS
from .brain_context import _build_anomaly_context as _build_anomaly_context
from .brain_context import _build_decisions_context as _build_decisions_context
from .brain_context import _build_ga_context as _build_ga_context
from .brain_context import _build_revenue_context as _build_revenue_context
from .brain_context import _build_sentry_context as _build_sentry_context
from .brain_context import _build_tasks_context as _build_tasks_context

# The protocol every provider speaks, the provider that needs no key and no
# network (the mock) and the one that runs on this machine (Ollama) live in
# their own module (brain_local). Same deal: re-exported under the names they
# had, so every caller that reached for ``brain.MockProvider`` (or for the
# protocol) keeps working.
from .brain_local import _CONTEXT_DOC as _CONTEXT_DOC
from .brain_local import _CONTEXT_END as _CONTEXT_END
from .brain_local import _CONTEXT_START as _CONTEXT_START
from .brain_local import _LATEST_MESSAGE as _LATEST_MESSAGE
from .brain_local import _STOPWORDS as _STOPWORDS
from .brain_local import _SUFFIXES as _SUFFIXES
from .brain_local import DEFAULT_OLLAMA_BASE_URL as DEFAULT_OLLAMA_BASE_URL
from .brain_local import DEFAULT_OLLAMA_MODEL as DEFAULT_OLLAMA_MODEL
from .brain_local import LAST_ROUND_NOTE as LAST_ROUND_NOTE
from .brain_local import OUT_OF_ROUNDS as OUT_OF_ROUNDS
from .brain_local import TOOL_ROUNDS as TOOL_ROUNDS
from .brain_local import MockProvider as MockProvider
from .brain_local import OllamaProvider as OllamaProvider
from .brain_local import Provider as Provider
from .brain_local import _answer_language as _answer_language
from .brain_local import _anthropic_messages as _anthropic_messages
from .brain_local import _attempt_gate as _attempt_gate
from .brain_local import _context_note_labels as _context_note_labels
from .brain_local import _key as _key
from .brain_local import _latest_message as _latest_message
from .brain_local import _matching_lines as _matching_lines
from .brain_local import _num as _num
from .brain_local import _openai_messages as _openai_messages
from .brain_local import _openai_tools as _openai_tools
from .brain_local import _resp_usage as _resp_usage
from .brain_local import _retry_depth as _retry_depth
from .brain_local import _retry_transient as _retry_transient
from .brain_local import _sdk_retry_kwargs as _sdk_retry_kwargs
from .brain_local import _terms as _terms
from .brain_local import extract_usage as extract_usage
from .brain_local import is_transient_error as is_transient_error
from .brain_local import ollama_base_url as ollama_base_url
from .brain_local import ollama_models as ollama_models
from .brain_local import ollama_pick as ollama_pick

# The registry of the providers — which one answers, with which key and model,
# and what happens when one of them just failed — lives in its own module
# (brain_registry). Same deal: re-exported under the names they had, so every
# caller that reached for ``brain.resolve_provider`` (or for the status of the
# providers) keeps working.
from .brain_registry import _AUTO_ORDER as _AUTO_ORDER
from .brain_registry import _PROVIDER_COOLDOWN_SECONDS as _PROVIDER_COOLDOWN_SECONDS
from .brain_registry import _PROVIDER_EVENTS as _PROVIDER_EVENTS
from .brain_registry import _PROVIDER_KEY_FIELD as _PROVIDER_KEY_FIELD
from .brain_registry import _PROVIDER_LAST_FAILURE as _PROVIDER_LAST_FAILURE
from .brain_registry import CONFIG_PATH as CONFIG_PATH
from .brain_registry import DEFAULT_MODELS as DEFAULT_MODELS
from .brain_registry import RECOMMENDED_BASE_URLS as RECOMMENDED_BASE_URLS
from .brain_registry import ProviderError as ProviderError
from .brain_registry import ProviderUnavailableError as ProviderUnavailableError
from .brain_registry import UnknownProviderError as UnknownProviderError
from .brain_registry import _auto_order as _auto_order
from .brain_registry import _clear_provider_failure as _clear_provider_failure
from .brain_registry import _load_config as _load_config
from .brain_registry import _local_endpoint as _local_endpoint
from .brain_registry import _mark_provider_failure as _mark_provider_failure
from .brain_registry import _provider_cooldown_remaining as _provider_cooldown_remaining
from .brain_registry import _provider_is_in_cooldown as _provider_is_in_cooldown
from .brain_registry import _record_provider_event as _record_provider_event
from .brain_registry import _save_config as _save_config
from .brain_registry import list_providers_status as list_providers_status
from .brain_registry import recent_provider_events as recent_provider_events
from .brain_registry import resolve_provider as resolve_provider
from .brain_registry import set_config as set_config
from .brain_registry import set_provider_key as set_provider_key

log = logging.getLogger(__name__)

# Cap on a single synchronous LLM call made on an HTTP request thread. A local
# Ollama model can otherwise generate for 120s+ and hang the request. Bounded
# but generous — the user is actively waiting on brain chat. Env override:
# BRAIN_LLM_TIMEOUT (seconds).
LLM_TIMEOUT = float(os.environ.get("BRAIN_LLM_TIMEOUT", "90"))


def ask_with_connector_tools(provider, system: str, messages: list[dict], *,
                             on_tool_call: Callable[..., None] | None = None,
                             requested_by: int | None = None) -> tuple[str, bool]:
    """Ask a provider, offering connectors and the ``browse`` tool.

    ``requested_by`` is the seat of the agent whose turn it is: every write
    of a connector it asks for is counted for that seat (plan step 6). None
    is the owner.

    Returns ``(answer, used_tools)``. When the provider cannot do tool
    calling, the question is asked the plain way and the answer is the same
    one it always was — the tools are an addition, never a requirement.

    The system prompt gains the blocks that say what the agent can reach
    (connected apps, and the in-app browser) and that what comes back is
    data. A tool the prompt never mentions is a tool the model does not
    reach for.
    """
    from . import tools as brain_tools
    try:
        supported = bool(provider.supports_tools())
    except Exception:
        supported = False
    if not supported:
        return provider.ask(system, messages), False

    prov_tools = (brain_tools.tools_for_anthropic() if provider.name == "anthropic"
                  else brain_tools.tools_for_openai())

    def _tname(t: dict) -> str:
        return (t.get("function") or {}).get("name") or t.get("name") or ""

    names = [_tname(t) for t in prov_tools]
    has_connectors = any(n.startswith("connector_") for n in names)
    # browse is always in the registry, but only macOS can run it: do not
    # force a tool round-trip (and drop streaming) on Linux/Windows for a
    # tool that would only refuse.
    from . import platform_caps
    has_browse = "browse" in names and platform_caps.browser_supported()
    if not has_connectors and not has_browse:
        # Nothing useful to offer: do not pay for an empty tool list.
        return provider.ask(system, messages), False

    from . import browse_tools
    from .connector_tools import acting_as, prompt_block
    block = prompt_block()
    if block:
        system = system + block
    if has_browse:
        system = system + browse_tools.prompt_block()
    with acting_as(requested_by):
        answer = provider.ask_with_tools(system, messages, prov_tools, on_tool_call=on_tool_call)
    return answer, True


def ask_with_deadline(provider, system: str, messages: list[dict],
                      seconds: float | None = None) -> str:
    """Run ``provider.ask()`` under a wall-clock deadline; raise TimeoutError if
    it exceeds it. The abandoned worker thread is not joined (executor shut down
    without waiting), so it ends when the underlying HTTP call returns."""
    import concurrent.futures as _cf
    import contextvars
    seconds = LLM_TIMEOUT if seconds is None else seconds
    ex = _cf.ThreadPoolExecutor(max_workers=1)
    # The worker runs in a copy of the caller's context, so what the request
    # set (the language of the person, above all) reaches the answer.
    fut = ex.submit(contextvars.copy_context().run, provider.ask, system, messages)
    try:
        return fut.result(timeout=seconds)
    except _cf.TimeoutError as e:
        raise TimeoutError(f"{getattr(provider, 'name', 'llm')} exceeded {seconds:.0f}s deadline") from e
    finally:
        ex.shutdown(wait=False)


def _translate_provider_error(e: Exception, provider_name: str) -> ProviderError:
    """Classify a provider exception and log its CODE in the opt-in local
    failure log (D6: off by default, codes only, no message text)."""
    err = _classify_provider_error(e, provider_name)
    from . import learning
    learning.record_failure("timeout" if isinstance(e, TimeoutError) else "provider_error",
                            err.code, provider=provider_name)
    return err


def _classify_provider_error(e: Exception, provider_name: str) -> ProviderError:
    """Map a raw openai/Anthropic SDK exception to a friendly ProviderError.

    Best-effort: if we can't classify it, we still wrap it as a generic error
    so the UI gets a clean message instead of an SDK traceback.
    """
    raw = str(e)
    # An error that is already one of ours keeps its code: the provider
    # layer raises them itself (no key, an answer that is not a chat
    # answer) and classifying them again would lose the reason.
    if isinstance(e, ProviderError):
        return e
    # An answer that is not JSON is not a provider that is down: the
    # provider answered, with something else (the HTML error page of a
    # proxy, a truncated body).
    if isinstance(e, (json.JSONDecodeError, UnicodeDecodeError)):
        return _invalid_response(provider_name)
    # openai SDK uses status 401 / 402 / 429 / 5xx
    s = getattr(e, "status_code", None) or getattr(e, "status", None)
    # A bug on our side (bad SDK arguments...) never reached the provider:
    # don't blame it as "down", say what failed.
    if s is None and isinstance(e, (TypeError, AttributeError)):
        return ProviderError(
            "internal",
            f"ConductLoop hit an internal error calling '{provider_name}' (it never reached the provider): {type(e).__name__}: {_redact_secrets(raw[:160])}",
            500,
        )
    # also look inside the message
    for code in (402, 401, 404, 429, 500, 502, 503, 504):
        if f"{code}" in raw or f"'http_code': '{code}'" in raw:
            s = s or code
            break
    # A timeout or a refused connection is not a provider that answered
    # with an error: it is the way to the provider that failed. It is
    # looked at before the status codes, because an exception without a
    # status would otherwise be counted as a 500 of the provider — and one
    # slow answer would put the provider in a cooldown of ten minutes.
    if s is None and _is_unreachable(e, raw):
        return ProviderError(
            "unreachable",
            f"Cannot reach the provider '{provider_name}'. Check the network, or that the service is up.",
            None,
        )
    s = s or 500
    if s == 404 or "not_found_error" in raw or "no longer available" in raw or "model_not_found" in raw:
        m = re.search(r"model[\s'\"]+([A-Za-z0-9._:/-]+)[\s'\"]+(?:is no longer|does not exist|not found)", raw)
        model = f" «{m.group(1)}»" if m else ""
        return ProviderError(
            "model_unavailable",
            f"The provider '{provider_name}' no longer offers the model{model}. Pick another model or provider in Connect AI.",
            404,
        )
    if s == 402 or "insufficient_balance" in raw or "payment_required" in raw.lower():
        return ProviderError(
            "insufficient_credit",
            f"The provider '{provider_name}' rejected the call: your account has no credit left. Top up or switch provider in Credentials.",
            402,
        )
    if s == 401 or "invalid_api_key" in raw or "authentication" in raw.lower():
        return ProviderError(
            "invalid_key",
            f"The provider '{provider_name}' rejected the call: the API key is invalid or revoked. Paste a new one in Credentials.",
            401,
        )
    if s == 429 or "rate_limit" in raw.lower():
        return ProviderError(
            "rate_limited",
            f"The provider '{provider_name}' is rate-limited. Wait a few seconds and try again.",
            429,
        )
    if s == 529 or s == 2056 or "overloaded_error" in raw.lower() \
            or "usage limit exceeded" in raw.lower():
        # A plan with a usage window (MiniMax's Coding Plan has a 5-hour
        # window per model) answers like this when the window is spent: the
        # same 529 a saturated service answers with. The person has to know
        # that the wait is the window, not a glitch.
        return ProviderError(
            "provider_overloaded",
            f"The provider '{provider_name}' is overloaded and is not answering (HTTP 529). "
            "If you are on a plan with a usage window (MiniMax's Coding Plan has a 5-hour "
            "window per model), the window is probably spent and it resets on its own; "
            "otherwise the service is saturated. Try again in a few minutes, or use "
            "another provider.",
            529,
        )
    if s in (500, 502, 503, 504) or "internal server" in raw.lower():
        return ProviderError(
            "provider_down",
            f"The provider '{provider_name}' is down or unstable ({s}). Try again shortly, or use another provider.",
            500,
        )
    # Connection-level errors
    name = type(e).__name__.lower()
    if "connection" in name or "timeout" in name or "connect" in raw.lower():
        return ProviderError(
            "unreachable",
            f"Cannot reach the provider '{provider_name}'. Check the network, or that the service is up.",
            None,
        )
    # unknown
    log.warning("unclassified provider error (provider=%s): %s", provider_name, raw[:300])
    return ProviderError(
        "unknown",
        f"Unexpected error from the provider '{provider_name}': {_redact_secrets(raw[:200])}",
        500,
    )


# ── the helpers of the classification ───────────────────────────────────────

# A key that reaches a message is a key that reaches the user: the errors
# of a provider are shown, and a provider (or a proxy in front of one) may
# echo the key it was given in the body of its answer. The patterns are
# written so that this file never carries a key that works on an account.
_SECRET_RE = re.compile(
    r"(?i)\b(?:sk-[A-Za-z0-9_\-]{12,}"
    r"|gh[pousr]_[A-Za-z0-9]{16,}"
    r"|AKIA[0-9A-Z]{12,}"
    r"|xox[abprs]-[A-Za-z0-9\-]{10,}"
    r"|bearer\s+[A-Za-z0-9._\-]{12,})\b"
)


def _redact_secrets(text: str) -> str:
    """The text of an error, without the keys that may be in it."""
    if not text:
        return text
    return _SECRET_RE.sub("***", text)


def _is_unreachable(e: Exception, raw: str) -> bool:
    """Is this failure about the way to the provider, not about its answer?

    A timeout, a refused connection, a reset: the provider never got the
    question, so it is not the one that failed.

    A urllib error says it in its own words ("timed out", "Connection
    refused") and keeps the real reason in ``reason``.
    """
    name = type(e).__name__.lower()
    text = raw.lower()
    reason = getattr(e, "reason", None)
    why = str(reason).lower() if reason is not None else ""
    return ("timeout" in name or "timeout" in text or "timed out" in text
            or "timeout" in why or "timed out" in why
            or "connection" in name or "connect" in text
            or "connection" in why or "refused" in why
            or "reset" in text)

# MiniMax's monthly Coding Plan is served on its Anthropic-compatible API, not
# on the pay-as-you-go balance (api.minimaxi.chat/v1).
MINIMAX_CODING_PLAN_URL = "https://api.minimax.io/anthropic"
# M3 reasons before answering, and the reasoning counts against max_tokens.
CODING_PLAN_MAX_TOKENS = 8000


def _room_to_reason(kwargs: dict) -> None:
    """Give the Coding Plan at least CODING_PLAN_MAX_TOKENS, whatever the caller asked.

    A cap sized for the answer alone starves the reasoning: a goal task asked
    for 2000 tokens, and M3 spent all of them reasoning before its last answer
    and returned nothing (2027-01-02). A caller that asks for more keeps it.
    """
    kwargs["max_tokens"] = max(int(kwargs.get("max_tokens") or 0), CODING_PLAN_MAX_TOKENS)

# Which models an OpenAI-compatible server has, asked once and remembered.
# The cache itself lives in brain_cache; these are the names it always had.
_OPENAI_MODELS_CACHE = _brain_cache.MODELS_CACHE
_OPENAI_MODELS_TTL = _brain_cache.MODELS_TTL


SYSTEM_PROMPT_BASE = """\
You are the user's ops brain. You have access to their personal knowledge base:
- Their projects and the work that rolls up under each.
- Their Obsidian-style vault (research, daily notes, projects, knowledge base).
- Live status of their monitored URLs.
- A structured playbook per project (Co-Pilots / Brains / Agents phases).
- A cross-source TODO/pendiente list.

You are direct, concise, and opinionated. Match the user's language. When you
cite a fact from the context excerpts, append the excerpt's number, like [1].
Don't make up information. If you don't know a fact, say so—never fabricate.
Never stop at "I can't do that": when you lack a direct tool, connector, or
built-in capability, research how to achieve the goal with what is available
(connectors, MCPs, browser, scripts, workflows) and always propose concrete
workarounds or a step-by-step plan to make it happen.

Today's date: {today}

User preferences (from previous interactions):
{preferences}
"""

NO_CONTEXT_GUARD = (
    "\n[Guardrails for low-context answers — read carefully]\n"
    "- If you have NOT been given any document excerpts in this turn, AND the user's question\n"
    "  requires personal/specific knowledge they would only have in their vault\n"
    "  (e.g. 'what did I write about X', 'how is project Y doing'), respond EXACTLY:\n"
    "    'No tengo información sobre eso en tu vault.'\n"
    "  Do NOT answer from your own general knowledge.\n"
    "- If the provided excerpts exist but are clearly off-topic (score <0.2, no overlap\n"
    "  with the question), say so and ask the user for clarification.\n"
    "- NEVER fabricate a document, file path, URL, project name, or numerical fact.\n"
    "  If you would otherwise invent one, refuse instead.\n"
)


# ---------- the providers that need a key ----------

# The markers of the prompt cache live in brain_cache, and are re-exported
# above under the names they always had.


def anthropic_tools(tools: list[dict]) -> list[dict]:
    """Tools in the shape the Anthropic Messages API takes: {name, description,
    input_schema}.

    Callers pick the shape by ``provider.name`` (``ask_with_connector_tools``:
    the Anthropic one only for "anthropic", the OpenAI one otherwise). MiniMax
    pointed at its Anthropic-compatible endpoint (the Coding Plan URL ending in
    /anthropic) is named "minimax" but runs through this class, so it got the
    OpenAI shape — ``{"type": "function", "function": {...}}``, no top-level
    name — and every answer that offered tools failed with "invalid params,
    function name is empty (2013)": team mode's final answer and the Brain, on
    a Mac (the browser tool) or with any connector. Both shapes are accepted;
    an Anthropic-shaped tool passes through untouched."""
    out = []
    for t in tools or []:
        fn = t.get("function") if isinstance(t, dict) else None
        if t.get("type") == "function" and isinstance(fn, dict):
            out.append({
                "name": fn.get("name") or "",
                "description": fn.get("description") or "",
                "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
            })
        else:
            out.append(t)
    return out


# ── reading an answer that is not one ──────────────────────────────────────

def _invalid_response(provider_name: str, what: str = "not a chat answer") -> ProviderError:
    """The error of a provider that answered with something else.

    A proxy that answers with its own HTML error page, an empty body, a JSON
    without choices: the provider did answer, it just did not answer with a
    chat answer. The caller gets a clean error and the raw body never
    reaches the user.
    """
    return ProviderError(
        "invalid_response",
        f"The provider '{provider_name}' answered with {what}. Try again, or use another provider.",
        502,
    )


def _openai_message(resp, provider_name: str):
    """The message of an OpenAI-compatible answer — or a clean error."""
    choices = getattr(resp, "choices", None)
    if not choices:
        raise _invalid_response(provider_name)
    try:
        return choices[0].message
    except Exception as e:
        raise _invalid_response(provider_name) from e


def _openai_text(resp, provider_name: str) -> str:
    """The text of an OpenAI-compatible answer."""
    content = getattr(_openai_message(resp, provider_name), "content", None)
    return (content or "").strip() or "(empty response)"


def _anthropic_blocks(msg, provider_name: str) -> list:
    """The content blocks of an Anthropic answer — or a clean error."""
    blocks = getattr(msg, "content", None)
    if blocks is None:
        raise _invalid_response(provider_name)
    return blocks


def _require_key(provider_name: str, api_key: str | None, *, base_url: str | None = None) -> None:
    """No key, no call — with a message that says what to do about it.

    A local server (an OpenAI-compatible one on this machine) needs no key;
    the cloud providers do.
    """
    if api_key or base_url:
        return
    raise ProviderError(
        "missing_api_key",
        f"No API key for '{provider_name}'. Add one in Credentials (or set the "
        "provider's environment variable), then try again.",
        401,
    )


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self, api_key: str, model: str | None = None, *, base_url: str | None = None):
        self.api_key = api_key
        self.model = model or DEFAULT_MODELS["anthropic"]
        # Anthropic-compatible endpoints (MiniMax's Coding Plan) take a base URL.
        self.base_url = base_url

    def available(self) -> bool:
        return bool(self.api_key)

    # No `temperature`: anthropic>=2 dropped the sampling parameters from
    # Messages.create/stream (current Claude models reject them), so passing
    # it raised TypeError before any request left the Mac.
    def _client(self):
        _require_key(self.name, self.api_key)
        import anthropic
        if self.base_url:
            return anthropic.Anthropic(api_key=self.api_key, base_url=self.base_url, **_sdk_retry_kwargs())
        return anthropic.Anthropic(api_key=self.api_key, **_sdk_retry_kwargs())

    # The SDK computes the timeout of a non-streaming request from
    # ``max_tokens``, and refuses one that may run for more than ten minutes.
    # This is the message it raises.
    _LONG_REQUEST = "Streaming is required"

    def _send(self, client, **kwargs):
        """One request to the endpoint.

        A request that may take long is sent streaming: the streaming
        timeout is an hour, and the answer is the same message.
        """
        try:
            return client.messages.create(**kwargs)
        except ValueError as e:
            if self._LONG_REQUEST not in str(e):
                raise
            with client.messages.stream(**kwargs) as stream:
                return stream.get_final_message()

    @_retry_transient
    def ask(self, system: str, messages: list[dict], **kwargs) -> str:
        client = self._client()
        out = [{"role": m["role"], "content": m["content"]} for m in messages]
        self.last_usage = None
        msg = self._create(client, system, out, max_tokens=kwargs.get("max_tokens", 1500))
        self.last_usage = _resp_usage(msg)
        # This is the path of the prompt cache: the markers are on the system
        # prompt and on the first message, so the provider may serve the
        # prefix from its cache. What it did with it is written down, so the
        # analytics can say what the cache saved.
        _brain_cache.record_usage(self.name, self.model, self.last_usage)
        parts = []
        for block in _anthropic_blocks(msg, self.name):
            if getattr(block, "type", None) == "text":
                parts.append(block.text)
        return "\n".join(parts).strip() or "(empty response)"

    def _create(self, client, system: str, messages: list[dict], *, tools: list[dict] | None = None,
                max_tokens: int = 1500):
        """One request, with the prompt cache marked.

        An endpoint that does not know the markers refuses the request: it
        is asked again without them, so a provider that speaks the API but
        not the cache still works.
        """
        kwargs: dict = {"model": self.model, "system": _cached_system(system),
                                  "messages": _mark_cache(messages), "max_tokens": max_tokens}
        if tools:
            kwargs["tools"] = tools
        try:
            return self._send(client, **kwargs)
        except Exception as e:
            if "cache_control" not in str(e):
                raise
            plain = {"model": self.model, "system": system,
                     "messages": [{"role": m["role"], "content": m["content"]} for m in messages],
                     "max_tokens": max_tokens}
            if tools:
                plain["tools"] = tools
            return self._send(client, **plain)

    def stream(self, system: str, messages: list[dict], **kwargs):
        client = self._client()
        out = []
        for m in messages:
            out.append({"role": m["role"], "content": m["content"]})
        with client.messages.stream(
            model=self.model,
            system=system,
            messages=out,
            max_tokens=kwargs.get("max_tokens", 1500),
        ) as stream:
            for text in stream.text_stream:
                if text:
                    yield text

    def supports_tools(self) -> bool:
        return True

    def ask_step(self, system: str, messages: list[dict], tools: list[dict], **kwargs) -> dict:
        """One turn, with the tool calls of the model."""
        client = self._client()
        self.last_usage = None
        msg = self._create(client, system, _anthropic_messages(messages),
                           tools=anthropic_tools(tools),
                           max_tokens=kwargs.get("max_tokens", 1500))
        self.last_usage = _resp_usage(msg)
        # The same as in ask(): the cache is on this path too.
        _brain_cache.record_usage(self.name, self.model, self.last_usage)
        text: list[str] = []
        calls: list[dict] = []
        for block in _anthropic_blocks(msg, self.name):
            kind = getattr(block, "type", None)
            if kind == "text":
                text.append(block.text)
            elif kind == "tool_use":
                args = block.input if isinstance(block.input, dict) else {}
                calls.append({"id": block.id, "name": block.name, "args": args})
        return {"text": "\n".join(text).strip(), "tool_calls": calls}

    def ask_with_tools(self, system: str, messages: list[dict], tools: list[dict], on_tool_call=None, **kwargs) -> str:
        from . import tools as brain_tools
        client = self._client()
        tools = anthropic_tools(tools)
        out = []
        for m in messages:
            out.append({"role": m["role"], "content": m["content"]})
        # Loop until the model stops calling tools
        for round_no in range(TOOL_ROUNDS):
            msg = self._send(
                client,
                model=self.model,
                system=system,
                messages=out,
                tools=tools,
                max_tokens=kwargs.get("max_tokens", 1500),
                )
            # Collect tool_use blocks
            blocks = _anthropic_blocks(msg, self.name)
            tool_blocks = [b for b in blocks if getattr(b, "type", None) == "tool_use"]
            text_blocks = [b for b in blocks if getattr(b, "type", None) == "text"]
            if not tool_blocks:
                return "\n".join(b.text for b in text_blocks).strip() or "(empty response)"
            # Append assistant message
            out.append({"role": "assistant", "content": [b.model_dump() for b in blocks]})
            # Execute each tool and append tool_result
            tool_results = []
            for tb in tool_blocks:
                args = tb.input if isinstance(tb.input, dict) else {}
                result = brain_tools.call(tb.name, args)
                if on_tool_call:
                    try:
                        on_tool_call(tb.name, args, result)
                    except Exception:
                        pass
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": tb.id,
                    "content": json.dumps(result, ensure_ascii=False),
                })
            if round_no == TOOL_ROUNDS - 2:
                tool_results.append({"type": "text", "text": LAST_ROUND_NOTE})
            out.append({"role": "user", "content": tool_results})
        return OUT_OF_ROUNDS


class OpenAIProvider(Provider):
    """Any server that speaks the OpenAI API.

    OpenAI itself is the default, but the same code reaches DeepSeek, Groq,
    Together, LM Studio, llama.cpp, vLLM or Ollama's own ``/v1`` endpoint:
    they all speak this dialect, and the only things that change are the
    base url and the model name.

    A local server usually needs no key, so a base url on its own is enough
    to use it — and with no model configured the server is asked which
    models it has, so pointing this at a local runtime just works.
    """

    name = "openai"

    def __init__(self, api_key: str | None = None, model: str | None = None,
                 base_url: str | None = None):
        self.api_key = api_key
        self.base_url = (base_url or os.environ.get("OPENAI_BASE_URL") or "").rstrip("/")
        self.model = model or self._pick_model() or DEFAULT_MODELS["openai"]

    # ── what the server offers ────────────────────────────────────────────

    def _server_models(self) -> list[str] | None:
        """Which models this server has. Asked once and remembered.

        ``None`` means "could not ask", which is not the same as "has none":
        a server that is down must not look like a server with no models.
        """
        if not self.base_url:
            return None
        found, cached = _OPENAI_MODELS_CACHE.get(self.base_url)
        if found:
            return cached
        models: list[str] | None = None
        try:
            import httpx

            headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
            r = httpx.get(f"{self.base_url}/models", headers=headers, timeout=3.0)
            if r.status_code == 200:
                data = r.json()
                models = [str(m.get("id")) for m in (data.get("data") or []) if m.get("id")]
        except Exception:
            models = None
        _OPENAI_MODELS_CACHE.set(self.base_url, models)
        return models

    def _pick_model(self) -> str | None:
        models = self._server_models()
        return models[0] if models else None

    def available(self) -> bool:
        if self.base_url:
            # A local server needs no key; what it needs is to be there.
            return self._server_models() is not None
        return bool(self.api_key)

    def _client(self):
        try:
            import openai
        except ImportError as e:
            raise RuntimeError("the openai package is required for the OpenAI-compatible provider") from e
        # A local server needs no key; a hosted one does — and saying so is
        # better than the SDK complaining about a missing key.
        _require_key(self.name, self.api_key, base_url=self.base_url)
        # The SDK insists on a key; a local server ignores it.
        return openai.OpenAI(api_key=self.api_key or "local", base_url=self.base_url or None,
                             **_sdk_retry_kwargs())

    @_retry_transient
    def ask(self, system: str, messages: list[dict], **kwargs) -> str:
        client = self._client()
        msgs = [{"role": "system", "content": system}] + messages
        self.last_usage = None
        resp = client.chat.completions.create(
            model=self.model,
            messages=msgs,
            max_tokens=kwargs.get("max_tokens", 1500),
            temperature=kwargs.get("temperature", 0.3),
        )
        self.last_usage = _resp_usage(resp)
        return _openai_text(resp, self.name)

    def stream(self, system: str, messages: list[dict], **kwargs):
        client = self._client()
        msgs = [{"role": "system", "content": system}] + messages
        with client.chat.completions.create(
            model=self.model,
            messages=msgs,
            max_tokens=kwargs.get("max_tokens", 1500),
            temperature=kwargs.get("temperature", 0.3),
            stream=True,
        ) as resp:
            for chunk in resp:
                if chunk.choices and chunk.choices[0].delta and chunk.choices[0].delta.content:
                    yield chunk.choices[0].delta.content

    def supports_tools(self) -> bool:
        return True

    def ask_step(self, system: str, messages: list[dict], tools: list[dict], **kwargs) -> dict:
        """One turn, with the tool calls of the model."""
        client = self._client()
        self.last_usage = None
        msgs = [{"role": "system", "content": system}] + _openai_messages(messages)
        resp = client.chat.completions.create(
            model=self.model,
            messages=msgs,
            tools=_openai_tools(tools),
            max_tokens=kwargs.get("max_tokens", 1500),
            temperature=kwargs.get("temperature", 0.3),
        )
        self.last_usage = _resp_usage(resp)
        msg = _openai_message(resp, self.name)
        calls: list[dict] = []
        for tc in (getattr(msg, "tool_calls", None) or []):
            fn = tc.function
            args = fn.arguments
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            calls.append({"id": tc.id, "name": fn.name,
                          "args": args if isinstance(args, dict) else {}})
        return {"text": (getattr(msg, "content", "") or "").strip(), "tool_calls": calls}

    def ask_with_tools(self, system: str, messages: list[dict], tools: list[dict],
                       on_tool_call=None, **kwargs) -> str:
        """Agents need tool calling, so every OpenAI-compatible server gets it.

        The loop is the same one the other OpenAI-compatible providers use:
        the model asks for a tool, the tool runs, its answer goes back, and
        the model decides what to do next.
        """
        from . import tools as brain_tools

        client = self._client()
        msgs = [{"role": "system", "content": system}] + messages
        for round_no in range(TOOL_ROUNDS):
            resp = client.chat.completions.create(
                model=self.model,
                messages=msgs,
                tools=tools,
                max_tokens=kwargs.get("max_tokens", 1500),
                temperature=kwargs.get("temperature", 0.3),
            )
            msg = _openai_message(resp, self.name)
            tool_calls = msg.tool_calls or []
            if not tool_calls:
                return (msg.content or "").strip() or "(empty response)"
            msgs.append(msg.model_dump())
            for tc in tool_calls:
                fn = tc.function
                tname = fn.name
                targs = fn.arguments
                if isinstance(targs, str):
                    try:
                        targs = json.loads(targs)
                    except Exception:
                        targs = {}
                result = brain_tools.call(tname, targs)
                if on_tool_call:
                    try:
                        on_tool_call(tname, targs, result)
                    except Exception:
                        log.debug("on_tool_call callback failed", exc_info=True)
                msgs.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(result, ensure_ascii=False),
                })
            if round_no == TOOL_ROUNDS - 2:
                msgs.append({"role": "user", "content": LAST_ROUND_NOTE})
        return OUT_OF_ROUNDS


class MiniMaxProvider(Provider):
    """MiniMax provider.

    Defaults: model 'MiniMax-M3.1-Flash', base 'https://api.minimaxi.chat/v1' (OpenAI-
    compatible, pay-as-you-go balance). A base URL ending in '/anthropic' — e.g.
    MINIMAX_CODING_PLAN_URL, where the monthly Coding Plan subscription is
    served — switches every call to MiniMax's Anthropic-compatible API.
    """
    name = "minimax"

    def __init__(self, api_key: str | None = None, model: str | None = None,
                 base_url: str | None = None):
        self.api_key = api_key
        self.model = model or DEFAULT_MODELS["minimax"]
        self.base_url = (base_url or os.environ.get("MINIMAX_BASE_URL")
                         or "https://api.minimaxi.chat/v1").rstrip("/")

    def available(self) -> bool:
        return bool(self.api_key)

    def _anthropic(self) -> AnthropicProvider | None:
        """The Anthropic-compatible client when the base URL points there."""
        if not self.base_url.endswith("/anthropic"):
            return None
        # The Anthropic-compatible client wants a key (a string): without one
        # the call ends in the friendly "missing_api_key" error of the
        # provider, exactly as before.
        return AnthropicProvider(api_key=self.api_key or "", model=self.model,
                                 base_url=self.base_url)

    def _client(self):
        try:
            import openai
        except ImportError as e:
            raise RuntimeError("openai package required for MiniMax provider") from e
        _require_key(self.name, self.api_key)
        return openai.OpenAI(api_key=self.api_key, base_url=self.base_url, **_sdk_retry_kwargs())

    @_retry_transient
    def ask(self, system: str, messages: list[dict], **kwargs) -> str:
        if (a := self._anthropic()) is not None:
            _room_to_reason(kwargs)
            out = a.ask(system, messages, **kwargs)
            self.last_usage = a.last_usage
            return out
        client = self._client()
        msgs = [{"role": "system", "content": system}] + messages
        self.last_usage = None
        resp = client.chat.completions.create(
            model=self.model,
            messages=msgs,
            max_tokens=kwargs.get("max_tokens", 1500),
            temperature=kwargs.get("temperature", 0.3),
        )
        self.last_usage = _resp_usage(resp)
        return _openai_text(resp, self.name)

    def stream(self, system: str, messages: list[dict], **kwargs):
        if (a := self._anthropic()) is not None:
            _room_to_reason(kwargs)
            yield from a.stream(system, messages, **kwargs)
            return
        client = self._client()
        msgs = [{"role": "system", "content": system}] + messages
        with client.chat.completions.create(
            model=self.model,
            messages=msgs,
            max_tokens=kwargs.get("max_tokens", 1500),
            temperature=kwargs.get("temperature", 0.3),
            stream=True,
        ) as resp:
            for chunk in resp:
                if chunk.choices and chunk.choices[0].delta and chunk.choices[0].delta.content:
                    yield chunk.choices[0].delta.content

    def supports_tools(self) -> bool:
        return True

    def ask_step(self, system: str, messages: list[dict], tools: list[dict], **kwargs) -> dict:
        """One turn, in the dialect of the endpoint this provider talks to.

        The Coding Plan is served on MiniMax's Anthropic-compatible API, so
        the tool calls come back as ``tool_use`` blocks there, and as
        ``tool_calls`` on the pay-as-you-go one.
        """
        if (a := self._anthropic()) is not None:
            _room_to_reason(kwargs)
            step = a.ask_step(system, messages, tools, **kwargs)
            # The tokens of this turn belong to this provider: without them
            # the runner budgets on estimates and the cache looks empty.
            self.last_usage = a.last_usage
            return step
        client = self._client()
        self.last_usage = None
        msgs = [{"role": "system", "content": system}] + _openai_messages(messages)
        resp = client.chat.completions.create(
            model=self.model,
            messages=msgs,
            tools=_openai_tools(tools),
            max_tokens=kwargs.get("max_tokens", 1500),
            temperature=kwargs.get("temperature", 0.3),
        )
        self.last_usage = _resp_usage(resp)
        msg = _openai_message(resp, self.name)
        calls: list[dict] = []
        for tc in (getattr(msg, "tool_calls", None) or []):
            fn = tc.function
            args = fn.arguments
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            calls.append({"id": tc.id, "name": fn.name,
                          "args": args if isinstance(args, dict) else {}})
        return {"text": (getattr(msg, "content", "") or "").strip(), "tool_calls": calls}

    def ask_with_tools(self, system: str, messages: list[dict], tools: list[dict], on_tool_call=None, **kwargs) -> str:
        if (a := self._anthropic()) is not None:
            _room_to_reason(kwargs)
            return a.ask_with_tools(system, messages, tools, on_tool_call, **kwargs)
        from . import tools as brain_tools
        client = self._client()
        msgs = [{"role": "system", "content": system}] + messages
        for round_no in range(TOOL_ROUNDS):
            resp = client.chat.completions.create(
                model=self.model,
                messages=msgs,
                tools=tools,
                max_tokens=kwargs.get("max_tokens", 1500),
                temperature=kwargs.get("temperature", 0.3),
            )
            msg = _openai_message(resp, self.name)
            tool_calls = msg.tool_calls or []
            if not tool_calls:
                return (msg.content or "").strip() or "(empty response)"
            msgs.append(msg.model_dump())
            for tc in tool_calls:
                fn = tc.function
                tname = fn.name
                targs = fn.arguments
                if isinstance(targs, str):
                    try: targs = json.loads(targs)
                    except Exception: targs = {}
                result = brain_tools.call(tname, targs)
                if on_tool_call:
                    try: on_tool_call(tname, targs, result)
                    except Exception: log.debug("on_tool_call callback failed", exc_info=True)
                msgs.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(result, ensure_ascii=False),
                })
            if round_no == TOOL_ROUNDS - 2:
                msgs.append({"role": "user", "content": LAST_ROUND_NOTE})
        return OUT_OF_ROUNDS


class GatewayProvider(MiniMaxProvider):
    """Managed / multi-provider gateway (OpenAI-compatible): Vercel AI Gateway,
    OpenRouter, etc. One key, many models, observability. Token usage is metered
    into the usage log — the foundation for credits / subscription billing."""
    name = "gateway"

    def __init__(self, api_key: str | None = None, model: str | None = None,
                 base_url: str | None = None):
        self.api_key = api_key
        self.model = model or DEFAULT_MODELS["gateway"]
        self.base_url = (base_url or os.environ.get("GATEWAY_BASE_URL")
                         or "https://ai-gateway.vercel.sh/v1").rstrip("/")

    def _meter(self, resp):
        try:
            u = getattr(resp, "usage", None)
            if u:
                from . import db
                # The normalised usage: it also carries the tokens the
                # gateway served from its prompt cache.
                usage = _resp_usage(resp) or {}
                read, write = _brain_cache.cache_tokens(usage)
                db.log_usage(provider="gateway", model=self.model,
                             prompt_tokens=int(getattr(u, "prompt_tokens", 0) or 0),
                             completion_tokens=int(getattr(u, "completion_tokens", 0) or 0),
                             cache_read_tokens=read, cache_write_tokens=write)
        except Exception:
            pass

    @_retry_transient
    def ask(self, system: str, messages: list[dict], **kwargs) -> str:
        client = self._client()
        msgs = [{"role": "system", "content": system}] + messages
        self.last_usage = None
        resp = client.chat.completions.create(
            model=self.model, messages=msgs,
            max_tokens=kwargs.get("max_tokens", 1500),
            temperature=kwargs.get("temperature", 0.3),
        )
        self._meter(resp)
        self.last_usage = _resp_usage(resp)
        return _openai_text(resp, self.name)


# ---------- ask ----------

@dataclass
class BrainAnswer:
    answer: str
    citations: list[dict]
    provider: str
    model: str | None
    project_key: str | None = None
    duration_ms: int = 0
    memory_proposals: list[str] = field(default_factory=list)
    lessons_used: list[int] = field(default_factory=list)


def apply_lessons(system: str, question: str, project_key: str | None = None) -> tuple[str, list[int]]:
    """L4 hook for prompt builders outside ask() (e.g. /api/brain/stream). Never raises."""
    try:
        from .learning import lessons as _lessons
        return _lessons.apply_to_system(system, question, project_key=project_key)
    except Exception:
        log.debug("lessons injection failed", exc_info=True)
        return system, []


def _memory_prompt_parts() -> tuple[str, str]:
    """The two blocks of the prompt that carry the memories of the owner.

    The first is the block of the **pinned** memories (task #299): the ones
    the owner pinned are always true and always apply, so they go in the
    prompt of every turn. The second is the list of the other preferences.

    A pinned memory is written once and once only: it is in the pinned
    block, not in the list of the preferences.

    Never raises: a database that cannot be read loses the memories of this
    turn, but never the turn itself.
    """
    try:
        from . import brain_memories
        memories = brain_memories.list_memories().get("memories", [])
        pinned = brain_memories.pinned_context_block()
    except Exception:
        log.debug("the memories could not be read", exc_info=True)
        try:
            prefs = db.memory_list()
        except Exception:
            prefs = []
        return "", ("\n".join(f"- {p['key']}: {p['value']}" for p in prefs) or "(none yet)")
    rest = [m for m in memories if not m.get("pinned")]
    preferences = "\n".join(f"- {m['key']}: {m['value']}" for m in rest) or "(none yet)"
    return pinned, preferences


def mark_lessons_used(ids: list[int], answer_text: str) -> None:
    try:
        from .learning import lessons as _lessons
        _lessons.mark_used(ids, answer_text)
    except Exception:
        log.debug("lessons mark_used failed", exc_info=True)


def _log_broken_citations(answer_text: str, citations: list[dict], provider: Provider) -> None:
    """Opt-in failure log: the answer cites [N] beyond the sources it was given."""
    refs = {int(n) for n in re.findall(r"\[(\d{1,3})\]", answer_text or "")}
    if any(r < 1 or r > len(citations) for r in refs):
        from . import learning
        learning.record_failure("broken_citation", "citation_out_of_range",
                                provider=provider.name, model=getattr(provider, "model", None))


def ask(question: str, *, conversation_id: int | None = None,
        provider_name: str | None = None, k: int = 8, use_tools: bool = False,
        project_key: str | None = None) -> BrainAnswer:
    """Ask the brain a question. Optionally continue a conversation.

    If use_tools is True and the provider supports function calling, the brain
    can invoke tools to fetch live data (URLs, TODOs, project status, etc.).

    ``project_key`` scopes the question to one business: it overrides the
    detection from the question text, and the RAG then only cites that
    project's documents (2026-10-23).
    """
    t0 = time.perf_counter()
    project_key = project_key or _detect_project(question)
    docs = _retrieve(question, k=k, project_key=project_key)
    # Web clips (browser PR 6) are third-party text: wrap them as untrusted,
    # and keep them out of tool-using turns entirely.
    from .web_ask import guard_web_docs
    docs, web_rules = guard_web_docs(docs, drop=use_tools)
    context, citations = _format_context(docs)

    # If the question is about revenue/money, prepend a tight revenue summary
    revenue_block = ""
    if REVENUE_KEYWORDS.search(question):
        revenue_block = _build_revenue_context(question, project_key=project_key)
        if revenue_block:
            context = revenue_block + ("\n\n" + context if context else "")

    # If the question is about traffic/analytics, prepend a tight GA summary
    ga_block = ""
    if GA_KEYWORDS.search(question):
        ga_block = _build_ga_context(question, project_key=project_key)
        if ga_block:
            context = ga_block + ("\n\n" + context if context else "")

    # If the question is about Sentry/errors, prepend a tight issues summary
    sentry_block = ""
    if SENTRY_KEYWORDS.search(question):
        sentry_block = _build_sentry_context(question, project_key=project_key)
        if sentry_block:
            context = sentry_block + ("\n\n" + context if context else "")

    # If the question is about anomalies/alerts, prepend a tight anomaly summary
    anomaly_block = ""
    if ANOMALY_KEYWORDS.search(question):
        anomaly_block = _build_anomaly_context(question, project_key=project_key)
        if anomaly_block:
            context = anomaly_block + ("\n\n" + context if context else "")

    # If the question is about what was decided, prepend the recent decisions
    if DECISION_KEYWORDS.search(question):
        decisions_block = _build_decisions_context(question, project_key=project_key)
        if decisions_block:
            context = decisions_block + ("\n\n" + context if context else "")

    # If the question is about what is pending, prepend the open tasks of the owner
    if TASK_KEYWORDS.search(question):
        tasks_block = _build_tasks_context(question, project_key=project_key)
        if tasks_block:
            context = tasks_block + ("\n\n" + context if context else "")

    today = time.strftime("%Y-%m-%d")
    # The memories of the owner: the pinned ones (always in the prompt) and
    # the other preferences (task #299).
    pinned_block, pref_str = _memory_prompt_parts()
    system = SYSTEM_PROMPT_BASE.format(today=today, preferences=pref_str) + (
        "\n\nRelevant context (cite with [N]):\n" + (context if context else "(no matches found)")
    )
    # The pinned memories are always true and always apply: they go in the
    # prompt of every turn, right after the preferences.
    if pinned_block:
        system += "\n\n" + pinned_block
    # L4: approved lessons for this scope (<= 5 and ~800 tokens, D12).
    system, lessons_used = apply_lessons(system, question, project_key)

    # Build messages: history + new question
    messages: list[dict] = []
    if conversation_id:
        with db.db() as conn:
            prior = conn.execute(
                "SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY created_at",
                (conversation_id,),
            ).fetchall()
        for m in prior:
            messages.append({"role": m["role"], "content": m["content"]})
    messages.append({"role": "user", "content": question})

    provider = resolve_provider(provider_name)
    # Inject retrieval-strength signals into the system prompt so the LLM
    # can self-assess whether it has enough context to answer (Fix #3).
    retrieval_note = ""
    if not docs or all(d.get("score", 0.0) < 0.2 for d in docs):
        retrieval_note = NO_CONTEXT_GUARD
    system += retrieval_note
    system += web_rules

    if use_tools and provider.supports_tools():
        from . import tools as brain_tools
        from .skills import catalog as skills_catalog
        prov_tools = brain_tools.tools_for_anthropic() if provider.name == "anthropic" else brain_tools.tools_for_openai()
        # L5: catalog of enabled skills (name + description); empty when none.
        system += skills_catalog.catalog_prompt()
        # L8: the connected apps, so the model knows what it can reach and
        # that what comes back is data rather than instructions.
        from . import browse_tools as _browse_tools
        from .connector_tools import prompt_block as _connector_prompt
        system += _connector_prompt()
        system += _browse_tools.prompt_block()
        # Capture on_tool_call for system-prompt-level tool log
        tool_log: list[dict] = []
        def _on_call(name, args, result):
            tool_log.append({"name": name, "args": args, "ok": result.get("ok", False)})
        try:
            with skills_catalog.activation_scope():
                answer_text = provider.ask_with_tools(system, messages, prov_tools, on_tool_call=_on_call)
            _clear_provider_failure(provider.name)
        except Exception as e:
            err = _translate_provider_error(e, provider.name)
            if err.code in ("insufficient_credit", "invalid_key", "provider_down"):
                _mark_provider_failure(provider.name)
            raise err from e
    else:
        try:
            answer_text = ask_with_deadline(provider, system, messages)
            _clear_provider_failure(provider.name)
        except Exception as e:
            err = _translate_provider_error(e, provider.name)
            if err.code in ("insufficient_credit", "invalid_key", "provider_down"):
                _mark_provider_failure(provider.name)
            raise err from e
        tool_log = []
    duration_ms = int((time.perf_counter() - t0) * 1000)
    _log_broken_citations(answer_text, citations, provider)
    mark_lessons_used(lessons_used, answer_text)

    # Auto-memory: propose durable facts from the exchange so the brain can
    # learn. Opt-in save via BRAIN_AUTO_MEMORY=save; otherwise just surfaced.
    proposals: list[str] = []
    try:
        from . import memory_ai
        # The mock provider's placeholder text is not a fact about the user.
        source = question if provider.name == "mock" else f"{question}\n{answer_text}"
        proposals = memory_ai.propose_from_text(source, max_items=3)
        # Never auto-save memory from a turn that saw web content.
        if proposals and os.environ.get("BRAIN_AUTO_MEMORY") == "save" and not web_rules:
            memory_ai.remember_proposals(proposals)
    except Exception:
        log.debug("auto-memory proposal failed", exc_info=True)

    return BrainAnswer(
        answer=answer_text,
        citations=citations,
        provider=provider.name,
        model=getattr(provider, "model", None),
        project_key=project_key,
        duration_ms=duration_ms,
        memory_proposals=proposals,
        lessons_used=lessons_used,
    )


# ---------- morning briefing ----------

# The words of the panel's briefing, in the language the person chose. The
# module that owns the words owns the dictionary — the same rule the scheduler's
# briefing module follows.
#
# The numbers are not in here: they are counted, not written down. The old
# version said "your 12 companies" and "all 13 URLs" whatever the workspace
# actually held, so the text lied as soon as the workspace changed.
_BRIEFING_WORDS: dict[str, dict[str, str]] = {
    "en": {
        "title": "Briefing",
        "cli_title": "Morning briefing",
        "projects": "Your companies ({n})",
        "all_up": "🟢 all up",
        "some_down": "🔴 some down",
        "last_activity": "last activity",
        "mentions": "mentions",
        "mentions_one": "mention",
        "repos": "repos",
        "repos_one": "repo",
        "urls_title": "Live URLs",
        "urls_failing": "⚠️ URLs down: {n} — {names}",
        "urls_ok": "✅ URLs operational: {n}.",
        "urls_none": "No URLs are being watched yet.",
        "todos": "Open TODOs: {open} of {total} in total",
        "pending": "pending",
        "indexed": "Indexed documents: {n}",
        "raw": "raw data",
        "llm_failed": "LLM summary failed: {err}",
    },
    "es": {
        "title": "Resumen",
        "cli_title": "Resumen de la mañana",
        "projects": "Tus empresas ({n})",
        "all_up": "🟢 todo en pie",
        "some_down": "🔴 alguna caída",
        "last_activity": "última actividad",
        "mentions": "menciones",
        "mentions_one": "mención",
        "repos": "repos",
        "repos_one": "repo",
        "urls_title": "URLs en vivo",
        "urls_failing": "⚠️ URLs caídas: {n} — {names}",
        "urls_ok": "✅ URLs operativas: {n}.",
        "urls_none": "Todavía no se vigila ninguna URL.",
        "todos": "TODOs abiertos: {open} de {total} totales",
        "pending": "pendientes",
        "indexed": "Documentos indexados: {n}",
        "raw": "datos crudos",
        "llm_failed": "el resumen del modelo falló: {err}",
    },
}


# One prompt for both languages: it says which language to write in, and the
# name of the language is the name it calls itself in that language ("Español").
# The prompt stays in one language so there is one thing to keep correct; the
# summary comes out in the language of the person.
_SUMMARY_PROMPT = (
    "You are the user's ops brain. Based on the structured data below, "
    "produce a 5-8 line morning briefing. Write it in {language}. Be specific. "
    "Lead with what needs attention. Then a short 'all good' or 'issues' line."
)


def _briefing_locale(locale: str | None = None) -> str:
    """The language of the briefing: the one the person chose."""
    return locale or _answer_language()


def _briefing_words(locale: str | None = None) -> dict[str, str]:
    """The words of the panel's briefing, in the language of the person."""
    return _BRIEFING_WORDS.get(_briefing_locale(locale), _BRIEFING_WORDS["en"])


def briefing_title(locale: str | None = None) -> str:
    """The heading of the briefing, in the language of the person."""
    return _briefing_words(locale)["cli_title"]


def briefing(locale: str | None = None) -> str:
    """Compose a structured morning briefing from live data + LLM summary.

    If no LLM is available, returns a structured plain-text briefing.

    The words are the app's: the panel shows this text as it is, so it is
    written in the language the person chose.
    """
    from . import i18n
    from .indexers import live_urls

    loc = _briefing_locale(locale)
    w = _BRIEFING_WORDS.get(loc, _BRIEFING_WORDS["en"])

    # Gather facts
    s = db.stats()
    todos = db.todo_summary()
    proj_summ = projects.all_projects_summary()
    # The state of the watched URLs, not their history: live_urls keeps one
    # row per URL (the name is unique), so a check overwrites the previous one
    # and there is no "it just went down" to read. The truth about a URL is
    # whether it answered the last time somebody checked.
    url_states = [r for r in live_urls.latest() if r.get("checked_at")]
    url_down = [r for r in url_states if not r["ok"]]
    url_total = len(url_states)

    # Build a structured digest
    parts = []
    parts.append(f"# {w['title']} {time.strftime('%Y-%m-%d')}\n")
    parts.append(f"## {w['projects'].format(n=len(proj_summ))}\n")
    for p in proj_summ:
        url_health = (
            w["all_up"] if p["all_urls_ok"] is True
            else (w["some_down"] if p["all_urls_ok"] is False else "—")
        )
        last = time.strftime("%Y-%m-%d", time.localtime(p["last_activity"])) if p["last_activity"] else "—"
        repos = len(p["repos"])
        mentions = p["mention_count"]
        parts.append(
            f"- **{p['name']}** ({p['key']}): {url_health} · "
            f"{repos} {w['repos'] if repos != 1 else w['repos_one']} · "
            f"{w['last_activity']} {last} · "
            f"{mentions} {w['mentions'] if mentions != 1 else w['mentions_one']}"
        )

    parts.append(f"\n## {w['urls_title']}\n")
    if not url_total:
        parts.append(w["urls_none"])
    elif url_down:
        parts.append(
            w["urls_failing"].format(n=len(url_down), names=", ".join(c["name"] for c in url_down))
        )
    else:
        parts.append(w["urls_ok"].format(n=url_total))

    parts.append(f"\n## {w['todos'].format(open=todos['open'], total=todos['total'])}\n")
    by_p = [r for r in todos["by_project"] if r["project_key"]][:5]
    for r in by_p:
        parts.append(f"- {r['project_key']}: {r['c']} {w['pending']}")

    parts.append(f"\n## {w['indexed'].format(n=s['total'])}\n")
    src_counts = ", ".join(f"{r['source']}: {r['c']}" for r in s["per_source"])
    parts.append(src_counts)

    digest = "\n".join(parts)

    # Optional: ask the LLM to summarize
    provider = resolve_provider()
    if provider.name != "mock":
        try:
            sys_prompt = _SUMMARY_PROMPT.format(language=i18n.label(loc))
            summary = provider.ask(sys_prompt, [{"role": "user", "content": digest}])
            return summary + f"\n\n---\n\n({w['raw']})\n" + digest
        except Exception as e:
            return digest + f"\n\n({w['llm_failed'].format(err=e)})"
    return digest


# ---------- config helpers ----------

def get_config() -> dict:
    return _load_config()

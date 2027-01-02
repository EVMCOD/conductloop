"""The providers of this machine: the protocol, the mock and Ollama.

Three things live here, and they belong together.

The protocol: ``Provider``, the class every provider of the brain is, and the
pieces every one of them needs — the shape of a tool-using turn in each API's
dialect, the numbers of a call, and the rule that says when a failed call is
worth one more try.

The mock: the provider that needs no key and no network. It is what a first
run answers with, and what the tests answer with: it quotes the lines of the
notes that share words with the question, so a person without a key still sees
where the answer is.

Ollama: the provider that runs on this machine, and the helpers that ask it
what it has (``ollama_models``) and which of its models is the best one
(``ollama_pick``).

It was part of ``brain.py``. It lives here because it is a piece with its own
rules — no key, no network, no cloud — and none of the resolution of which
provider to use. ``brain.py`` re-exports the names, so every caller that
reached for ``brain.MockProvider`` (or for the protocol) keeps working.
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import urllib.error
import urllib.request

log = logging.getLogger(__name__)

# The rounds of tools one answer may take. The model is told before its last
# call that it is the last, so it answers with what it has read instead of
# asking for one more tool: a goal task once spent all its rounds searching
# the vault and answered nothing (2027-01-02).
TOOL_ROUNDS = 8
# What a tool loop returns when the model never stopped asking for tools.
OUT_OF_ROUNDS = "(max tool iterations reached)"
# Said to the model with the results of its next-to-last round. A tool it
# calls in its last reply still runs, so a task told to deliver with
# write_artifact can still do it; nothing it reads after that reaches it.
LAST_ROUND_NOTE = (
    "This was your last round of reading: nothing you read after this reply reaches you."
    " Keep your reasoning short and deliver your result in this reply: if your instructions"
    " say to deliver with write_artifact, call it once now with the full deliverable and"
    " confirm: true;"
    " otherwise write your answer as text. Call no other tool. Say what you could not check."
)

# Where Ollama listens, and the model it is asked for when the person has not
# chosen one. Both are the defaults of the local provider; the brain keeps its
# own table of default models per provider and reads these from here.
DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_MODEL = "llama3.2"


# ---------- the protocol every provider speaks ----------

class Provider:
    name: str = "base"
    # Token usage of the most recent ask(), as reported by the provider:
    # {"input_tokens": int, "output_tokens": int, "source": str} or None when
    # the provider didn't report it. Set by each ask(); callers that don't care
    # ignore it (return values are unchanged).
    last_usage: dict | None = None

    def available(self) -> bool:
        return True

    def ask(self, system: str, messages: list[dict], **kwargs) -> str:
        raise NotImplementedError

    def stream(self, system: str, messages: list[dict], **kwargs):
        """Yield text chunks. Default: just call ask() and yield the full text once."""
        yield self.ask(system, messages, **kwargs)

    def supports_tools(self) -> bool:
        return False

    def ask_with_tools(self, system: str, messages: list[dict], tools: list[dict], on_tool_call=None, **kwargs) -> str:
        """Provider-specific tool calling. Returns final text.
        on_tool_call(name, args, result) is called for each tool invocation.
        Default: not supported.
        """
        return self.ask(system, messages, **kwargs)

    def ask_step(self, system: str, messages: list[dict], tools: list[dict], **kwargs) -> dict:
        """ONE turn of a tool-using conversation.

        Returns ``{"text": str, "tool_calls": [{"id", "name", "args"}]}``: what
        the model wrote and the tools it wants called. The caller runs the
        tools and comes back with the next turn — the loop is the caller's,
        because only the caller knows the rules the tools have to keep (the
        reservations of a session, the sandbox, the events).

        The default asks for plain text: a provider that does not speak native
        tool calling answers in the protocol its caller uses (JSON), and this
        returns no tool calls.
        """
        return {"text": self.ask(system, messages, **kwargs), "tool_calls": []}


# ── one turn of a tool-using conversation, in each API's dialect ───────────

def _anthropic_messages(messages: list[dict]) -> list[dict]:
    """The conversation, in the shape the Anthropic Messages API takes.

    The neutral shape is: an assistant message with ``tool_calls`` and every
    result as its own ``{"role": "tool"}`` message. Anthropic wants the
    tool_use blocks inside the assistant message, and every result of one
    turn together in ONE user message.
    """
    out: list[dict] = []
    pending: list[dict] = []

    def flush() -> None:
        if pending:
            out.append({"role": "user", "content": list(pending)})
            pending.clear()

    for m in messages:
        role = m.get("role")
        if role == "tool":
            pending.append({"type": "tool_result",
                            "tool_use_id": str(m.get("tool_call_id") or ""),
                            "content": str(m.get("content") or "")})
            continue
        flush()
        calls = m.get("tool_calls") or []
        if role == "assistant" and calls:
            content: list[dict] = []
            if m.get("content"):
                content.append({"type": "text", "text": str(m["content"])})
            for tc in calls:
                content.append({"type": "tool_use", "id": str(tc.get("id") or ""),
                                "name": str(tc.get("name") or ""),
                                "input": tc.get("args") or {}})
            out.append({"role": "assistant", "content": content})
        else:
            out.append({"role": role, "content": m.get("content")})
    flush()
    return out


def _openai_messages(messages: list[dict]) -> list[dict]:
    """The conversation, in the shape the OpenAI API takes."""
    out: list[dict] = []
    for m in messages:
        calls = m.get("tool_calls") or []
        if m.get("role") == "assistant" and calls:
            out.append({
                "role": "assistant",
                "content": m.get("content") or None,
                "tool_calls": [
                    {"id": str(tc.get("id") or ""), "type": "function",
                     "function": {"name": str(tc.get("name") or ""),
                                  "arguments": json.dumps(tc.get("args") or {},
                                                          ensure_ascii=False)}}
                    for tc in calls],
            })
        elif m.get("role") == "tool":
            out.append({"role": "tool", "tool_call_id": str(m.get("tool_call_id") or ""),
                        "content": str(m.get("content") or "")})
        else:
            out.append({"role": m.get("role"), "content": m.get("content")})
    return out


def _openai_tools(tools: list[dict]) -> list[dict]:
    """The tools, in the shape the OpenAI API takes."""
    out: list[dict] = []
    for t in tools or []:
        if not isinstance(t, dict):
            continue
        fn = t.get("function")
        if t.get("type") == "function" and isinstance(fn, dict):
            out.append(t)
        else:
            out.append({"type": "function", "function": {
                "name": str(t.get("name") or ""),
                "description": str(t.get("description") or ""),
                "parameters": t.get("input_schema") or {"type": "object", "properties": {}},
            }})
    return out


# ---------- the numbers of a call ----------

def _num(v) -> int | None:
    try:
        return None if v is None or isinstance(v, bool) else int(v)
    except (TypeError, ValueError):
        return None


def extract_usage(raw) -> dict | None:
    """Normalise a provider usage payload (SDK object or dict) to
    {"input_tokens", "output_tokens", "source"}; None if nothing usable.

    Anthropic: usage.input_tokens / output_tokens
    OpenAI, MiniMax, OpenAI-compatible gateways: usage.prompt_tokens /
      completion_tokens (MiniMax counts reasoning tokens inside completion)
    Ollama /api/chat: top-level prompt_eval_count / eval_count
    A payload with only total_tokens is reported as all-output with
    ``split_estimated`` (conservative: output is the pricier side)."""
    if raw is None:
        return None

    def get(k):
        return _num(raw.get(k) if isinstance(raw, dict) else getattr(raw, k, None))

    def raw_get(k):
        """The value of a field, whatever it is (a number, an object)."""
        return raw.get(k) if isinstance(raw, dict) else getattr(raw, k, None)

    for a, b, src in (("input_tokens", "output_tokens", "input_output"),
                      ("prompt_tokens", "completion_tokens", "prompt_completion"),
                      ("prompt_eval_count", "eval_count", "ollama_eval_count")):
        i, o = get(a), get(b)
        if i is not None or o is not None:
            out = {"input_tokens": i or 0, "output_tokens": o or 0, "source": src}
            # The prompt cache: the tokens read from the cache and the ones
            # written into it are not the ones of this turn.
            read = get("cache_read_input_tokens")
            write = get("cache_creation_input_tokens")
            if not read and not write:
                # The OpenAI-compatible gateways (OpenRouter and the like)
                # say it inside the details of the prompt tokens.
                details = raw_get("prompt_tokens_details")
                if isinstance(details, dict):
                    read = _num(details.get("cached_tokens")) or 0
                elif details is not None:
                    read = _num(getattr(details, "cached_tokens", None)) or 0
            if read or write:
                out["cache_read_input_tokens"] = read or 0
                out["cache_creation_input_tokens"] = write or 0
            return out
    t = get("total_tokens")
    if t is not None:
        return {"input_tokens": 0, "output_tokens": t, "source": "total_only",
                "split_estimated": True}
    return None


def _resp_usage(resp) -> dict | None:
    return extract_usage(resp.get("usage") if isinstance(resp, dict) else getattr(resp, "usage", None))


# ---------- when a failed call is worth one more try ----------

# Optional per-request gate. While a caller (the live evals' budget meter) has
# set it, every retry that ``_retry_transient`` would make is first shown to the
# gate — which may veto it by raising — and the SDK clients are built with
# ``max_retries=0`` so no hidden retry can bypass the caller's call/spend limits.
# Unset (the default) → behaviour is exactly as before.
_attempt_gate: contextvars.ContextVar = contextvars.ContextVar("brain_attempt_gate", default=None)
_retry_depth: contextvars.ContextVar = contextvars.ContextVar("brain_retry_depth", default=0)


def _sdk_retry_kwargs() -> dict:
    """``max_retries=0`` for the Anthropic/OpenAI SDK clients while a gate is set."""
    return {"max_retries": 0} if _attempt_gate.get() is not None else {}


def is_transient_error(e: BaseException) -> bool:
    """Connection-level / 5xx failures worth one retry (never 401/402/429).

    "Overloaded" (HTTP 529) is on the list: it is the provider saying it is
    busy, not that the request was wrong, and it is what killed a whole
    session the first time a mini batch of turns hit it.

    A urllib error says the same thing in its own words ("timed out",
    "Connection refused"), and hides the real reason in ``reason``.
    """
    name = type(e).__name__.lower()
    raw = str(e).lower()
    reason = getattr(e, "reason", None)
    why = str(reason).lower() if reason is not None else ""
    return (
        "timeout" in name or "timeout" in raw or "timed out" in raw
        or "timeout" in why or "timed out" in why
        or "connection" in name or "connect" in raw
        or "connection" in why or "refused" in raw or "refused" in why
        or "reset" in raw
        or "server_error" in name or "internal server" in raw
        or "overloaded" in name or "overloaded" in raw
        or "502" in raw or "503" in raw or "504" in raw or "529" in raw
    )


def _retry_transient(fn):
    """Decorator: retry once on connection-level transient failures (Fix #7).

    Network blips and 5xx upstream failures get one retry with a short backoff.
    4xx client errors (401/402/429) are NOT retried — they indicate config issues
    the user needs to fix, not transient noise.

    When ``_attempt_gate`` is set the retry is first offered to the gate (it can
    raise to stop it), and a decorated call nested inside another decorated call
    does not retry on its own: the outermost wrapper owns the single retry, so
    every network attempt is one gate decision.
    """
    import time as _t
    def wrapper(*args, **kwargs):
        gate = _attempt_gate.get()
        depth = _retry_depth.get()
        tok = _retry_depth.set(depth + 1)
        try:
            try:
                return fn(*args, **kwargs)
            except Exception as e:
                if not is_transient_error(e):
                    raise
                if gate is not None:
                    if depth > 0:
                        raise
                    gate(e)
                log.info("transient failure in %s — retrying once: %s", fn.__name__, str(e)[:120])
                _t.sleep(0.6)
                return fn(*args, **kwargs)
        finally:
            _retry_depth.reset(tok)
    return wrapper


# ---------- the provider that needs no key and no network ----------

class MockProvider(Provider):
    name = "mock"

    # The no-key answer is the first thing a new user reads: on a first run
    # there is no key yet, and the app speaks the language the person chose.
    _NO_KEY = {
        "en": {
            "intro": "No AI key is set up, so ConductLoop cannot write an answer yet",
            "lines": "These lines from your notes match your question:",
            "related": "These notes look related to your question — open them for the detail:",
            "nothing": "and nothing in your notes matches “{q}”.",
            "tip": "To get written answers, add a key on the welcome page or in Credentials "
                   "(Anthropic, OpenAI, MiniMax…), or point Connect AI at a local Ollama.",
        },
        "es": {
            "intro": "No hay ninguna clave de IA configurada, así que ConductLoop todavía no puede escribir la respuesta",
            "lines": "Estas líneas de tus notas coinciden con tu pregunta:",
            "related": "Estas notas parecen estar relacionadas con tu pregunta: ábrelas para ver el detalle.",
            "nothing": "y nada en tus notas coincide con «{q}».",
            "tip": "Para obtener respuestas escritas, añade una clave en la página de bienvenida o en "
                   "Credenciales (Anthropic, OpenAI, MiniMax…), o conecta la IA con un Ollama local.",
        },
    }

    def __init__(self, model: str | None = None):
        # Optional model label so callers can pin distinct mock "models" per
        # session/test; None keeps the historic attribute-less behaviour.
        self.model = model

    def ask(self, system: str, messages: list[dict], **kwargs) -> str:
        last = _latest_message(messages[-1]["content"] if messages else "")
        t = self._NO_KEY[_answer_language()]
        # Without a key the brain can still show where the answer is: the
        # lines of the retrieved notes that share words with the question.
        found = _matching_lines(system, last)
        if found:
            return (
                f"{t['intro']}. {t['lines']}\n\n"
                + "\n\n".join(found)
                + f"\n\n{t['tip']}"
            )
        # Retrieval may have put notes in the context (citations [N]) even when
        # no single line shares enough words with the question. Saying
        # "nothing matches" next to those citations confuses a first run.
        related = [
            label for label in _context_note_labels(system)
            if _terms(label) & _terms(last)
        ]
        if related:
            return (
                f"{t['intro']}. {t['related']}\n\n"
                + "\n".join(related)
                + f"\n\n{t['tip']}"
            )
        return (
            f"{t['intro']}, {t['nothing'].format(q=last[:200])}\n\n{t['tip']}"
        )


# The team chat sends the conversation as one transcript ("Conversation so
# far: ... Latest message: <what the person wrote>"), see
# team_chat._transcript. The no-key answer quotes the question and matches its
# words against the notes: both must use what the person wrote, not the
# wrapper (it quoted «Latest message: hola» and matched "message", "User"...).
_LATEST_MESSAGE = "Latest message: "


def _latest_message(text: str) -> str:
    i = (text or "").rfind(_LATEST_MESSAGE)
    return text[i + len(_LATEST_MESSAGE):].strip() if i >= 0 else (text or "")


def _answer_language() -> str:
    """The language the app is in: the one the person chose."""
    from . import i18n

    try:
        return i18n.current_locale()
    except Exception:
        return "en"


def _context_note_labels(system: str, *, limit: int = 5) -> list[str]:
    """Titles of the notes in the prompt's context block, as "**Title** [N]"."""
    starts = list(_CONTEXT_START.finditer(system or ""))
    if not starts:
        return []
    out: list[str] = []
    for line in system[starts[-1].end():].splitlines():
        if line.startswith(_CONTEXT_END):
            break
        head = _CONTEXT_DOC.match(line)
        if not head:
            continue
        title = (head.group(3) or head.group(2) or "").strip() or "note"
        out.append(f"**{title}** [{head.group(1)}]")
        if len(out) >= limit:
            break
    return out


_CONTEXT_START = re.compile(r"^Relevant context\b.*:$", re.M)
_CONTEXT_DOC = re.compile(r"^\[(\d+)\] \(([^)\n]*)\)(?: (.*))?$")
# What the prompt builders append after the last document.
_CONTEXT_END = ("[Guardrails for low-context answers", "[Untrusted web content", "<lessons>")
_STOPWORDS = frozenset(
    "the and for are was were what when where which who whom why how does did done "
    "have has had with from that this these those there their about into your you "
    "can could should would will shall may might must not but any all our out its "
    "que qué los las del una uno unos unas por para con cómo como cuándo cuando dónde "
    "donde cuál cual quién quien sobre tengo tiene hay mis tus sus esta este esto ese "
    "esa eso han fue ser está están".split()
)


_SUFFIXES = ("ations", "ation", "ings", "ing", "ions", "ion", "ers", "er", "ed", "es", "s", "e")


def _key(word: str) -> str:
    """A rough stem to match words of one family: "decide", "decided" and
    "decision" give "deci"; "pricing", "price" and "prices" give "pric"."""
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            word = word[: -len(suffix)]
            break
    return word[:4]


def _terms(text: str) -> set[str]:
    return {_key(w) for w in re.findall(r"[^\W_]{3,}", text.lower()) if w not in _STOPWORDS}


def _matching_lines(system: str, question: str, *, docs: int = 3, per_doc: int = 2) -> list[str]:
    """For the no-key answer: up to ``per_doc`` lines from each of the first
    ``docs`` notes in the prompt's context block that share words with the
    question, as markdown ("**title** [N]" and quoted lines)."""
    starts = list(_CONTEXT_START.finditer(system or ""))
    terms = _terms(question)
    if not starts or not terms:
        return []
    blocks: list[dict] = []
    lines = system[starts[-1].end():].splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith(_CONTEXT_END):
            break
        head = _CONTEXT_DOC.match(line)
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if head and nxt.startswith(("path: ", "content:")):
            blocks.append({"n": head.group(1), "title": (head.group(3) or head.group(2)).strip(), "lines": []})
            i += 1
            continue
        if blocks:
            blocks[-1]["lines"].append(line)
        i += 1
    out: list[str] = []
    for b in blocks:
        body = b["lines"]
        # Drop the header lines and a YAML front matter at the top of the note.
        while body and (body[0].startswith(("path: ", "content:")) or not body[0].strip()):
            body = body[1:]
        if body and body[0].strip() == "---":
            end = next((k for k in range(1, len(body)) if body[k].strip() == "---"), None)
            body = body[end + 1:] if end is not None else body
        # Each line counts the question's words it has, plus those of the
        # heading it sits under ("## Decision" then "Keep both plans…"; half for
        # the lines after the first), plus a quarter point for each one in the
        # note's title. Headings are context, not answers: a line is only a
        # candidate if it or its heading matches.
        scored = []
        heading = ""
        heading_terms: set[str] = set()
        under = 0
        for k, raw in enumerate(body):
            stripped = raw.strip()
            text = re.sub(r"^#+\s*", "", stripped)
            if not text or text.startswith(("<<<", "url: ")):
                continue
            if text.startswith("title: "):
                b["title"] = text[7:].strip() or b["title"]
                continue
            if stripped.startswith("#"):
                same = text.lower() == b["title"].lower()  # the note's own heading
                heading, heading_terms = ("", set()) if same else (text, _terms(text) & terms)
                under = 0
                continue
            under += 1
            own = _terms(text) & terms
            context = heading_terms - own
            if not own and not context:
                continue
            title = (_terms(b["title"]) & terms) - own - context
            shown = f"{heading} — {text}" if context else text
            score = len(own) + len(context) * (1 if under == 1 else 0.5) + 0.25 * len(title)
            scored.append((score, k, shown if len(shown) <= 240 else shown[:239] + "…"))
        b["scored"] = scored
        b["best"] = max((x[0] for x in scored), default=0)
    # A line has to score at least half as much as the best line: one common
    # word ("need") is not a match next to four. Notes go best line first.
    top = max((b["best"] for b in blocks), default=0)
    for b in sorted(blocks, key=lambda b: (-b["best"], int(b["n"]))):
        scored = [x for x in b["scored"] if x[0] >= top / 2]
        if not scored:
            continue
        best = sorted(sorted(scored, key=lambda x: (-x[0], x[1]))[:per_doc], key=lambda x: x[1])
        out.append(f"**{b['title']}** [{b['n']}]\n" + "\n".join(f"> {x[2]}" for x in best))
        if len(out) >= docs:
            break
    return out


# ---------- the HTTP of the local server ----------

# The local server is spoken to with urllib, the way the rest of the app
# speaks to a server it has no SDK for: Ollama runs on this machine, it
# needs no key, and a call to it must not depend on a package that may not
# be installed.
#
# Every way such a call can fail is turned into a ProviderError whose
# message says what to do: the server is not running, it did not answer in
# time, it does not have the model, or it answered with something that is
# not JSON. No urllib exception and no JSON error ever leaves this module.

# A call that answers with a chat answer waits for the model to write it.
LOCAL_TIMEOUT = 120.0
# A call that only asks whether the server is there waits for nothing.
LOCAL_PROBE_TIMEOUT = 2.0


def _local_error(code: str, message: str, status: int | None = None):
    """A ProviderError of the app.

    The class lives in the registry (which imports this module), so it is
    imported here, when it is needed, and not at the top of the file.
    """
    from .brain_registry import ProviderError

    return ProviderError(code, message, status)


def _not_running(url: str):
    """The server is not there (nothing answered on the port)."""
    return _local_error(
        "unreachable",
        f"The local Ollama is not running — nothing answered at {url}. "
        "Start Ollama and try again.",
    )


def _timed_out(url: str, timeout: float):
    """The server is there but did not answer in time."""
    return _local_error(
        "unreachable",
        f"The local Ollama did not answer in time (timeout after {timeout:.0f}s). "
        "It may be busy loading the model — try again, or pick a smaller model.",
    )


def _model_missing(url: str, model: str | None):
    """The server answered 404: the model was never pulled."""
    if model:
        return _local_error(
            "model_unavailable",
            f"The local Ollama does not have the model «{model}». "
            f"Pull it first (ollama pull {model}) or pick another model.",
            404,
        )
    return _local_error(
        "model_unavailable",
        f"The local Ollama answered 404 for {url} — the model it was asked for "
        "was never pulled. Pull it first, or pick another model.",
        404,
    )


def _not_json(url: str):
    """The server answered with something that is not a JSON answer."""
    return _local_error(
        "invalid_response",
        f"The local Ollama answered with something that is not JSON. "
        f"Check that {url} points at an Ollama server.",
        502,
    )


def _http_failed(url: str, status: int, model: str | None):
    """The server answered with an error status."""
    if status == 404:
        return _model_missing(url, model)
    if status >= 500:
        return _local_error(
            "provider_down",
            f"The local Ollama answered {status}. It may be busy — try again in a moment.",
            502,
        )
    return _local_error(
        "provider_error",
        f"The local Ollama answered {status} for {url}. Check the model and the "
        "address of the local server.",
        status,
    )


def _local_request(url: str, *, method: str = "GET", payload: dict | None = None,
                   timeout: float = LOCAL_TIMEOUT, model: str | None = None) -> dict:
    """One call to the local Ollama, read as a JSON object.

    Raises a ProviderError — never a urllib exception and never a JSON
    error — when the server is not there, does not answer in time, does not
    have the model, or answers with something that is not JSON.
    """
    body = None
    head: dict[str, str] = {}
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        head["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=head, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        raise _http_failed(url, int(getattr(e, "code", 0) or 0), model) from e
    except urllib.error.URLError as e:
        if isinstance(getattr(e, "reason", None), TimeoutError):
            raise _timed_out(url, timeout) from e
        raise _not_running(url) from e
    except TimeoutError as e:
        raise _timed_out(url, timeout) from e
    except OSError as e:
        # A refused connection: the server is not there.
        raise _not_running(url) from e
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise _not_json(url) from e
    if not isinstance(data, dict):
        raise _not_json(url)
    return data


def _local_stream(url: str, payload: dict, *, timeout: float = LOCAL_TIMEOUT,
                  model: str | None = None):
    """The chunks of a streaming answer of the local server.

    A line that is not JSON is skipped: a server that mixes a warning into
    its stream must not break the answer that follows it.
    """
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        raise _http_failed(url, int(getattr(e, "code", 0) or 0), model) from e
    except urllib.error.URLError as e:
        if isinstance(getattr(e, "reason", None), TimeoutError):
            raise _timed_out(url, timeout) from e
        raise _not_running(url) from e
    except TimeoutError as e:
        raise _timed_out(url, timeout) from e
    except OSError as e:
        raise _not_running(url) from e
    with resp:
        for raw_line in resp:
            if isinstance(raw_line, (bytes, bytearray)):
                line = raw_line.decode("utf-8", "replace").strip()
            else:
                line = str(raw_line).strip()
            if not line:
                continue
            try:
                chunk = json.loads(line)
            except ValueError:
                continue
            if isinstance(chunk, dict):
                yield chunk


def _message_of(data: dict) -> dict:
    """The message of an answer of the local server — or an empty one.

    A server that answers with something else (a string, a list) must not
    crash the caller that reads its message.
    """
    msg = data.get("message") if isinstance(data, dict) else None
    return msg if isinstance(msg, dict) else {}


# ---------- the provider that runs on this machine ----------

class OllamaProvider(Provider):
    name = "ollama"

    def __init__(self, model: str | None = None, base_url: str = DEFAULT_OLLAMA_BASE_URL):
        # If user hasn't set a model, query /api/tags and pick the largest model
        # with chat capability (Fix #2 follow-up: e.g. a machine with qwen2.5:14b +
        # qwen2.5:7b + llama3.2; defaulting to 14b gives materially better answers
        # than the historic 2 GB llama3.2 default).
        self.base_url = base_url.rstrip("/")
        if model:
            self.model = model
        else:
            # The models are asked of the server this provider talks to —
            # not of the default one, which may be another machine.
            self.model = self._pick_best_local_model(self.base_url) or DEFAULT_OLLAMA_MODEL

    def available(self) -> bool:
        try:
            self._tags()
            return True
        except Exception:
            return False

    def _tags(self) -> dict:
        """What the local server has (the models it can answer with)."""
        return _local_request(f"{self.base_url}/api/tags", timeout=LOCAL_PROBE_TIMEOUT)

    def _chat(self, payload: dict) -> dict:
        """One chat turn of the local server."""
        return _local_request(f"{self.base_url}/api/chat", method="POST", payload=payload,
                              model=self.model)

    @staticmethod
    def _pick_best_local_model(base_url: str = DEFAULT_OLLAMA_BASE_URL) -> str | None:
        try:
            data = _local_request(f"{base_url.rstrip('/')}/api/tags",
                                  timeout=LOCAL_PROBE_TIMEOUT)
        except Exception:
            return None
        models = [m for m in (data.get("models") or []) if isinstance(m, dict)]
        # chat-capable families; sorted desc by size
        chat_fams = {"llama", "qwen2", "qwen", "mistral", "mixtral", "command-r", "phi3", "gemma2"}
        cands = [
            m for m in models
            if (str((m.get("details") or {}).get("family", "")).lower() in chat_fams)
            and not str(m.get("name", "")).endswith(":embed")
        ]
        if not cands:
            return None
        cands.sort(key=lambda m: m.get("size", 0), reverse=True)
        return cands[0].get("name")

    @_retry_transient
    def ask(self, system: str, messages: list[dict], **kwargs) -> str:
        msgs = [{"role": "system", "content": system}] + messages
        payload = {"model": self.model, "messages": msgs, "stream": False}
        self.last_usage = None
        data = self._chat(payload)
        self.last_usage = extract_usage(data)
        return (_message_of(data).get("content") or "").strip() or "(empty response)"

    def stream(self, system: str, messages: list[dict], **kwargs):
        msgs = [{"role": "system", "content": system}] + messages
        payload = {"model": self.model, "messages": msgs, "stream": True}
        for chunk in _local_stream(f"{self.base_url}/api/chat", payload, model=self.model):
            delta = _message_of(chunk).get("content") or ""
            if delta:
                yield delta
            if chunk.get("done"):
                break

    def supports_tools(self) -> bool:
        return True  # modern Ollama supports it

    def ask_step(self, system: str, messages: list[dict], tools: list[dict], **kwargs) -> dict:
        """One turn, with the tool calls of the model."""
        msgs = [{"role": "system", "content": system}] + _openai_messages(messages)
        payload = {"model": self.model, "messages": msgs, "tools": _openai_tools(tools),
                   "stream": False}
        self.last_usage = None
        data = self._chat(payload)
        self.last_usage = extract_usage(data)
        msg = _message_of(data)
        calls: list[dict] = []
        for tc in (msg.get("tool_calls") or []):
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") or {}
            if not isinstance(fn, dict):
                fn = {}
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            calls.append({"id": str(tc.get("id") or ""), "name": str(fn.get("name") or ""),
                          "args": args if isinstance(args, dict) else {}})
        return {"text": (msg.get("content") or "").strip(), "tool_calls": calls}

    def ask_with_tools(self, system: str, messages: list[dict], tools: list[dict], on_tool_call=None, **kwargs) -> str:
        from . import tools as brain_tools
        msgs = [{"role": "system", "content": system}] + messages
        for round_no in range(TOOL_ROUNDS):
            payload = {"model": self.model, "messages": msgs, "tools": tools, "stream": False}
            data = self._chat(payload)
            msg = _message_of(data)
            tool_calls = msg.get("tool_calls") or []
            content = msg.get("content", "")
            if not tool_calls:
                return (content or "").strip() or "(empty response)"
            # Append assistant turn
            msgs.append(msg)
            # Execute each tool
            for tc in tool_calls:
                fn = tc.get("function") or {}
                if not isinstance(fn, dict):
                    fn = {}
                tname = fn.get("name")
                targs = fn.get("arguments", {})
                if isinstance(targs, str):
                    try:
                        targs = json.loads(targs)
                    except Exception:
                        targs = {}
                # A tool call without a name is not a tool call: it used to
                # crash the whole answer with an AttributeError. Now it is
                # an unknown tool, which is an answer the model can read.
                result = brain_tools.call(tname if isinstance(tname, str) else "", targs)
                if on_tool_call:
                    try:
                        on_tool_call(tname, targs, result)
                    except Exception:
                        pass
                msgs.append({
                    "role": "tool",
                    "content": json.dumps(result, ensure_ascii=False),
                })
            if round_no == TOOL_ROUNDS - 2:
                msgs.append({"role": "user", "content": LAST_ROUND_NOTE})
        return OUT_OF_ROUNDS


# ---------- the local model ----------

def ollama_base_url() -> str:
    """Where the local Ollama listens."""
    return (os.environ.get("OLLAMA_BASE_URL") or DEFAULT_OLLAMA_BASE_URL).rstrip("/")


def ollama_models(base_url: str | None = None) -> list[str]:
    """The models the local Ollama has — empty when it is not running.

    Never raises: Ollama not being there is an answer, not an error.
    """
    url = (base_url or ollama_base_url()).rstrip("/")
    try:
        data = _local_request(f"{url}/api/tags", timeout=LOCAL_PROBE_TIMEOUT)
    except Exception:
        return []
    models = [m for m in (data.get("models") or []) if isinstance(m, dict)]
    return [str(m.get("name")) for m in models if m.get("name")]


def ollama_pick(base_url: str | None = None) -> str:
    """The local model to use: the biggest chat-capable one Ollama has."""
    url = (base_url or ollama_base_url()).rstrip("/")
    return OllamaProvider._pick_best_local_model(url) or ""

"""The registry of providers: which one answers, and with which key and model.

The brain never talks to a provider directly: it asks the registry which
provider it should use, and the registry answers with one — the one the
person asked for, or the first one that is available.

What lives here:

* The **config**: the file that holds the keys, the models and the endpoints
  of every provider, and the rules of how a key is found (the OS keychain
  first, the config file when there is no keychain).
* The **defaults**: the model of each provider, and the endpoint it is
  reached at.
* The **selection**: the order the providers are tried in when nobody chose
  one (the local one first), the cooldown of a provider that just failed, and
  the events that record a switch.
* The **errors**: what is raised when a provider cannot be used.

It was part of ``brain.py``. It lives here because it is a piece with its own
rules — which provider, with which key — and none of the talking to one.
``brain.py`` re-exports the names, so every caller that reached for
``brain.resolve_provider`` (or for the status of the providers) keeps working.

The provider classes stay in ``brain.py``: they are the code that speaks each
API. The registry asks the brain module for them — late, because the brain
imports this module — and it asks it for the names the brain re-exports, so
a caller that patched one of them there is seen here as well.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import deque
from pathlib import Path
from types import ModuleType
from typing import Any

from . import app_paths as _app_paths
from . import byok_keys
from .brain_local import DEFAULT_OLLAMA_BASE_URL, DEFAULT_OLLAMA_MODEL, MockProvider, Provider
from .fileperms import restrict_to_owner

log = logging.getLogger(__name__)


# ---------- the seam with the brain ----------

def _brain_module() -> ModuleType:
    """The brain module — imported late.

    The brain re-exports the names of this module, and the callers (and the
    tests) patch them there, so the registry asks the brain module what it
    holds before it uses its own. The import is late on purpose: the brain
    imports this module.
    """
    from . import brain
    return brain


def _seam(name: str, own: Any) -> Any:
    """What the brain module holds under ``name``: ours, unless it was patched.

    ``own`` is what this module has under that name, and the brain re-exports
    it, so the two hold the same object. When the brain holds another one, a
    caller patched it there — and that one is the one to use.
    """
    value = getattr(_brain_module(), name, None)
    return own if value is None or value is own else value


# ---------- the config ----------

# The file that holds the keys, the models and the endpoints of the providers.
CONFIG_PATH = _app_paths.config_path()

# The model of each provider, when the person has not chosen one.
DEFAULT_MODELS = {
    "anthropic": "claude-3-5-sonnet-latest",
    "openai":    "gpt-4o-mini",
    # The local one has its own default in brain_local, next to the provider.
    "ollama":    DEFAULT_OLLAMA_MODEL,
    # MiniMax retired MiniMax-M2.7 (404 "is no longer available", code 2069) while
    # its /models list still showed it. The default is the flash model of the
    # M3.1 line; a session that names an older model on purpose still works
    # with it (the model of a session is the one it was created with).
    "minimax":   "MiniMax-M3.1-Flash",
    "gateway":   "openai/gpt-4o-mini",
    "mock":      "mock-1",
}

# The endpoint each provider is reached at. The first-run wizard fills these
# in on its own: the person picks a provider and pastes a key, never a URL.
# They are the endpoints the providers use by themselves, so a key bought the
# ordinary way works right away (MiniMax's Coding Plan is a subscription of
# its own, and the person who has one sets it as MINIMAX_BASE_URL). The local
# one has its own default in brain_local, next to the provider.
RECOMMENDED_BASE_URLS = {
    "anthropic": "https://api.anthropic.com",
    "openai": "https://api.openai.com/v1",
    "minimax": "https://api.minimaxi.chat/v1",
    "ollama": DEFAULT_OLLAMA_BASE_URL,
}

# Config keys that hold a provider's API key (BYOK).
_PROVIDER_KEY_FIELD = {
    "anthropic": "anthropic_api_key",
    "openai": "openai_api_key",
    "minimax": "minimax_api_key",
    "gateway": "gateway_api_key",
}

# The providers the app knows, in the order the status page shows them.
_PROVIDER_NAMES = ("anthropic", "openai", "minimax", "gateway", "ollama", "mock")


def _config_path() -> Path:
    """Where the config file is — the brain's, when a caller moved it."""
    return _seam("CONFIG_PATH", CONFIG_PATH)


def _load_config() -> dict:
    path = _config_path()
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_config(cfg: dict) -> None:
    # Atomic replace + owner-only perms: config.json may still hold plaintext
    # BYOK keys when the OS keychain is unavailable (see byok_keys).
    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    restrict_to_owner(tmp)
    os.replace(tmp, path)


def _config() -> dict:
    """The config, as the brain module reads it (a caller may have patched it)."""
    return _seam("_load_config", _load_config)()


def _store_config(cfg: dict) -> None:
    """Write the config, as the brain module writes it."""
    _seam("_save_config", _save_config)(cfg)


def set_config(key: str, value: str) -> None:
    """Store a config value in config.json (see app_paths.config_path)."""
    cfg = _config()
    cfg[key] = value
    _store_config(cfg)


# ---------- the order the providers are tried in ----------

# The order the brain tries providers in when nobody chose one. Local first.
_AUTO_ORDER = ("ollama", "anthropic", "openai", "gateway", "minimax", "mock")


def _auto_order(cfg: dict | None = None) -> list[str]:
    """The order the providers are tried in when nobody chose one.

    Local first: Ollama, then an OpenAI-compatible server on this machine,
    then the cloud providers, and the mock as a safe floor. The same rule
    the media providers follow — work done here is free and private.
    """
    cfg = cfg if cfg is not None else {}
    order = list(_AUTO_ORDER)
    openai_base = os.environ.get("OPENAI_BASE_URL") or cfg.get("openai_base_url")
    if _on_this_machine(openai_base):
        order.remove("openai")
        order.insert(1, "openai")
    return order


def _order(cfg: dict | None = None) -> list[str]:
    """The order the providers are tried in — as the brain module has it."""
    return list(_seam("_auto_order", _auto_order)(cfg))


def _local_endpoint(base_url: str | None) -> bool:
    """Is this endpoint on this machine?

    Local work is free, private and has no rate limit, so a local server is
    used before a cloud one — the same rule the media providers follow.
    """
    if not base_url:
        return False
    host = base_url.split("//")[-1].split("/")[0].split(":")[0].strip().lower()
    if not host:
        return False
    return host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith(".local")


def _on_this_machine(base_url: str | None) -> bool:
    """Is this endpoint on this machine — as the brain module has it."""
    return bool(_seam("_local_endpoint", _local_endpoint)(base_url))


# ---------- the cooldown of a provider that just failed ----------

# Fix #2 follow-up: remember providers that just blew up with auth/balance
# errors so we don't keep hammering them for the next 10 minutes.
_PROVIDER_LAST_FAILURE: dict[str, float] = {}
_PROVIDER_COOLDOWN_SECONDS = 600  # 10 min


def _failures() -> dict[str, float]:
    """The providers that failed recently — the brain's, when it was patched."""
    return _seam("_PROVIDER_LAST_FAILURE", _PROVIDER_LAST_FAILURE)


def _provider_is_in_cooldown(name: str) -> bool:
    ts = _failures().get(name)
    if not ts:
        return False
    if (time.time() - ts) > _PROVIDER_COOLDOWN_SECONDS:
        _failures().pop(name, None)
        return False
    return True


def _mark_provider_failure(name: str) -> None:
    _failures()[name] = time.time()
    log.warning("provider %s marked failed; cooldown %ss begins", name, _PROVIDER_COOLDOWN_SECONDS)


def _clear_provider_failure(name: str) -> None:
    if name in _failures():
        _failures().pop(name, None)


def _provider_cooldown_remaining(name: str) -> int:
    """Seconds left in ``name``'s cooldown (0 if none)."""
    ts = _failures().get(name)
    if not ts:
        return 0
    return max(0, int(round(ts + _PROVIDER_COOLDOWN_SECONDS - time.time())))


def _in_cooldown(name: str) -> bool:
    """Is a provider cooling down — as the brain module has it."""
    return bool(_seam("_provider_is_in_cooldown", _provider_is_in_cooldown)(name))


def _cooldown_left(name: str) -> int:
    """Seconds left in the cooldown of a provider — as the brain module has it."""
    return int(_seam("_provider_cooldown_remaining", _provider_cooldown_remaining)(name))


# ---------- the events that record a switch ----------

# Every time provider resolution switches away from what was configured or
# requested we record it here (and log a WARNING), so the switch is never
# silent. Bounded, in-memory, process-local; exposed via
# recent_provider_events() and GET /api/providers/events.
_PROVIDER_EVENTS: deque[dict] = deque(maxlen=100)
_PROVIDER_EVENTS_LOCK = threading.Lock()


def _events() -> deque:
    """The events recorded so far — the brain's, when it was patched."""
    return _seam("_PROVIDER_EVENTS", _PROVIDER_EVENTS)


def _record_provider_event(kind: str, **fields) -> dict:
    event = {"ts": int(time.time()), "kind": kind, **fields}
    with _PROVIDER_EVENTS_LOCK:
        _events().append(event)
    log.warning("provider event %s: %s", kind,
                ", ".join(f"{k}={v}" for k, v in fields.items()))
    return event


def _record(kind: str, **fields) -> dict:
    """Record an event — as the brain module records it."""
    return _seam("_record_provider_event", _record_provider_event)(kind, **fields)


def recent_provider_events(limit: int = 50) -> list[dict]:
    """Most recent provider fallback/refusal events, newest first."""
    with _PROVIDER_EVENTS_LOCK:
        items = list(_events())
    return items[::-1][: max(0, limit)]


# ---------- the errors of the registry ----------

class ProviderError(RuntimeError):
    """A provider call failed with a user-actionable condition (auth, balance, rate, downstream).
    The .code attribute holds a stable identifier so the UI can pick an appropriate
    remedy; .message is safe-to-show for the user."""

    def __init__(self, code: str, message: str, status: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class ProviderUnavailableError(ProviderError):
    """An explicitly requested provider can't be used right now (e.g. cooldown).

    Raised instead of silently switching to another provider."""

    def __init__(self, provider: str, reason: str, message: str, *,
                 model: str | None = None, retry_after: int | None = None):
        super().__init__("provider_unavailable", message, status=503)
        self.provider = provider
        self.reason = reason
        self.model = model
        self.retry_after = retry_after

    def payload(self) -> dict:
        """Stable, secret-free JSON body for HTTP/SSE responses. The UI keys
        off ``error == "provider_unavailable"`` and shows ``provider``."""
        return {
            "ok": False,
            "error": "provider_unavailable",
            "code": "provider_unavailable",
            "provider": self.provider,
            "model": self.model,
            "retry_after": self.retry_after,
            "reason": self.reason,
            "message": self.message,
        }


class UnknownProviderError(ProviderError, ValueError):
    """The name of a provider that nobody knows.

    A ``ProviderError`` first: the routes answer a provider problem with a
    friendly message and a stable code, and a provider that does not exist
    is one of them. A ``ValueError`` as well: the callers that always caught
    a ``ValueError`` here keep catching it.
    """

    def __init__(self, name: str):
        super().__init__(
            "unknown_provider",
            f"unknown provider: {name}. The providers are: "
            + ", ".join(_PROVIDER_NAMES),
            400,
        )
        self.provider = name


# ---------- the providers themselves ----------

def _provider_class(name: str) -> Any:
    """The class of a provider.

    The ones that speak an API live in the brain (they are the code that
    talks to it); the local ones live in ``brain_local``. They are asked for
    late, because the brain imports this module.
    """
    brain = _brain_module()
    return {
        "anthropic": brain.AnthropicProvider,
        "openai": brain.OpenAIProvider,
        "minimax": brain.MiniMaxProvider,
        "gateway": brain.GatewayProvider,
        "ollama": brain.OllamaProvider,
        "mock": brain.MockProvider,
    }[name]


def list_providers_status() -> list[dict]:
    cfg = _config()
    out = []
    for name in _PROVIDER_NAMES:
        cls = _provider_class(name)
        if name == "anthropic":
            p = cls(api_key=byok_keys.get_api_key("anthropic", cfg))
        elif name == "openai":
            p = cls(api_key=byok_keys.get_api_key("openai", cfg),
                    base_url=os.environ.get("OPENAI_BASE_URL") or cfg.get("openai_base_url"))
        elif name == "minimax":
            p = cls(api_key=byok_keys.get_api_key("minimax", cfg),
                    base_url=os.environ.get("MINIMAX_BASE_URL") or cfg.get("minimax_base_url"))
        elif name == "gateway":
            p = cls(api_key=byok_keys.get_api_key("gateway", cfg),
                    model=cfg.get("gateway_model"),
                    base_url=os.environ.get("GATEWAY_BASE_URL") or cfg.get("gateway_base_url"))
        elif name == "ollama":
            p = cls(model=os.environ.get("OLLAMA_MODEL") or cfg.get("ollama_model"))
        else:
            p = cls()
        row = {"name": name, "available": p.available(), "model": getattr(p, "model", None),
               "base_url": getattr(p, "base_url", "") or "",
               "local": _on_this_machine(getattr(p, "base_url", "") or ""),
               "key_storage": byok_keys.key_storage(name, cfg) if name in byok_keys.PROVIDERS else None}
        if name == "minimax":
            row["plan"] = "coding" if isinstance(p, cls) and p._anthropic() else "payg"
        out.append(row)
    return out


def _status() -> list[dict]:
    """The status of the providers — as the brain module has it."""
    return _seam("list_providers_status", list_providers_status)()


def resolve_provider(name: str | None = None, *, model: str | None = None,
                     strict: bool | None = None) -> Provider:
    """Pick a provider by name, or auto-pick the first available.

    ``model`` pins the model for this call only (it wins over the global
    ``BRAIN_MODEL`` / ``OLLAMA_MODEL`` env and config), so parallel callers can
    use different models of the same provider. It only applies to an explicit
    provider; with ``auto`` it is ignored (models are provider-specific).

    ``strict`` (default: True when ``name`` is passed explicitly and isn't
    ``"auto"``) refuses to switch providers: a requested provider in cooldown
    raises :class:`ProviderUnavailableError` instead of falling back. Non-strict
    resolution (no name → env/config default) keeps the historic fallback to
    ``auto`` but records it via :func:`recent_provider_events` + a WARNING log
    and tags the returned provider with ``fallback_from``.

    Auto priority (Fix #2): local Ollama first when up; then byok cloud providers
    in their declared order; finally mock as a guaranteed safe fallback.
    The order before this fix favored MiniMax just because it had a key configured,
    even when balance was 0 — so the user saw a 402 every time instead of a
    perfectly working local LLM sitting at :11434.
    """
    if strict is None:
        strict = name is not None and name != "" and name.lower() != "auto"
    cfg = _config()
    name = (name or os.environ.get("BRAIN_PROVIDER") or cfg.get("default_provider") or "auto").lower()
    fallback_from: str | None = None
    if name != "auto" and _in_cooldown(name):
        if strict:
            _record("refused", provider=name, model=model, reason="cooldown")
            raise ProviderUnavailableError(
                name, "cooldown",
                f"Provider '{name}' failed recently and is cooling down "
                f"(up to {_PROVIDER_COOLDOWN_SECONDS // 60} min). It was requested "
                f"explicitly, so ConductLoop won't switch to another provider. "
                f"Check its key/balance or pick another provider.",
                model=model, retry_after=_cooldown_left(name),
            )
        # Non-strict (configured default): keep the historic behaviour — fall
        # through to a working provider — but never silently.
        fallback_from = name
        name = "auto"
    if name == "auto":
        if model:
            log.debug("resolve_provider: model %r ignored in auto mode", model)
        # Local first: Ollama, then an OpenAI-compatible server on this
        # machine, then the cloud providers, and the mock as a safe floor.
        order = _order(cfg)
        status = _status()
        chosen: Provider = MockProvider()
        for n in order:
            if any(s["name"] == n and s["available"] for s in status) \
                    and not _in_cooldown(n):
                chosen = _resolve(n, strict=False)
                break
        if fallback_from:
            _record("fallback", requested=fallback_from,
                    chosen=chosen.name, reason="cooldown")
            chosen.fallback_from = fallback_from  # type: ignore[attr-defined]
        return chosen
    if name == "anthropic":
        return _provider_class("anthropic")(
            api_key=byok_keys.get_api_key("anthropic", cfg),
            model=model or os.environ.get("BRAIN_MODEL") or cfg.get("anthropic_model"),
        )
    if name == "openai":
        return _provider_class("openai")(
            api_key=byok_keys.get_api_key("openai", cfg),
            model=model or os.environ.get("BRAIN_MODEL") or cfg.get("openai_model"),
            base_url=os.environ.get("OPENAI_BASE_URL") or cfg.get("openai_base_url"),
        )
    if name == "minimax":
        return _provider_class("minimax")(
            api_key=byok_keys.get_api_key("minimax", cfg),
            model=model or os.environ.get("BRAIN_MODEL") or cfg.get("minimax_model"),
            base_url=os.environ.get("MINIMAX_BASE_URL") or cfg.get("minimax_base_url"),
        )
    if name == "gateway":
        return _provider_class("gateway")(
            api_key=byok_keys.get_api_key("gateway", cfg),
            model=model or os.environ.get("BRAIN_MODEL") or cfg.get("gateway_model"),
            base_url=os.environ.get("GATEWAY_BASE_URL") or cfg.get("gateway_base_url"),
        )
    if name == "ollama":
        return _provider_class("ollama")(
            model=model or os.environ.get("OLLAMA_MODEL") or cfg.get("ollama_model"),
            base_url=os.environ.get("OLLAMA_BASE_URL") or cfg.get("ollama_base_url", DEFAULT_OLLAMA_BASE_URL),
        )
    if name == "mock":
        return MockProvider(model=model)
    raise UnknownProviderError(name)


def _resolve(name: str, *, strict: bool) -> Provider:
    """Pick a provider by name — as the brain module picks it."""
    return _seam("resolve_provider", resolve_provider)(name, strict=strict)


def set_provider_key(provider: str, *, api_key: str | None = None,
                     model: str | None = None, base_url: str | None = None,
                     make_default: bool = False) -> list[dict]:
    """BYOK: store a provider's API key / model / base_url locally.
    Returns the updated provider status list. Keys go to the OS keychain when
    available (config.json keeps only a ref) and otherwise to config.json on
    this machine, as before (see byok_keys). Never transmitted anywhere except
    to the provider."""
    provider = (provider or "").lower().strip()
    if provider not in ("anthropic", "openai", "minimax", "gateway", "ollama"):
        raise ValueError(f"unknown provider: {provider}")
    cfg = _config()
    if api_key is not None and provider in _PROVIDER_KEY_FIELD:
        byok_keys.store_api_key(provider, api_key, cfg)
    if model:
        cfg[f"{provider}_model"] = model.strip()
    if base_url:
        cfg[f"{provider}_base_url"] = base_url.strip()
    if make_default:
        cfg["default_provider"] = provider
    _store_config(cfg)
    return _status()

"""The registry of the providers, in its own module.

What used to live inside brain.py, next to the providers themselves:

* the config that holds the keys, the models and the endpoints of every
  provider, and the rules of how a key is found,
* the defaults: the model of each provider and the endpoint it is reached at,
* the selection: the order the providers are tried in when nobody chose one,
  the cooldown of a provider that just failed, and the events that record a
  switch,
* the errors: what is raised when a provider cannot be used.

They are now ops_dashboard/brain_registry.py, and brain.py re-exports the
names they had — this file pins both halves of that move:

* the behaviour (which provider is picked, what is remembered, what is
  refused), and
* the compatibility of the re-exports, so no caller has to change.

Everything in here is generic on purpose: a model called northwind-1, a
person called alex, and no path of anybody's disk.
"""
from __future__ import annotations

import json

import pytest

from ops_dashboard import brain, brain_registry


@pytest.fixture(autouse=True)
def isolated_registry(tmp_path, monkeypatch):
    """The registry keeps the keys and the models of the providers in its
    config file, and remembers the failures in memory: the tests must not
    write to the real one, nor leave a failure behind."""
    monkeypatch.setattr(brain, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.delenv("BRAIN_PROVIDER", raising=False)
    brain._PROVIDER_LAST_FAILURE.clear()
    brain._PROVIDER_EVENTS.clear()
    yield


# ── the move itself ───────────────────────────────────────────────────────

def test_the_registry_lives_in_its_own_module():
    assert brain.resolve_provider is brain_registry.resolve_provider
    assert brain.list_providers_status is brain_registry.list_providers_status
    assert brain.set_provider_key is brain_registry.set_provider_key
    assert brain.recent_provider_events is brain_registry.recent_provider_events
    assert brain.set_config is brain_registry.set_config
    assert brain.ProviderError is brain_registry.ProviderError
    assert brain.ProviderUnavailableError is brain_registry.ProviderUnavailableError


def test_brain_still_answers_to_the_names_it_always_had():
    # The routes, the team chat, the sessions and the CLI reach for these
    # names: they are part of the app's surface.
    for name in ("resolve_provider", "list_providers_status", "set_provider_key",
                 "recent_provider_events", "set_config", "ProviderError",
                 "ProviderUnavailableError", "CONFIG_PATH", "DEFAULT_MODELS",
                 "RECOMMENDED_BASE_URLS", "_load_config", "_save_config",
                 "_auto_order", "_local_endpoint", "_mark_provider_failure",
                 "_clear_provider_failure", "_provider_is_in_cooldown",
                 "_provider_cooldown_remaining", "_record_provider_event",
                 "_PROVIDER_LAST_FAILURE", "_PROVIDER_EVENTS"):
        assert hasattr(brain, name), name


def test_the_registry_and_the_brain_share_the_state():
    # One registry, one memory of what failed: the brain's names and the
    # module's are the same objects, not two copies of them.
    assert brain._PROVIDER_LAST_FAILURE is brain_registry._PROVIDER_LAST_FAILURE
    assert brain._PROVIDER_EVENTS is brain_registry._PROVIDER_EVENTS


def test_a_patch_on_the_brain_is_heard_by_the_registry(monkeypatch):
    """The callers patch the brain, and the registry has to hear it.

    That is the promise of the re-exports: the names the brain holds are the
    names the registry uses.
    """
    monkeypatch.setattr(brain, "list_providers_status",
                        lambda: [{"name": "mock", "available": True}])
    assert brain_registry.resolve_provider("auto").name == "mock"


def test_a_patched_config_of_the_brain_is_heard_by_the_registry(monkeypatch):
    monkeypatch.setattr(brain, "_load_config", lambda: {"default_provider": "mock"})
    assert brain_registry.resolve_provider().name == "mock"


def test_a_replaced_state_of_the_brain_is_heard_by_the_registry(monkeypatch):
    """A caller that replaces the memory of what failed is heard too."""
    monkeypatch.setattr(brain, "_PROVIDER_LAST_FAILURE", {})
    brain_registry._mark_provider_failure("northwind")
    assert brain._PROVIDER_LAST_FAILURE["northwind"]
    assert brain_registry._provider_is_in_cooldown("northwind") is True


def test_a_moved_config_of_the_brain_is_heard_by_the_registry(tmp_path, monkeypatch):
    moved = tmp_path / "elsewhere.json"
    moved.write_text(json.dumps({"default_provider": "mock"}), encoding="utf-8")
    monkeypatch.setattr(brain, "CONFIG_PATH", moved)
    assert brain_registry._load_config()["default_provider"] == "mock"


# ── which provider answers ───────────────────────────────────────────────

def test_a_named_provider_is_the_one_asked_for():
    provider = brain_registry.resolve_provider("mock", model="northwind-1")
    assert provider.name == "mock"
    assert provider.model == "northwind-1"


def test_the_model_of_the_call_wins_over_the_one_of_the_config(monkeypatch):
    monkeypatch.setattr(brain, "_load_config", lambda: {"openai_model": "alex-global"})
    assert brain_registry.resolve_provider("openai", model="northwind-1").model == "northwind-1"
    assert brain_registry.resolve_provider("openai").model == "alex-global"


def test_the_model_of_the_call_wins_over_the_environment(monkeypatch):
    monkeypatch.setenv("BRAIN_MODEL", "northwind-env")
    assert brain_registry.resolve_provider("openai", model="northwind-1").model == "northwind-1"
    assert brain_registry.resolve_provider("openai").model == "northwind-env"


def test_an_unknown_provider_is_refused():
    with pytest.raises(ValueError):
        brain_registry.resolve_provider("northwind")


def test_the_local_one_is_tried_first():
    order = brain_registry._auto_order({})
    assert order == list(brain_registry._AUTO_ORDER)
    assert order[0] == "ollama"
    assert order[-1] == "mock"


def test_a_server_on_this_machine_is_tried_before_the_cloud():
    order = brain_registry._auto_order({"openai_base_url": "http://127.0.0.1:1234/v1"})
    assert order.index("openai") < order.index("anthropic")


def test_the_configured_default_is_the_one_that_answers(monkeypatch):
    monkeypatch.setattr(brain, "_load_config", lambda: {"default_provider": "mock"})
    assert brain_registry.resolve_provider().name == "mock"


# ── the endpoints of the providers ────────────────────────────────────────

@pytest.mark.parametrize("url", ["http://localhost:11434", "http://127.0.0.1:1234/v1",
                                 "http://mac.local:8080", "http://0.0.0.0:9000"])
def test_an_endpoint_on_this_machine_is_local(url):
    assert brain_registry._local_endpoint(url) is True


@pytest.mark.parametrize("url", ["https://api.openai.com/v1", "", None])
def test_an_endpoint_elsewhere_is_not_local(url):
    assert brain_registry._local_endpoint(url) is False


def test_the_status_of_every_provider_is_listed():
    rows = brain_registry.list_providers_status()
    assert [r["name"] for r in rows] == ["anthropic", "openai", "minimax", "gateway",
                                         "ollama", "mock"]
    mock = next(r for r in rows if r["name"] == "mock")
    assert mock["available"] is True
    assert mock["local"] is False


def test_every_provider_of_the_status_has_a_default_model():
    for row in brain_registry.list_providers_status():
        assert brain_registry.DEFAULT_MODELS.get(row["name"]), row["name"]


def test_the_recommended_endpoints_are_endpoints():
    for name, url in brain_registry.RECOMMENDED_BASE_URLS.items():
        assert url.startswith("https://") or url.startswith("http://"), name


# ── the keys, the models and the endpoints of the config ──────────────────

def test_a_model_and_an_endpoint_are_stored():
    rows = brain_registry.set_provider_key(
        "openai", model="northwind-1", base_url="https://api.northwind.example/v1")
    assert next(r for r in rows if r["name"] == "openai")["base_url"] == \
        "https://api.northwind.example/v1"
    cfg = json.loads(brain.CONFIG_PATH.read_text(encoding="utf-8"))
    assert cfg["openai_model"] == "northwind-1"
    assert cfg["openai_base_url"] == "https://api.northwind.example/v1"


def test_the_provider_that_answers_by_default_can_be_chosen():
    brain_registry.set_provider_key("ollama", make_default=True)
    cfg = json.loads(brain.CONFIG_PATH.read_text(encoding="utf-8"))
    assert cfg["default_provider"] == "ollama"


def test_an_unknown_provider_is_refused_by_the_key():
    with pytest.raises(ValueError):
        brain_registry.set_provider_key("northwind")


def test_the_config_is_read_and_written():
    brain_registry._save_config({"openai_model": "northwind-1"})
    assert brain_registry._load_config()["openai_model"] == "northwind-1"


def test_a_config_value_is_stored():
    brain_registry.set_config("default_provider", "mock")
    assert brain_registry._load_config()["default_provider"] == "mock"


def test_a_config_that_is_not_there_is_an_empty_one():
    assert brain_registry._load_config() == {}


# ── the provider that just failed ─────────────────────────────────────────

def test_a_provider_that_failed_is_remembered():
    brain_registry._mark_provider_failure("openai")
    assert brain_registry._provider_is_in_cooldown("openai") is True
    assert brain_registry._provider_cooldown_remaining("openai") > 0


def test_a_provider_that_failed_is_forgotten():
    brain_registry._mark_provider_failure("openai")
    brain_registry._clear_provider_failure("openai")
    assert brain_registry._provider_is_in_cooldown("openai") is False
    assert brain_registry._provider_cooldown_remaining("openai") == 0


def test_a_provider_that_failed_is_refused_when_it_is_asked_for():
    brain_registry._mark_provider_failure("openai")
    with pytest.raises(brain_registry.ProviderUnavailableError) as exc:
        brain_registry.resolve_provider("openai", model="northwind-1")
    assert exc.value.provider == "openai"
    assert exc.value.reason == "cooldown"
    assert exc.value.model == "northwind-1"
    assert exc.value.payload()["error"] == "provider_unavailable"
    assert exc.value.payload()["provider"] == "openai"


def test_a_provider_that_failed_is_refused_only_when_it_is_asked_for():
    # Asked for by name it is refused; picked by nobody it is simply skipped.
    brain_registry._mark_provider_failure("openai")
    with pytest.raises(brain_registry.ProviderUnavailableError):
        brain_registry.resolve_provider("openai", strict=True)
    assert brain_registry.resolve_provider("openai", strict=False).name != "openai"


# ── the events that record a switch ───────────────────────────────────────

def test_a_refusal_is_recorded():
    brain_registry._mark_provider_failure("openai")
    with pytest.raises(brain_registry.ProviderUnavailableError):
        brain_registry.resolve_provider("openai")
    event = brain_registry.recent_provider_events()[0]
    assert event["kind"] == "refused"
    assert event["provider"] == "openai"
    assert event["reason"] == "cooldown"


def test_the_events_are_the_newest_first():
    brain_registry._record_provider_event("fallback", requested="northwind", chosen="mock")
    brain_registry._record_provider_event("refused", provider="northwind")
    events = brain_registry.recent_provider_events()
    assert [e["kind"] for e in events] == ["refused", "fallback"]


def test_the_events_are_bounded():
    for i in range(120):
        brain_registry._record_provider_event("fallback", requested=f"northwind-{i}")
    events = brain_registry.recent_provider_events(limit=500)
    assert len(events) == 100
    assert events[0]["requested"] == "northwind-119"


def test_no_events_are_recorded_when_nothing_switches():
    brain_registry.resolve_provider("mock")
    assert brain_registry.recent_provider_events() == []

"""Provider resilience: a provider that fails must not take the app down.

The brain talks to providers that are not this machine. They answer late,
they answer with a rate limit, they answer with the HTML error page of a
proxy, they answer with a model they retired last week, and sometimes they
answer with the key they were given in the body of the error.

None of that may crash the app, and none of it may put a key on the screen.
Every answer here is a mock: the urllib calls and the HTTP of the SDKs are
answered by the test itself, so not one socket is opened.

    pytest tests/test_providers_resilience.py -v
"""
from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request

import httpx
import pytest

from ops_dashboard import brain

# A key that works on no account: the tests only need something that looks
# like one, so that a leak of it would be visible.
FAKE_KEY = "sk-test-not-a-real-key-0123456789"

# Where the mocked providers live. It is not a real host and it is never
# resolved: the HTTP of the test is answered by the test.
FAKE_BASE_URL = "https://provider.invalid/v1"


# ── the HTTP of the tests ──────────────────────────────────────────────────

class _FakeResponse:
    """The body of a mocked urllib answer."""

    def __init__(self, body: bytes = b""):
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class _URLMock:
    """A mocked ``urllib.request.urlopen``: it answers, it never dials out."""

    def __init__(self):
        self.requests: list = []
        self.answer: object = b""
        self.error: Exception | None = None

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return _FakeResponse(self.answer)


def _transport(status: int = 200, body: bytes = b"{}", content_type: str = "application/json"):
    """An httpx transport that answers every request the same way."""
    def handler(request):
        return httpx.Response(status, content=body,
                              headers=dict([("content-type", content_type)]))
    return httpx.MockTransport(handler)


def _provider(handler, *, key: str = FAKE_KEY):
    """A provider whose HTTP is the mock — no socket is ever opened."""
    provider = brain.MiniMaxProvider(api_key=key, base_url=FAKE_BASE_URL)

    def _client():
        import openai
        return openai.OpenAI(
            api_key=key, base_url=FAKE_BASE_URL, max_retries=0,
            http_client=httpx.Client(transport=handler))

    provider._client = _client
    return provider


def _ask(provider) -> brain.ProviderError:
    """Ask the provider and translate the failure the way the app does."""
    try:
        provider.ask("system", [dict(role="user", content="hello")])
    except Exception as e:
        return brain._translate_provider_error(e, provider.name)
    raise AssertionError("the call was supposed to fail")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No key of the machine, no config of the machine, no network."""
    for var in ("BRAIN_PROVIDER", "BRAIN_MODEL", "OLLAMA_MODEL", "ANTHROPIC_API_KEY",
                "OPENAI_API_KEY", "MINIMAX_API_KEY", "GATEWAY_API_KEY",
                "OPENAI_BASE_URL", "MINIMAX_BASE_URL", "GATEWAY_BASE_URL",
                "OLLAMA_BASE_URL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(brain, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(brain, "_PROVIDER_LAST_FAILURE", {})
    # The urllib of the tests: every call is answered here.
    url_mock = _URLMock()
    monkeypatch.setattr(urllib.request, "urlopen", url_mock)
    # And a socket that never dials out: a call that tried to reach the
    # network would fail the test instead of leaving the machine.
    def _no_socket(self, address):
        raise AssertionError(f"a real network call was attempted: {address!r}")
    monkeypatch.setattr(socket.socket, "connect", _no_socket)
    return url_mock


# ── the provider that does not exist ───────────────────────────────────────

def test_an_unknown_provider_is_a_structured_error():
    """A name nobody knows is an error with a code, not a crash."""
    with pytest.raises(brain.UnknownProviderError) as exc:
        brain.resolve_provider("nobody")
    err = exc.value
    assert err.code == "unknown_provider"
    assert err.status == 400
    assert "nobody" in err.message
    assert "minimax" in err.message          # it says what there is
    assert isinstance(err, brain.ProviderError)
    assert isinstance(err, ValueError)        # the old callers still catch it


# ── the provider without a key ─────────────────────────────────────────────

def test_a_provider_without_a_key_says_what_to_do():
    """No key is a clean, actionable error — not a traceback of the SDK."""
    provider = brain.resolve_provider("openai")
    assert provider.available() is False
    err = _ask(provider)
    assert err.code == "missing_api_key"
    assert "Credentials" in err.message
    assert err.status == 401


# ── the default model of MiniMax ───────────────────────────────────────────

def test_the_default_minimax_model_is_the_flash_model(monkeypatch):
    monkeypatch.setenv("MINIMAX_API_KEY", FAKE_KEY)
    assert brain.DEFAULT_MODELS["minimax"] == "MiniMax-M3.1-Flash"
    assert brain.resolve_provider("minimax").model == "MiniMax-M3.1-Flash"


# ── the answers of a provider that is having a bad day ────────────────────

def test_a_rate_limit_is_a_clean_error():
    err = _ask(_provider(_transport(429, json.dumps(
        dict(error=dict(message="Rate limit reached"))).encode())))
    assert err.code == "rate_limited"
    assert err.status == 429
    assert "rate-limited" in err.message
    assert FAKE_KEY not in err.message


def test_a_server_error_is_a_clean_error():
    err = _ask(_provider(_transport(500, b"the provider is having a bad day")))
    assert err.code == "provider_down"
    assert "down or unstable" in err.message


def test_a_bad_gateway_is_a_clean_error():
    err = _ask(_provider(_transport(502, b"bad gateway")))
    assert err.code == "provider_down"
    assert FAKE_KEY not in err.message


def test_a_timeout_is_a_clean_error():
    """A timeout is the way to the provider that failed, not the provider."""
    def handler(request):
        raise httpx.ReadTimeout("the provider did not answer in time", request=request)
    err = _ask(_provider(httpx.MockTransport(handler)))
    assert err.code == "unreachable"
    assert "Cannot reach the provider" in err.message


def test_an_answer_that_is_not_json_is_a_clean_error():
    """The HTML error page of a proxy is not a chat answer."""
    err = _ask(_provider(_transport(200, b"<html>gateway error</html>",
                                     content_type="text/html")))
    assert err.code == "invalid_response"
    assert "gateway error" not in err.message   # the raw body never shows up
    assert FAKE_KEY not in err.message


def test_an_empty_answer_is_a_clean_error():
    err = _ask(_provider(_transport(200, b"{}")))
    assert err.code == "invalid_response"
    assert err.status == 502


def test_an_unknown_model_is_a_clean_error():
    err = _ask(_provider(_transport(404, json.dumps(
        dict(error=dict(message="The model retired-model is no longer available"))).encode())))
    assert err.code == "model_unavailable"
    assert "retired-model" in err.message


# ── the key never reaches the screen ───────────────────────────────────────

def test_a_key_in_the_body_of_the_error_never_reaches_the_message():
    """A provider (or a proxy) that echoes the key must not leak it."""
    body = json.dumps(dict(error=dict(message=f"Invalid token {FAKE_KEY}"))).encode()
    err = _ask(_provider(_transport(403, body)))
    assert FAKE_KEY not in err.message
    assert "***" in err.message


# ── the provider of the semantic search (the one that speaks urllib) ───────

def test_the_embedding_provider_turns_a_rate_limit_into_a_clean_error(monkeypatch, isolated):
    from ops_dashboard import embeddings
    monkeypatch.setenv("MINIMAX_API_KEY", FAKE_KEY)
    monkeypatch.setenv("MINIMAX_BASE_URL", "https://provider.invalid")
    isolated.error = urllib.error.HTTPError(
        "https://provider.invalid/v1/embeddings", 429, "Too Many Requests", {}, None)
    with pytest.raises(embeddings.EmbeddingsUnavailable) as exc:
        embeddings._embed_remote("a question")
    assert "429" in str(exc.value)
    assert FAKE_KEY not in str(exc.value)


def test_the_embedding_provider_turns_a_broken_answer_into_a_clean_error(monkeypatch, isolated):
    from ops_dashboard import embeddings
    monkeypatch.setenv("MINIMAX_API_KEY", FAKE_KEY)
    monkeypatch.setenv("MINIMAX_BASE_URL", "https://provider.invalid")
    isolated.answer = b"<html>not json</html>"
    with pytest.raises(embeddings.EmbeddingsUnavailable) as exc:
        embeddings._embed_remote("a question")
    assert "not json" not in str(exc.value)
    assert FAKE_KEY not in str(exc.value)


def test_the_only_door_out_is_the_mock(isolated):
    """The urllib of the app is answered by the test; a socket never dials out."""
    isolated.answer = b"{}"
    with urllib.request.urlopen("https://provider.invalid/v1/embeddings") as resp:
        assert resp.read() == b"{}"
    assert len(isolated.requests) == 1
    # The guard of the fixture: a real connection would fail the test.
    with pytest.raises(AssertionError):
        socket.socket().connect(("127.0.0.1", 9))

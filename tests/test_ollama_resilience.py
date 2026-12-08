"""The local provider when the local server is not there.

Ollama runs on this machine: it is the provider that needs no key, and the
one a person picks when the machine must stay offline. It is also the one
that is not always there — it is not running, it is busy, the model was
never pulled, or the port answers with something that is not Ollama at all.

None of that may crash ConductLoop: the person has to get a message that
says what to do about it. Every answer here is a mock — the urllib of the
test answers every call — so not one socket is opened.

    pytest tests/test_ollama_resilience.py -v
"""
from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request

import pytest

from ops_dashboard import brain, brain_local

# The model the tests ask for, and the server they ask it to. Neither is
# a real host: the HTTP of the test is answered by the test.
FAKE_MODEL = "northwind-1"
FAKE_BASE_URL = "http://127.0.0.1:11434"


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
        self.answer: bytes = b"{}"
        self.error: Exception | None = None

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return _FakeResponse(self.answer)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No environment of the machine, no config of the machine, no network."""
    for var in ("OLLAMA_BASE_URL", "OLLAMA_MODEL", "BRAIN_PROVIDER", "BRAIN_MODEL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(brain, "CONFIG_PATH", tmp_path / "config.json")
    # The urllib of the tests: every call is answered here.
    url_mock = _URLMock()
    monkeypatch.setattr(urllib.request, "urlopen", url_mock)

    # And a socket that never dials out: a call that tried to reach the
    # network would fail the test instead of leaving the machine.
    def _no_socket(self, address):
        raise AssertionError(f"a real network call was attempted: {address!r}")

    monkeypatch.setattr(socket.socket, "connect", _no_socket)
    return url_mock


def _provider() -> brain_local.OllamaProvider:
    """The local provider, pointed at the mocked server."""
    return brain_local.OllamaProvider(model=FAKE_MODEL, base_url=FAKE_BASE_URL)


def _ask(provider) -> brain.ProviderError:
    """Ask the provider and return the error it raised."""
    with pytest.raises(brain.ProviderError) as exc:
        provider.ask("system", [dict(role="user", content="hello")])
    return exc.value


# ── the server that is not there ──────────────────────────────────────────

@pytest.mark.parametrize("failure", [
    ConnectionRefusedError(111, "Connection refused"),
    urllib.error.URLError("connection refused"),
])
def test_ollama_that_is_not_running_says_so(isolated, failure):
    """Ollama is not running: a message that says so, not a traceback."""
    isolated.error = failure
    err = _ask(_provider())
    assert err.code == "unreachable"
    assert "not running" in err.message
    assert "Ollama" in err.message
    assert "ConnectionRefusedError" not in err.message


def test_a_timeout_is_a_clean_error(isolated, monkeypatch):
    """A local model that is busy must not hold the person hostage."""
    monkeypatch.setattr("time.sleep", lambda _s: None)
    isolated.error = TimeoutError("timed out")
    err = _ask(_provider())
    assert err.code == "unreachable"
    assert "time" in err.message
    assert "TimeoutError" not in err.message


def test_a_server_that_is_not_there_has_no_models(isolated):
    """The status page says so instead of pretending the server is there,
    and the wizard gets no models to offer."""
    isolated.error = ConnectionRefusedError(111, "Connection refused")
    assert _provider().available() is False
    assert brain_local.ollama_models() == []
    assert brain_local.ollama_pick() == ""


def test_the_provider_asks_the_server_it_was_given(isolated):
    """The models are asked of the server of this provider, not of the
    default one: a machine may talk to another machine."""
    isolated.answer = json.dumps(dict(models=[dict(
        name="northwind:14b", size=9000, details=dict(family="llama"))])).encode()
    provider = brain_local.OllamaProvider(base_url=FAKE_BASE_URL)
    assert provider.model == "northwind:14b"
    assert FAKE_BASE_URL in isolated.requests[0].full_url


# ── the model that was never pulled ───────────────────────────────────────

def test_a_model_that_is_not_there_is_a_clean_error(isolated):
    """A 404 is a model that was never pulled: it has to say which one."""
    isolated.error = urllib.error.HTTPError(
        f"{FAKE_BASE_URL}/api/chat", 404, "Not Found", {}, None)
    err = _ask(_provider())
    assert err.code == "model_unavailable"
    assert FAKE_MODEL in err.message
    assert err.status == 404


def test_the_tool_turn_says_the_model_is_missing(isolated):
    """The turn with tools fails the same clean way."""
    isolated.error = urllib.error.HTTPError(
        f"{FAKE_BASE_URL}/api/chat", 404, "Not Found", {}, None)
    with pytest.raises(brain.ProviderError) as exc:
        _provider().ask_step("system", [dict(role="user", content="hello")], [])
    assert exc.value.code == "model_unavailable"
    assert FAKE_MODEL in exc.value.message


# ── the answer that is not an answer ──────────────────────────────────────

def test_an_answer_that_is_not_json_is_a_clean_error(isolated):
    """The HTML error page of a proxy is not a chat answer."""
    isolated.answer = b"<html>not json</html>"
    err = _ask(_provider())
    assert err.code == "invalid_response"
    assert "not json" not in err.message     # the raw body never shows up
    assert "JSONDecodeError" not in err.message


def test_a_broken_json_never_reaches_the_caller(isolated):
    """The crash of a JSON parse is translated, not shown."""
    isolated.answer = b"{not json at all"
    with pytest.raises(brain.ProviderError) as exc:
        _provider().ask("system", [dict(role="user", content="hello")])
    assert not isinstance(exc.value, json.JSONDecodeError)


def test_the_stream_says_the_server_is_not_there(isolated):
    """The streaming answer fails the same way the plain one does."""
    isolated.error = ConnectionRefusedError(111, "Connection refused")
    with pytest.raises(brain.ProviderError) as exc:
        list(_provider().stream("system", [dict(role="user", content="hello")]))
    assert exc.value.code == "unreachable"
    assert "not running" in exc.value.message


# ── the same failures, on the way to the brain ─────────────────────────────

def test_a_raw_404_is_a_model_that_is_not_there():
    """A provider that answers 404 (a model it retired) is a clean error."""
    err = brain._classify_provider_error(
        urllib.error.HTTPError("https://provider.invalid/v1/chat", 404, "Not Found", {}, None),
        "openai")
    assert err.code == "model_unavailable"


def test_a_raw_urllib_timeout_is_unreachable():
    """A timeout is the way to the provider that failed, not the provider."""
    err = brain._classify_provider_error(
        urllib.error.URLError("timed out"), "openai")
    assert err.code == "unreachable"


def test_a_raw_broken_json_is_an_invalid_answer():
    """An answer that is not JSON is not a provider that is down."""
    err = brain._classify_provider_error(
        json.JSONDecodeError("Expecting value", "", 0), "openai")
    assert err.code == "invalid_response"


# ── what the person finally reads ─────────────────────────────────────────

def test_the_brain_shows_the_friendly_error(isolated):
    """The brain translates the failure of the local provider into the error
    the UI shows: the same code, the same message, no traceback."""
    isolated.error = ConnectionRefusedError(111, "Connection refused")
    err = _ask(_provider())
    translated = brain._translate_provider_error(err, "ollama")
    assert translated.code == "unreachable"
    assert translated.message == err.message
    assert "Traceback" not in translated.message


def test_no_socket_is_ever_opened(isolated):
    """The guard of the fixture: a real connection would fail the test."""
    isolated.answer = json.dumps(dict(message=dict(content="the answer"))).encode()
    assert _provider().ask("system", [dict(role="user", content="hi")]) == "the answer"
    assert len(isolated.requests) == 1
    with pytest.raises(AssertionError):
        socket.socket().connect(("127.0.0.1", 9))

"""The prompt cache of the Brain: what it saved, and the card that says it.

Task #284 adds the analytics of the prompt cache to ConductLoop (inspired by
Hermes 1.0 and OpenClaw 2.0): the provider keeps the stable part of a
conversation in its cache and charges less for the tokens it serves from it.
The app writes down what every call did, and the Brain Hub says how many
calls hit the cache, how many tokens that saved and what they were worth.

What is checked here:

* the library: what a cached token is worth (the price of the model), and the
  zeros of a brain that has not called a provider with a cache;
* the rollup: the hit rate, the tokens saved and the per-model rows;
* the API: 200 with the numbers, 400 for a ``days`` that is not a number or
  is not a number of days, and never a 500;
* the page: the card of the cache, the stylesheet that is a file of its own,
  and no inline code at all (the strict policy of the server allows none: no
  inline script, no inline style, no handler);
* the words: the two dictionaries have exactly the same keys and the same
  placeholders in them.

    pytest tests/test_brain_cache_stats.py -q
"""
from __future__ import annotations

import json
import re
import socket
import threading
import urllib.error
import urllib.request
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

HTML = (WEB / "brain.html").read_text(encoding="utf-8")
SCRIPT = (WEB / "brain.js").read_text(encoding="utf-8")
STYLE = (WEB / "brain.css").read_text(encoding="utf-8")
EN = json.loads((I18N / "brain.en.json").read_text(encoding="utf-8"))["brain"]
ES = json.loads((I18N / "brain.es.json").read_text(encoding="utf-8"))["brain"]

# The words of the card of the cache.
CACHE_WORDS = (
    "cache_title",
    "cache_hit_rate",
    "cache_tokens_saved",
    "cache_savings",
    "cache_summary",
    "cache_empty",
    "cache_failed",
)


# ── the environment of the tests ────────────────────────────────────────────

@pytest.fixture()
def env(tmp_path, monkeypatch):
    """A throwaway database with the schema of the app."""
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(tmp_path / "cache.db"))
    import ops_dashboard.db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "cache.db")
    _db.init_db()
    from ops_dashboard import brain_analytics
    return _db, brain_analytics


# ── the library: what a cached token is worth ───────────────────────────────

def test_a_cached_token_is_worth_the_price_of_the_model():
    from ops_dashboard import brain_cache

    # A million tokens of a Sonnet at 3 dollars a million.
    assert brain_cache.price_usd_per_mtok("claude-sonnet-4-5") == 3.0
    assert brain_cache.savings_usd(1_000_000, "claude-sonnet-4-5") == 3.0
    assert brain_cache.savings_usd(500_000, "claude-sonnet-4-5") == 1.5


def test_a_model_that_runs_on_this_machine_saves_no_money():
    from ops_dashboard import brain_cache

    assert brain_cache.price_usd_per_mtok("llama3.2") == 0.0
    assert brain_cache.savings_usd(1_000_000, "ollama/llama3.2") == 0.0


def test_an_unknown_model_is_worth_the_default_price():
    from ops_dashboard import brain_cache

    assert brain_cache.price_usd_per_mtok("") == 1.0
    assert brain_cache.price_usd_per_mtok(None) == 1.0
    assert brain_cache.price_usd_per_mtok("a-model-nobody-knows") == 1.0


def test_no_tokens_saved_is_no_money_saved():
    from ops_dashboard import brain_cache

    assert brain_cache.savings_usd(0, "claude-sonnet-4-5") == 0.0
    assert brain_cache.savings_usd(-10, "claude-sonnet-4-5") == 0.0
    assert brain_cache.savings_usd(None, "claude-sonnet-4-5") == 0.0


def test_the_tokens_of_the_cache_are_read_from_the_usage():
    from ops_dashboard import brain_cache

    assert brain_cache.cache_tokens(
        {"cache_read_input_tokens": 5000, "cache_creation_input_tokens": 300}) == (5000, 300)
    assert brain_cache.cache_tokens({}) == (0, 0)
    assert brain_cache.cache_tokens(None) == (0, 0)
    assert brain_cache.cache_tokens({"cache_read_input_tokens": "x"}) == (0, 0)


def test_the_usage_of_a_call_is_written_with_what_the_cache_did(env):
    db, _ = env
    from ops_dashboard import brain_cache

    brain_cache.record_usage("anthropic", "claude-sonnet-4-5", {
        "input_tokens": 100, "output_tokens": 20,
        "cache_read_input_tokens": 5000, "cache_creation_input_tokens": 300})
    summary = db.cache_summary(days=30)
    assert summary["total_requests"] == 1
    assert summary["cache_hits"] == 1
    assert summary["tokens_saved"] == 5000
    assert summary["tokens_written"] == 300


def test_a_call_without_a_cache_is_written_all_the_same(env):
    db, _ = env
    from ops_dashboard import brain_cache

    brain_cache.record_usage("anthropic", "claude-sonnet-4-5",
                             {"input_tokens": 100, "output_tokens": 20})
    summary = db.cache_summary(days=30)
    assert summary["total_requests"] == 1
    assert summary["cache_hits"] == 0
    assert summary["tokens_saved"] == 0


# ── the rollup ──────────────────────────────────────────────────────────────

def test_a_brain_that_has_not_called_a_provider_answers_with_zeros(env):
    _, an = env
    stats = an.cache_stats(days=30)
    assert stats["days"] == 30
    assert stats["total_requests"] == 0
    assert stats["cache_hits"] == 0
    assert stats["hit_rate_pct"] == 0.0
    assert stats["tokens_saved"] == 0
    assert stats["est_savings_usd"] == 0.0
    assert stats["by_model"] == []


def test_the_rollup_says_how_often_the_cache_hit(env):
    db, an = env
    db.log_usage(provider="anthropic", model="claude-sonnet-4-5",
                 prompt_tokens=100, completion_tokens=20,
                 cache_read_tokens=5000, cache_write_tokens=300)
    db.log_usage(provider="anthropic", model="claude-sonnet-4-5",
                 prompt_tokens=100, completion_tokens=20,
                 cache_read_tokens=2000)
    db.log_usage(provider="anthropic", model="claude-sonnet-4-5",
                 prompt_tokens=100, completion_tokens=20)

    stats = an.cache_stats(days=30)
    assert stats["total_requests"] == 3
    assert stats["cache_hits"] == 2
    assert stats["hit_rate_pct"] == 66.7
    assert stats["tokens_saved"] == 7000
    # 7000 tokens of a Sonnet at 3 dollars a million.
    assert stats["est_savings_usd"] == 0.02


def test_the_rollup_says_what_each_model_did(env):
    db, an = env
    db.log_usage(provider="anthropic", model="claude-sonnet-4-5",
                 prompt_tokens=10, completion_tokens=5, cache_read_tokens=1000)
    db.log_usage(provider="anthropic", model="claude-haiku-4-5",
                 prompt_tokens=10, completion_tokens=5, cache_read_tokens=2000)

    stats = an.cache_stats(days=30)
    by_model = {row["model"]: row for row in stats["by_model"]}
    assert set(by_model) == {"claude-sonnet-4-5", "claude-haiku-4-5"}
    assert by_model["claude-sonnet-4-5"]["requests"] == 1
    assert by_model["claude-sonnet-4-5"]["cache_hits"] == 1
    assert by_model["claude-sonnet-4-5"]["tokens_saved"] == 1000
    assert by_model["claude-haiku-4-5"]["tokens_saved"] == 2000
    # Every row says the same four things.
    for row in stats["by_model"]:
        assert set(row) == {"model", "requests", "cache_hits", "tokens_saved"}


def test_the_window_of_the_rollup_is_the_window_asked_for(env):
    db, an = env
    db.log_usage(provider="anthropic", model="claude-sonnet-4-5",
                 prompt_tokens=10, completion_tokens=5, cache_read_tokens=1000)
    assert an.cache_stats(days=1)["total_requests"] == 1
    assert an.cache_stats(days=30)["days"] == 30


def test_the_window_is_never_a_number_of_days_that_does_not_make_sense(env):
    _, an = env
    assert an.cache_stats(days=0)["days"] == 1
    assert an.cache_stats(days=-5)["days"] == 1
    assert an.cache_stats(days=100000)["days"] == 365
    assert an.cache_stats(days="nonsense")["days"] == 30


def test_a_database_that_cannot_be_read_does_not_break_the_rollup(env, monkeypatch):
    _, an = env
    from ops_dashboard import db as db_module

    def _boom(*_a, **_kw):
        raise RuntimeError("the database is not there")

    monkeypatch.setattr(db_module, "cache_summary", _boom)
    stats = an.cache_stats(days=30)
    assert stats["total_requests"] == 0
    assert stats["hit_rate_pct"] == 0.0
    assert stats["by_model"] == []


# ── the server of the tests ────────────────────────────────────────────────

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """The real handler on a real port, with a throwaway database."""
    data_dir = tmp_path_factory.mktemp("brain-cache-stats")
    db_path = data_dir / "cache-stats.db"

    patch = pytest.MonkeyPatch()
    patch.setenv("CONDUCTLOOP_DB_PATH", str(db_path))
    patch.setenv("OPS_DATA_DIR", str(data_dir))
    patch.setenv("OPS_SECRETS_DIR", str(data_dir / "secrets"))
    patch.setenv("OPS_DISABLE_KEYCHAIN", "1")

    from ops_dashboard import db

    patch.setattr(db, "DB_PATH", db_path)
    db.init_db()
    try:
        from ops_dashboard.server import DashboardHandler

        class _Quiet(DashboardHandler):
            def log_message(self, *_a):
                pass

        port = _free_port()
        httpd = ThreadingHTTPServer(("127.0.0.1", port), _Quiet)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{port}"
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=5)
    finally:
        patch.undo()


def _get(base: str, path: str) -> tuple[int, dict]:
    """(status, the JSON of the answer)."""
    request = urllib.request.Request(base + path)
    request.add_header("Accept-Language", "en")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


# ── the API ─────────────────────────────────────────────────────────────────

def test_the_api_answers_with_the_numbers_of_the_cache(server):
    from ops_dashboard import db

    db.log_usage(provider="anthropic", model="claude-sonnet-4-5",
                 prompt_tokens=100, completion_tokens=20, cache_read_tokens=5000)
    status, body = _get(server, "/api/brain/cache-stats")
    assert status == 200
    assert set(body) >= {"days", "total_requests", "cache_hits", "hit_rate_pct",
                         "tokens_saved", "est_savings_usd", "by_model"}
    assert body["days"] == 30
    assert body["total_requests"] >= 1
    assert body["cache_hits"] >= 1
    assert body["tokens_saved"] >= 5000
    assert body["est_savings_usd"] >= 0.01
    assert isinstance(body["by_model"], list)


def test_the_window_of_the_api_is_the_one_asked_for(server):
    status, body = _get(server, "/api/brain/cache-stats?days=7")
    assert status == 200
    assert body["days"] == 7


def test_a_window_of_one_day_is_a_window(server):
    status, body = _get(server, "/api/brain/cache-stats?days=1")
    assert status == 200
    assert body["days"] == 1


def test_a_window_of_a_year_is_a_window(server):
    status, body = _get(server, "/api/brain/cache-stats?days=365")
    assert status == 200
    assert body["days"] == 365


def test_a_window_that_is_not_a_number_is_a_400(server):
    status, body = _get(server, "/api/brain/cache-stats?days=abc")
    assert status == 400
    assert body["ok"] is False
    assert body["error"]


def test_a_window_that_is_not_a_number_of_days_is_a_400(server):
    for days in ("0", "-1", "-30"):
        status, body = _get(server, "/api/brain/cache-stats?days=" + days)
        assert status == 400, days
        assert body["ok"] is False
        assert body["error"]


def test_an_empty_window_is_the_default_one(server):
    status, body = _get(server, "/api/brain/cache-stats?days=")
    assert status == 200
    assert body["days"] == 30


def test_the_api_never_answers_with_a_500(server):
    """Every window a person (or a crawler) may ask for is an answer."""
    for days in ("abc", "0", "-1", "1.5", "1e3", "9999999999999999999999",
                 " ", "%20", "null", "None", "days", "1;drop", "%2B5", "0x10"):
        status, body = _get(server, "/api/brain/cache-stats?days=" + days)
        assert status != 500, days
        assert status in (200, 400), (days, status, body)
        if status == 400:
            assert body["ok"] is False and body["error"]


def test_the_api_answers_with_zeros_when_the_database_cannot_be_read(server, monkeypatch):
    """A database that cannot be read is not a broken page: the card says
    that there is nothing to tell."""
    from ops_dashboard import db as db_module

    def _boom(*_a, **_kw):
        raise RuntimeError("the database is not there")

    monkeypatch.setattr(db_module, "cache_summary", _boom)
    try:
        status, body = _get(server, "/api/brain/cache-stats")
    finally:
        monkeypatch.undo()
    assert status != 500
    assert status == 200
    assert body["total_requests"] == 0
    assert body["hit_rate_pct"] == 0.0
    assert body["tokens_saved"] == 0
    assert body["est_savings_usd"] == 0.0


def test_the_api_never_answers_with_a_500_when_something_unexpected_happens(server, monkeypatch):
    """A failure nobody expected is a 503, never a 500."""
    from ops_dashboard import brain_analytics

    def _boom(*_a, **_kw):
        raise RuntimeError("something nobody expected")

    monkeypatch.setattr(brain_analytics, "cache_stats", _boom)
    try:
        status, body = _get(server, "/api/brain/cache-stats")
    finally:
        monkeypatch.undo()
    assert status != 500
    assert status == 503
    assert body["ok"] is False


def test_the_stylesheet_of_the_page_is_served(server):
    request = urllib.request.Request(server + "/brain.css")
    with urllib.request.urlopen(request, timeout=10) as response:
        assert response.status == 200
        assert response.headers.get_content_type() == "text/css"
        assert b"cache-strip" in response.read()


# ── the page ────────────────────────────────────────────────────────────────

class _Scan(HTMLParser):
    """What the policy of a page would have to allow or forbid."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.inline_scripts = 0
        self.style_blocks = 0
        self.handlers: list[str] = []
        self.style_attrs = 0

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "script" and "src" not in a:
            if a.get("type", "").lower() not in ("application/json", "application/ld+json", "importmap"):
                self.inline_scripts += 1
        if tag == "style":
            self.style_blocks += 1
        for name in a:
            if re.match(r"^on[a-z]+$", name):
                self.handlers.append(name)
            if name == "style":
                self.style_attrs += 1

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)


def _scan(html: str) -> _Scan:
    scan = _Scan()
    scan.feed(html)
    return scan


def test_the_page_of_the_brain_has_no_inline_code():
    """The policy of the page is strict: no inline script, no inline style,
    no handler. The styles of the page are a file of their own."""
    scan = _scan(HTML)
    assert scan.inline_scripts == 0
    assert scan.style_blocks == 0
    assert scan.handlers == []
    assert scan.style_attrs == 0


def test_the_script_of_the_page_has_no_inline_code():
    """What the script builds may not carry an inline handler or an inline
    style either: the browser refuses to run them under a strict policy."""
    code = re.sub(r"^[ \t]*//.*$", "", SCRIPT, flags=re.M)
    assert not re.search(r"\son[a-z]{3,}\s*=\s*[\"']", code, re.IGNORECASE)
    assert not re.search(r"setAttribute\(\s*[\"']on[a-z]+[\"']", code, re.IGNORECASE)
    assert not re.search(r"\sstyle\s*=\s*[\"']", code, re.IGNORECASE)


def test_the_page_carries_the_card_of_the_cache():
    assert 'id="cache-tiles"' in HTML
    assert 'data-i18n="brain.cache_title"' in HTML
    assert 'href="/brain.css"' in HTML
    assert (WEB / "brain.css").is_file()


def test_the_script_of_the_page_asks_for_the_numbers_of_the_cache():
    assert "/api/brain/cache-stats" in SCRIPT
    assert "brain.cache_hit_rate" in SCRIPT
    assert "brain.cache_tokens_saved" in SCRIPT
    assert "brain.cache_savings" in SCRIPT


def test_the_stylesheet_of_the_page_has_the_classes_the_card_uses():
    for class_name in (".cache-strip", ".cache-note", ".tile", ".link"):
        assert class_name in STYLE, class_name


def test_the_words_of_the_card_are_in_the_two_languages():
    def slots(text: str) -> set[str]:
        return set(re.findall(r"\{(\w+)\}", text))

    for key in CACHE_WORDS:
        assert key in EN, f"there is no {key} in English"
        assert key in ES, f"there is no {key} in Spanish"
        assert EN[key].strip(), f"{key} is empty in English"
        assert ES[key].strip(), f"{key} is empty in Spanish"
        assert slots(EN[key]) == slots(ES[key]), (
            f"{key} fills different placeholders in the two languages")


def test_the_two_languages_say_the_same_thing():
    """Every word of the page of the brain exists in the two languages."""
    en = set(json.loads((I18N / "brain.en.json").read_text(encoding="utf-8"))["brain"])
    es = set(json.loads((I18N / "brain.es.json").read_text(encoding="utf-8"))["brain"])
    assert en == es

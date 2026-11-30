"""The setup wizard (/wizard): three steps, sixty seconds, no jargon.

This is what somebody who has just installed the app meets first: it asks for
a key and nothing else, offers the free AI that runs on this Mac and the
sample data, points at the notes, and ends in the chat with three buttons to
start with.

These checks keep it that way: a strict page (nothing inline, nothing
remote), no HTML sinks, the key only in a password field and only in the one
POST that stores it, no endpoint, model or budget ever asked of the person,
the words in both languages, and the whole thing wired to the server.
"""
from __future__ import annotations

import json
import re
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "ops_dashboard" / "web"
HTML = (WEB / "wizard.html").read_text(encoding="utf-8")
JS = (WEB / "wizard.js").read_text(encoding="utf-8")
CODE = re.sub(r"^\s*//.*$", "", JS, flags=re.M)   # the header comment names the sinks
SINKS = re.compile(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|"
                   r"setTimeout\(\s*['\"]|setAttribute\(\s*['\"]on")


def _words(locale: str) -> dict[str, str]:
    return json.loads((WEB / "i18n" / f"wizard.{locale}.json").read_text(encoding="utf-8"))["wizard"]


# ── the page ──────────────────────────────────────────────────────────────────


def test_the_wizard_page_has_no_inline_code_and_loads_only_local_files():
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", HTML)     # only external scripts
    assert not re.search(r"<style", HTML, re.I)                    # the styles are a file
    assert not re.search(r"\son[a-z]+\s*=", HTML, re.I)            # no inline handlers
    assert not re.search(r"\sstyle\s*=", HTML, re.I)               # CSP style-src 'self'
    assert not re.search(r"(?:src|href)=[\"']https?:", HTML)       # nothing remote
    assert '<script src="/wizard.js" defer></script>' in HTML
    assert '<script src="/i18n.js" data-i18n-pages="wizard" defer></script>' in HTML
    assert "<form" not in HTML          # the strict policy has form-action 'none'


def test_the_wizard_js_has_no_html_sinks_and_nothing_remote():
    assert not SINKS.search(CODE)
    assert not re.search(r"https?://", CODE)


def test_the_wizard_only_calls_the_endpoints_it_needs():
    allowed = ("/api/onboarding/", "/api/library", "/api/credentials", "/chat")
    for path in re.findall(r"['\"](/(?:api|chat)[a-z0-9_/.\-]*)", CODE):
        assert any(path.startswith(a) for a in allowed), path


def test_there_are_three_steps_and_the_last_one_opens_the_chat():
    for n in (1, 2, 3):
        assert f'id="step-{n}"' in HTML
    assert re.findall(r'data-step="(\d)"', HTML) == ["1", "2", "3"]
    assert "showStep(3)" in JS
    assert "window.location.replace('/chat?agent=brain&starter=1')" in JS


# ── the key ───────────────────────────────────────────────────────────────────


def test_the_key_field_is_a_password_field_that_is_not_remembered():
    field = re.search(r'<input id="api-key"[^>]*>', HTML).group(0)
    assert 'type="password"' in field and 'autocomplete="off"' in field and "value=" not in field


def test_the_key_is_never_logged_stored_or_put_in_a_url():
    for forbidden in ("console.", "localStorage", "sessionStorage", "document.cookie =", "history.",
                      "location.search", "location.hash", "window.name"):
        assert forbidden not in CODE, forbidden
    # the field is emptied right after the request is built, and the only use
    # of its value is the body of the POST
    assert "field.value = ''" in CODE
    assert "{ provider: provider, api_key: value }" in CODE


# ── no jargon ─────────────────────────────────────────────────────────────────


def test_the_wizard_asks_for_nothing_technical():
    """No endpoint, no model, no budget in euros: the app fills those in."""
    assert not re.search(r'id="[^"]*(?:url|model|endpoint|budget)[^"]*"', HTML, re.I)
    assert not re.search(r"base_url|api_key:\s*value.*model", CODE)
    forbidden = ("endpoint", "base url", "base_url", "model", "modelo", "token", "budget",
                 "presupuesto", "euro", "€")
    for locale in ("en", "es"):
        for key, text in _words(locale).items():
            low = text.lower()
            for word in forbidden:
                assert word not in low, f"{locale}.{key}: {word}"


def test_the_three_ways_of_step_one_are_offered():
    assert 'id="opt-key"' in HTML and 'id="opt-ollama"' in HTML and 'id="opt-demo"' in HTML
    # a) the key: the person picks the company and pastes the key
    assert '<option value="anthropic"' in HTML
    assert '<option value="openai"' in HTML
    assert '<option value="minimax"' in HTML
    # b) the free AI of this Mac: found and chosen by the app
    assert "'/api/onboarding/ollama'" in CODE
    assert "$('connect-ollama').disabled = !r.data.running;" in CODE
    assert "provider: 'ollama'" in CODE
    # c) the sample data: no key, no folder
    assert "'/api/onboarding/demo'" in CODE
    assert "lang: chosenLocale()" in CODE


def test_the_notes_are_offered_and_can_be_skipped():
    assert "'/api/onboarding/vaults'" in CODE
    assert 'id="notes-folder"' in HTML and 'id="skip-notes"' in HTML
    assert "'/api/library'" in CODE


# ── the words ─────────────────────────────────────────────────────────────────


def test_the_two_languages_offer_the_same_words():
    en, es = _words("en"), _words("es")
    assert set(en) == set(es), set(en) ^ set(es)
    assert len(en) > 50


def test_every_word_the_wizard_uses_is_in_the_dictionary():
    used = set(re.findall(r'data-i18n(?:-ph)?="wizard\.([a-z_0-9]+)"', HTML))
    used |= set(re.findall(r"t\('wizard\.([a-z_0-9]+)'\)", JS))
    assert used, "the wizard asks for no word at all?"
    for locale in ("en", "es"):
        missing = used - set(_words(locale))
        assert not missing, f"{locale}: {sorted(missing)}"


def test_the_english_fallback_in_the_page_matches_the_english_dictionary():
    """The page paints in English before the dictionary arrives."""
    en = _words("en")
    for m in re.finditer(r'data-i18n="wizard\.([a-z_0-9]+)"[^>]*>([^<]*)<', HTML):
        key, text = m.group(1), m.group(2).strip()
        assert key in en, key
        assert text == en[key], (key, text, en[key])
    ph = re.search(r'id="notes-folder"[^>]*placeholder="([^"]*)"', HTML)
    assert ph and ph.group(1) == en["notes_ph"]


# ── the way in and out ───────────────────────────────────────────────────────


def test_the_wizard_opens_itself_on_the_first_launch():
    first = (WEB / "first-run.js").read_text(encoding="utf-8")
    assert "window.location.replace('/wizard')" in first
    assert "s.fresh === true" in first


def test_the_wizard_can_be_opened_again_from_the_settings():
    setup = (WEB / "setup.html").read_text(encoding="utf-8")
    assert 'href="/wizard"' in setup
    for locale, word in (("en", "Setup assistant"), ("es", "Asistente de configuración")):
        words = json.loads((WEB / "i18n" / f"setup.{locale}.json").read_text(encoding="utf-8"))["setup"]
        assert words["wizard"] == word
        assert words["wizard_note"]


def test_the_chat_the_wizard_leads_to_offers_the_three_buttons():
    en = json.loads((WEB / "i18n" / "chat.en.json").read_text(encoding="utf-8"))["chat"]
    es = json.loads((WEB / "i18n" / "chat.es.json").read_text(encoding="utf-8"))["chat"]
    assert es["starter_1"] == "Resume mis notas"
    assert es["starter_2"] == "Organiza mi semana"
    assert es["starter_3"] == "Qué puedo hacer contigo"
    assert en["starter_1"] and en["starter_2"] and en["starter_3"]
    chat = (WEB / "chat.js").read_text(encoding="utf-8")
    assert "starter: ['chat.starter_1', 'chat.starter_2', 'chat.starter_3']" in chat
    assert "state.starter = params.get('starter') === '1';" in chat
    assert "suggestions('starter')" in chat


# ── the server ────────────────────────────────────────────────────────────────


def test_connecting_fills_the_endpoint_and_the_model_itself(monkeypatch):
    """The person gives a provider and a key; the app gives the rest."""
    from ops_dashboard import brain, credentials, onboarding

    saved: dict = {}
    monkeypatch.setattr(credentials, "set_secret",
                        lambda name, value: saved.update(secret=name, key=value))
    monkeypatch.setattr(brain, "set_provider_key",
                        lambda provider, **kw: saved.update(provider=provider, **kw))

    result = onboarding.connect_provider("openai", "sk-test")

    # the key goes to the keychain (or the encrypted file), never to the config
    assert saved["secret"] == "byok.openai.default"
    assert saved["key"] == "sk-test"
    assert "api_key" not in saved
    # the endpoint and the model are the ones this app recommends
    assert saved["provider"] == "openai"
    assert saved["base_url"] == brain.RECOMMENDED_BASE_URLS["openai"]
    assert saved["model"] == brain.DEFAULT_MODELS["openai"]
    assert saved["make_default"] is True
    assert result["provider"] == "openai"
    assert result["model"] == brain.DEFAULT_MODELS["openai"]


def test_every_provider_the_wizard_offers_has_an_endpoint_and_a_model():
    from ops_dashboard import brain, onboarding

    for name in onboarding.WIZARD_PROVIDERS:
        assert brain.RECOMMENDED_BASE_URLS.get(name), name
        assert brain.DEFAULT_MODELS.get(name), name
    choices = onboarding.provider_choices()
    assert [c["provider"] for c in choices] == list(onboarding.WIZARD_PROVIDERS)
    for c in choices:
        assert c["base_url"] and c["model"]


def test_an_unknown_provider_or_a_missing_key_is_refused(monkeypatch):
    from ops_dashboard import brain, credentials, onboarding

    monkeypatch.setattr(credentials, "set_secret", lambda name, value: {})
    monkeypatch.setattr(brain, "set_provider_key", lambda provider, **kw: {})
    with pytest.raises(ValueError):
        onboarding.connect_provider("not-a-provider", "sk-test")
    with pytest.raises(ValueError):
        onboarding.connect_provider("openai", "   ")
    # the free AI of this Mac: only when it is actually running
    monkeypatch.setattr(onboarding, "ollama_state",
                        lambda: {"running": False, "models": [], "model": "", "base_url": ""})
    with pytest.raises(ValueError):
        onboarding.connect_provider("ollama")


@pytest.fixture()
def server(tmp_path, monkeypatch):
    dbp = tmp_path / "s.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    from ops_dashboard import db
    monkeypatch.setattr(db, "DB_PATH", dbp)
    db.init_db()
    from ops_dashboard.server import DashboardHandler

    class Quiet(DashboardHandler):
        def log_message(self, *a):
            pass
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    srv = ThreadingHTTPServer(("127.0.0.1", port), Quiet)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    srv.shutdown()


def _get(url, headers=None):
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=10) as r:
        return r.status, r.headers, r.read()


def _post(url, body):
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def test_the_wizard_and_its_files_are_served_with_a_strict_csp(server):
    st, h, body = _get(server + "/wizard")
    assert st == 200 and h["Content-Type"].startswith("text/html")
    csp = h["Content-Security-Policy"]
    for d in ("default-src 'self'", "script-src 'self'", "style-src 'self'", "object-src 'none'",
              "frame-ancestors 'none'"):
        assert d in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert b'id="step-1"' in body
    st, h, _ = _get(server + "/wizard.css")
    assert st == 200 and h["Content-Type"].startswith("text/css")
    st, h, body = _get(server + "/wizard.js")
    assert st == 200 and h["Content-Type"].startswith(("application/javascript",
                                                       "text/javascript")) and body
    st, h, body = _get(server + "/api/i18n/wizard.en.json")
    assert st == 200 and body


def test_the_server_tells_the_wizard_what_it_can_offer(server):
    st, _h, body = _get(server + "/api/onboarding/providers")
    assert st == 200
    providers = json.loads(body)["providers"]
    assert [p["provider"] for p in providers] == ["anthropic", "openai", "minimax"]
    for p in providers:
        assert p["base_url"] and p["model"]

    st, _h, body = _get(server + "/api/onboarding/ollama")
    assert st == 200
    assert isinstance(json.loads(body)["running"], bool)

    st, _h, body = _get(server + "/api/onboarding/vaults")
    assert st == 200
    assert isinstance(json.loads(body)["vaults"], list)


def test_connecting_with_something_wrong_is_refused(server):
    st, body = _post(server + "/api/onboarding/connect", {"provider": "not-a-provider",
                                                          "api_key": "sk-test"})
    assert st == 400 and body["ok"] is False
    st, body = _post(server + "/api/onboarding/connect", {"provider": "openai"})
    assert st == 400 and body["ok"] is False

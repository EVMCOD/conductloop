"""The first run of a new install says true things, in the person's language.

A walk through a clean install (no key, no notes) found four things a new
user reads in their first minute that were not true or not in their language:

* the chat answered in English whatever the browser asked for: the server set
  the language of the request on the GETs only, and a chat turn is a POST; the
  threads that write an answer did not carry it either;
* the setup bar said "50 %" before the person had done anything, because it
  counted the checks of the machine itself (the database, the secret store,
  the logs), which pass on their own;
* the last step of the setup said "your key stays too" to somebody who chose
  the sample notes and gave no key;
* the tab of the main page was called "ops-dashboard", the internal name.

    pytest tests/test_first_run_tells_the_truth.py -v
"""
from __future__ import annotations

import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import brain, db, i18n, onboarding
from ops_dashboard.brain_local import MockProvider
from ops_dashboard.server import DashboardHandler

WEB = Path(__file__).resolve().parent.parent / "ops_dashboard" / "web"

SPANISH = "No hay ninguna clave de IA configurada"
ENGLISH = "No AI key is set up"
_KEYS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "MINIMAX_API_KEY", "OPENROUTER_API_KEY",
         "GEMINI_API_KEY", "GROQ_API_KEY", "DEEPSEEK_API_KEY", "XAI_API_KEY")


@pytest.fixture()
def server_url(tmp_path, monkeypatch):
    """A clean install: its own database, no config (so no language chosen
    yet) and no key, so the answers come from the provider that needs none."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "ops.db")
    monkeypatch.setenv("OPS_CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")
    for name in _KEYS:
        monkeypatch.delenv(name, raising=False)
    db.init_db()

    class _Quiet(DashboardHandler):
        def log_message(self, *_a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()


def _chat(url: str, language: str) -> str:
    """Send one chat turn and return the text of the answer."""
    body = json.dumps({"agent": "brain", "message": "Resume mis notas"}).encode()
    req = urllib.request.Request(url + "/api/chat/send", data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept-Language", language)
    req.add_header("Origin", url)
    text = []
    with urllib.request.urlopen(req, timeout=30) as resp:
        for raw in resp.read().decode("utf-8").splitlines():
            if not raw.startswith("data: "):
                continue
            event = json.loads(raw[len("data: "):])
            if event.get("type") == "delta":
                text.append(event.get("content") or "")
    return "".join(text)


# ── the language of the answer ────────────────────────────────────────────────


def test_a_chat_turn_answers_in_the_language_the_browser_asked_for(server_url):
    spanish = _chat(server_url, "es-ES,es;q=0.9")
    assert SPANISH in spanish, spanish[:160]
    english = _chat(server_url, "en-US,en;q=0.9")
    assert ENGLISH in english, english[:160]


def test_a_request_without_a_language_gets_the_default(server_url):
    """A request that asks for nothing does not inherit the language of the
    request before it (the threads of the server are reused)."""
    _chat(server_url, "es-ES,es;q=0.9")
    assert ENGLISH in _chat(server_url, "")


def test_the_thread_that_writes_the_answer_keeps_the_language():
    """ask_with_deadline runs the provider in a worker thread: the worker sees
    what the request set, the language above all."""
    i18n.set_request_language("es-ES,es;q=0.9")
    try:
        answer = brain.ask_with_deadline(MockProvider(), "", [{"role": "user", "content": "hola"}])
    finally:
        i18n.set_request_language(None)
    assert answer.startswith(SPANISH), answer[:120]


# ── the setup bar ─────────────────────────────────────────────────────────────


def _checks(person_ok: bool, machine_ok: bool):
    """The checks of a setup: the person's steps and the machine's own."""
    def check(ok: bool):
        return lambda: (ok, "ok" if ok else "missing")
    return [
        (cid, cid, check(person_ok if cid in onboarding.PERSON_STEPS else machine_ok))
        for cid in ("vault", "database", "provider", "secrets", "logging", "documents")
    ]


def test_a_fresh_install_starts_at_zero(monkeypatch):
    monkeypatch.setattr(onboarding, "_CHECKS", _checks(person_ok=False, machine_ok=True))
    progress = onboarding.progress()
    assert progress["percent"] == 0
    assert {m["id"] for m in progress["missing"]} == set(onboarding.PERSON_STEPS)


def test_the_bar_is_full_only_when_everything_is_ready(monkeypatch):
    monkeypatch.setattr(onboarding, "_CHECKS", _checks(person_ok=True, machine_ok=True))
    assert onboarding.progress()["percent"] == 100
    # The person did everything, but the machine has a problem: the bar does
    # not say "done", and the problem is listed.
    monkeypatch.setattr(onboarding, "_CHECKS", _checks(person_ok=True, machine_ok=False))
    progress = onboarding.progress()
    assert progress["percent"] == 99
    assert not progress["ready"]
    assert {m["id"] for m in progress["missing"]} == {"database", "secrets", "logging"}


# ── the words of the pages ────────────────────────────────────────────────────


def test_the_key_line_of_the_last_step_shows_only_with_a_key():
    html = (WEB / "wizard.html").read_text(encoding="utf-8")
    js = (WEB / "wizard.js").read_text(encoding="utf-8")
    assert 'id="step3-key" data-i18n="wizard.step3_2"' in html
    assert "keyLine.hidden = !state.aiDone;" in js


def test_the_main_page_is_called_by_the_product_name():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert "<title>ConductLoop</title>" in html
    assert "ops-dashboard" not in html.split("</title>")[0]

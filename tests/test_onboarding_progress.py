"""The progress of the onboarding: one bar, one number, one truth.

The bar of the wizard and the bar of the setup page read the same checks, so
they can never tell the person two different stories. The number is computed
by the server from the state of the install — a step that only looks done
would move the bar without the app being any more ready.

These checks also keep the first run in one place: the old welcome page was
retired on 2026-12-15 and /welcome is now the wizard.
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
WIZARD_HTML = (WEB / "wizard.html").read_text(encoding="utf-8")
WIZARD_JS = (WEB / "wizard.js").read_text(encoding="utf-8")
SETUP_JS = (WEB / "setup.js").read_text(encoding="utf-8")


def _words(locale: str) -> dict[str, str]:
    return json.loads((WEB / "i18n" / f"wizard.{locale}.json").read_text(encoding="utf-8"))["wizard"]


# ── the number ────────────────────────────────────────────────────────────────


def test_the_progress_counts_the_required_checks_only():
    """The optional ones are extras: counting them would let the bar say
    "100 %" while something important is still missing. The bar counts the
    steps the person takes; the checks of the machine never fill it."""
    from ops_dashboard import onboarding

    c = onboarding.checklist()
    assert "percent" in c
    assert 0 <= c["percent"] <= 100
    steps = [i for i in c["checks"] if i["id"] in onboarding.PERSON_STEPS]
    expected = round(sum(1 for i in steps if i["ok"]) * 100 / len(steps))
    assert c["percent"] == (99 if expected == 100 and not c["ready"] else expected)

    p = onboarding.progress()
    assert p["percent"] == c["percent"]
    assert p["ready"] is c["ready"]
    assert p["required"] == c["required"]
    # what is missing names the required checks that are not done, with the
    # reason (the person needs to know what to do, not only how much is left)
    missing_ids = {m["id"] for m in p["missing"]}
    failed_required = {i["id"] for i in c["checks"] if not i["optional"] and not i["ok"]}
    assert missing_ids == failed_required
    for m in p["missing"]:
        assert m["label"] and m["detail"]
    # the optional ones never enter the number
    optional_ids = {i["id"] for i in c["checks"] if i["optional"]}
    assert not (missing_ids & optional_ids)
    assert {m["id"] for m in p["optional_missing"]} <= optional_ids


def test_the_names_of_the_checks_are_in_the_language_of_the_person():
    """The bar says what is missing by name: a Spanish person must not read
    the English name of the check."""
    from ops_dashboard import i18n, onboarding

    def labels(locale: str) -> dict[str, str]:
        original = i18n.current_locale
        i18n.current_locale = lambda: locale      # type: ignore[assignment]
        try:
            return {c["id"]: c["label"] for c in onboarding.checklist()["checks"]}
        finally:
            i18n.current_locale = original        # type: ignore[assignment]

    en, es = labels("en"), labels("es")
    assert set(en) == set(es)
    for cid in en:
        assert en[cid] and es[cid]
        assert en[cid] != es[cid], cid
    assert es["provider"] == "Proveedor de IA (BYOK) configurado"
    assert en["provider"] == "AI provider (BYOK) configured"


def test_the_details_are_in_the_language_of_the_person_too():
    """The detail says what to do: "press Index now" is no use to somebody
    who reads Spanish."""
    from ops_dashboard import i18n, onboarding

    original = i18n.current_locale
    try:
        i18n.current_locale = lambda: "es"      # type: ignore[assignment]
        es_docs = onboarding._detail("documents", "missing")
        es_provider = onboarding._detail("provider", "missing")
        es_vault = onboarding._detail("vault", "missing", path="/tmp/vault")
        i18n.current_locale = lambda: "en"      # type: ignore[assignment]
        en_docs = onboarding._detail("documents", "missing")
        en_provider = onboarding._detail("provider", "missing")
    finally:
        i18n.current_locale = original           # type: ignore[assignment]

    assert "Indexar ahora" in es_docs and "Index now" in en_docs
    assert "asistente de configuración" in es_provider and "setup wizard" in en_provider
    # the path is still the path: it is not translated
    assert "/tmp/vault" in es_vault


def test_the_percentage_is_never_a_division_by_zero():
    """A list with no checks is 0 %, not a crash."""
    from ops_dashboard import onboarding

    assert onboarding._percent(0, 0) == 0
    assert onboarding._percent(3, 3) == 100
    assert onboarding._percent(1, 3) == 33
    assert onboarding._percent(2, 3) == 67


def test_the_bar_and_the_setup_page_read_the_same_number():
    """One source of truth: the server sends the percent, the pages show it."""
    assert "'/api/onboarding/progress'" in WIZARD_JS
    assert "fill.style.width = pct + '%'" in WIZARD_JS
    assert "var percent = Number(d.percent) || 0;" in SETUP_JS
    assert "bar.style.width = percent + '%'" in SETUP_JS
    # the bar never counts the steps of the page: a step that only looks done
    # would move it without the app being any more ready
    assert "required_passed" not in WIZARD_JS


def test_the_wizard_shows_the_percentage_and_what_is_missing():
    assert 'id="prog-fill"' in WIZARD_HTML
    assert 'id="prog-pct"' in WIZARD_HTML
    assert 'id="prog-missing"' in WIZARD_HTML
    assert 'id="prog-track"' in WIZARD_HTML
    # the bar is accessible: the number is also an aria value
    assert 'role="progressbar"' in WIZARD_HTML
    assert "aria-valuenow" in WIZARD_JS
    # what is missing is named, not only counted
    assert "t('wizard.prog_left'" in WIZARD_JS
    assert "t('wizard.prog_done')" in WIZARD_JS
    for locale in ("en", "es"):
        w = _words(locale)
        assert w["prog_left"] and w["prog_done"] and w["step3_left"]
        assert "{items}" in w["prog_left"] and "{n}" in w["prog_left"]


def test_the_wizard_refreshes_the_bar_when_something_changes():
    """The bar is live: it moves when a key is connected, when the notes are
    read, and while the index runs in the background."""
    assert "loadProgress()" in WIZARD_JS
    assert "function loadProgress()" in WIZARD_JS
    assert "function pollProgress()" in WIZARD_JS
    assert "pollProgress();" in WIZARD_JS
    # the bar is asked before anything is done: the person sees what is left
    # before they start
    assert "loadProgress();" in WIZARD_JS


def test_the_wizard_marks_the_steps_that_are_really_done():
    """A step is done when the app says so, not when the person has walked
    over it."""
    assert "function stepDone" in WIZARD_JS
    assert "state.aiDone = ids.indexOf('provider') < 0;" in WIZARD_JS
    assert "state.notesDone = ids.indexOf('documents') < 0 && ids.indexOf('vault') < 0;" in WIZARD_JS


def test_the_wizard_can_set_the_folder_of_the_notes_of_the_app():
    """The folder for the notes of ConductLoop itself is part of the setup:
    without it the bar could never reach 100 %."""
    assert 'id="write-folder"' in WIZARD_HTML
    assert 'id="create-folder"' in WIZARD_HTML
    assert "body.write_vault = write;" in WIZARD_JS
    assert "body.create_write_vault" in WIZARD_JS
    for locale in ("en", "es"):
        w = _words(locale)
        assert w["write_label"] and w["write_ph"] and w["create_label"]


def test_the_native_folder_picker_is_still_there():
    """The picker of the desktop app came with the old welcome page: the
    wizard keeps it."""
    assert "addFolderPickers" in WIZARD_JS
    assert "'pick_folder'" in WIZARD_JS
    assert "'notes-folder', 'write-folder'" in WIZARD_JS
    assert ".picker" in (WEB / "wizard.css").read_text(encoding="utf-8")


# ── the first run, in one place ───────────────────────────────────────────────


def test_there_is_one_onboarding_page():
    """The welcome page was retired: its file is gone and its address is a
    redirect to the wizard."""
    web = WEB
    assert not (web / "welcome.html").exists()
    assert not (web / "welcome.js").exists()
    assert not (web / "welcome.css").exists()
    assert (web / "wizard.html").exists()
    # nothing serves the retired page any more
    for py in (web.parent).glob("*.py"):
        src = py.read_text(encoding="utf-8")
        assert "welcome.html" not in src, py.name


def test_the_dashboard_checks_for_a_first_run_and_sends_it_to_the_wizard():
    index = (WEB / "index.html").read_text(encoding="utf-8")
    assert '<script src="first-run.js" defer></script>' in index
    src = (WEB / "first-run.js").read_text(encoding="utf-8")
    # A fresh install lands on the three-step wizard, not on a page of its own.
    assert "window.location.replace('/wizard')" in src and "s.fresh === true" in src
    assert "'/index.html'" in src


def test_the_sample_data_is_only_offered_into_an_empty_workspace():
    """The server refuses to seed the sample when the workspace already holds
    real notes, and the sample is removed when the user indexes their own."""
    assert "'/api/onboarding/demo'" in WIZARD_JS
    assert "'/api/onboarding/demo/clear'" in WIZARD_JS
    assert "state.demo = true;" in WIZARD_JS


def test_the_dashboard_says_when_the_workspace_is_showing_sample_data():
    """Otherwise the sample notes look like the user's own."""
    index = (WEB / "index.html").read_text(encoding="utf-8")
    assert '<script src="demo-banner.js"></script>' in index
    js = (WEB / "demo-banner.js").read_text(encoding="utf-8")
    assert "/api/onboarding/demo/clear" in js
    assert "st.demo" in js


def test_the_sample_banner_only_talks_to_the_onboarding_endpoints():
    js = (WEB / "demo-banner.js").read_text(encoding="utf-8")
    for path in re.findall(r"['\"](/(?:api|welcome|wizard)[a-z0-9_/.\-]*)", js):
        # the only page it opens is the setup guide, and the only API it
        # calls is the one that takes the sample away
        assert path.startswith("/api/onboarding/") or path in ("/welcome", "/wizard"), path
    # "use my notes" opens the wizard, the guide the first run now uses
    assert "'/wizard'" in js


def test_the_banner_sends_the_user_to_the_brain_with_a_question():
    """The demo is about reading the notes, so it goes to the Brain — not to
    the team lead, who would split the question across the whole company."""
    js = (WEB / "demo-banner.js").read_text(encoding="utf-8")
    assert "/chat?agent=brain&q=" in js
    assert "builtin:ceo" not in js


def test_the_banner_speaks_the_language_the_person_chose():
    """The app speaks the language of the app — the one the person chose —
    not the language of the sample data or of the browser looking at it."""
    js = (WEB / "demo-banner.js").read_text(encoding="utf-8")
    assert "window._i18n.getLocale" in js
    assert "lang: chosenLocale()" in WIZARD_JS


# ── the server ────────────────────────────────────────────────────────────────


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


def _get(url):
    with urllib.request.urlopen(urllib.request.Request(url), timeout=10) as r:
        return r.status, r.read()


def test_the_server_sends_the_progress_of_the_onboarding(server):
    st, body = _get(server + "/api/onboarding/progress")
    assert st == 200
    d = json.loads(body)
    assert d["ok"] is True
    assert isinstance(d["percent"], int) and 0 <= d["percent"] <= 100
    assert isinstance(d["missing"], list)
    assert isinstance(d["optional_missing"], list)
    assert "ready" in d and "required" in d and "required_passed" in d


def test_the_setup_page_and_the_progress_api_say_the_same_thing(server):
    """The bar of /setup and the bar of the wizard read the same checks."""
    _st, body = _get(server + "/api/setup/checklist")
    checklist = json.loads(body)
    _st, body = _get(server + "/api/onboarding/progress")
    progress = json.loads(body)
    assert checklist["percent"] == progress["percent"]
    assert checklist["ready"] == progress["ready"]
    assert checklist["required"] == progress["required"]
    assert checklist["required_passed"] == progress["required_passed"]
    assert {m["id"] for m in progress["missing"]} == {
        i["id"] for i in checklist["checks"] if not i["optional"] and not i["ok"]}


def test_welcome_redirects_to_the_wizard(server):
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(urllib.request.Request(server + "/welcome"), timeout=10) as r:
            status, headers = r.status, r.headers
    except urllib.error.HTTPError as e:
        status, headers = e.code, e.headers
    assert status == 302
    assert headers.get("Location") == "/wizard"

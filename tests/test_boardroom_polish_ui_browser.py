"""The Boardroom speaks in words and picks its language in Settings.

The last two findings of the design critique of the Boardroom (2-jan):

* its tabs, buttons and labels started with emoji (📥 Inbox, 🌐 Portfolio,
  📊 Daily Recap, 👑 Holding CEO...), while the rest of the app uses line
  icons or nothing: the shared words of the Boardroom carry no emoji now;
* every Boardroom page mounted a language picker of its own ("EN"), floating
  in a corner: the language is chosen in Settings, like the rest of the app,
  and the Boardroom still follows it.

This test drives a real browser because the words arrive from the
dictionaries over the network and the picker was mounted by script. It only
talks to its own server on 127.0.0.1. Names are invented (Acme).
"""
from __future__ import annotations

import os
import re
import shutil
import socket
import threading

import pytest

REQUIRED = "1" in (os.environ.get("CONNECTORS_BROWSER_REQUIRED"), os.environ.get("LEARNING_BROWSER_REQUIRED"))
CHROME = (os.environ.get("CHROME_BIN") or shutil.which("google-chrome") or shutil.which("google-chrome-stable")
          or shutil.which("chromium") or shutil.which("chromium-browser")
          or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover - depends on the environment
    sync_playwright = None  # type: ignore[assignment]
if not REQUIRED:
    pytestmark = pytest.mark.skipif(sync_playwright is None or not os.path.exists(CHROME),
                                    reason="no Playwright/Chrome")

EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B50\u2795\u2728]")


@pytest.fixture
def board(tmp_path, monkeypatch):
    """A server with a Holding CEO, so its card is shown, and one business."""
    assert sync_playwright is not None and CHROME, "Playwright and Chrome are required"
    dbp = tmp_path / "p.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    from ops_dashboard import db
    monkeypatch.setattr(db, "DB_PATH", dbp)
    db.init_db()
    from ops_dashboard import boardroom
    from ops_dashboard import projects as projects_mod
    from ops_dashboard.projects import Project
    db.create_team("holding", "Holding")
    db.create_team("acme", "Acme Shop", type="mixed")
    monkeypatch.setattr(projects_mod, "PROJECTS", [Project(key="acme", name="Acme", aliases=[])])
    boardroom.create_ceo(name="Acme CEO", project_slug="acme", persona_summary="runs the shop")

    from ops_dashboard.server import DashboardHandler, _LocalHTTPServer

    class Quiet(DashboardHandler):
        def log_message(self, *a):
            pass

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    srv = _LocalHTTPServer(("127.0.0.1", port), Quiet)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.fixture
def browser(board):
    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path=CHROME)
        try:
            yield b
        finally:
            b.close()


def _open(browser, url, ready, locale="en-US"):
    page = browser.new_page(viewport={"width": 1280, "height": 900}, locale=locale)
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector(ready, timeout=20000)
    # The words of the dictionary replace the words written in the page.
    page.wait_for_function("() => window._i18n && window._i18n.getLocale && window._i18n.getLocale()",
                           timeout=20000)
    page.wait_for_timeout(300)
    return page


@pytest.mark.parametrize(("path", "ready"), [
    ("/boardroom", ".ceo"),
    ("/boardroom/portfolio", "#tbody tr td strong"),
])
def test_the_tabs_and_buttons_of_the_boardroom_carry_no_emoji(board, browser, path, ready):
    page = _open(browser, board + path, ready)

    words = page.locator(".nav a, .topbar .btn, .hceo-title").all_text_contents()

    assert words, "the page has tabs or buttons to read"
    assert not [w for w in words if EMOJI.search(w)]


@pytest.mark.parametrize(("path", "ready"), [
    ("/boardroom", ".ceo"),
    ("/boardroom/portfolio", "#tbody tr td strong"),
])
def test_a_boardroom_page_has_no_language_picker_of_its_own(board, browser, path, ready):
    page = _open(browser, board + path, ready)

    assert page.locator("select.locale-picker, #localePicker").count() == 0


def test_the_boardroom_still_speaks_the_language_of_the_app(board, browser):
    page = _open(browser, board + "/boardroom/portfolio", "#tbody tr td strong", locale="es-ES")

    heads = [h.strip().lower() for h in page.locator("thead th").all_inner_texts()]

    assert heads[0] == "negocio"


def test_the_language_is_chosen_in_settings(board, browser):
    page = browser.new_page(viewport={"width": 1280, "height": 900}, locale="en-US")
    page.goto(board + "/setup", wait_until="domcontentloaded")

    page.wait_for_selector("select.locale-picker", timeout=20000)

"""A narrow window shows the rail of the sidebar, even when it is pinned.

The sidebar is pinned by default and takes 212 px. On a 390 px screen (a
phone, a window dragged thin) that left the page 178 px: the Connectors page
and the dashboard were a column of a few words. Below 720 px the sidebar now
shows its rail of icons (52 px) whatever the choice of the person, the choice
is not rewritten, and the pinned sidebar comes back when the window is wide
again. Skipped without Playwright/Chrome unless CONNECTORS_BROWSER_REQUIRED=1
(the CI browser step).
"""
from __future__ import annotations

import os
import shutil
import threading

import pytest

REQUIRED = os.environ.get("CONNECTORS_BROWSER_REQUIRED") == "1"
CHROME = (os.environ.get("CHROME_BIN") or shutil.which("google-chrome") or shutil.which("google-chrome-stable")
          or shutil.which("chromium") or shutil.which("chromium-browser"))
try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None  # type: ignore[assignment]
if not REQUIRED:
    pytestmark = pytest.mark.skipif(sync_playwright is None or not CHROME, reason="no Playwright/Chrome")

# What the test reads of a page: the sidebar, its width, and the room left.
MEASURE = """() => {
  const bar = document.getElementById('activity-bar');
  const r = bar.getBoundingClientRect();
  return {pinned: bar.classList.contains('pinned'), bar: Math.round(r.width),
          room: Math.round(window.innerWidth - r.right),
          stored: localStorage.getItem('ops-bar-pinned')};
}"""


def _until_pinned(page, tries: int = 50) -> dict:
    """The sidebar once the media query has answered (the page's policy
    refuses a string of code, so the test asks instead of waiting on one)."""
    shown = page.evaluate(MEASURE)
    for _ in range(tries):
        if shown["pinned"]:
            break
        page.wait_for_timeout(100)
        shown = page.evaluate(MEASURE)
    return shown


@pytest.fixture
def site(tmp_path, monkeypatch):
    assert sync_playwright is not None and CHROME, "Playwright and Chrome are required"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(tmp_path / "nav.db"))
    from ops_dashboard import brain, db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "nav.db")
    db.init_db()
    monkeypatch.setattr(brain, "_load_config", lambda: {})
    # The dashboard sends a fresh install to the setup wizard. One indexed
    # document is enough to say "this is not a first run".
    with db.get_connection() as conn:
        conn.execute("INSERT INTO documents (source, path, title, content, indexed_at) VALUES (?,?,?,?,?)",
                     ("test", "/tmp/acme.md", "Acme", "Acme", 0))
    from ops_dashboard.server import DashboardHandler, _LocalHTTPServer

    class Q(DashboardHandler):
        def log_message(self, *_a):
            pass
    srv = _LocalHTTPServer(("127.0.0.1", 0), Q)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize("path", ["/connectors", "/"])
def test_a_narrow_window_shows_the_rail_and_keeps_the_choice(site, path):
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        try:
            page = browser.new_context(locale="en-US", viewport={"width": 390, "height": 800}).new_page()
            page.goto(site + path)
            page.wait_for_selector("#activity-bar .nav-section", state="attached", timeout=10000)
            narrow = page.evaluate(MEASURE)
            assert narrow["pinned"] is False, narrow
            assert narrow["bar"] <= 60, narrow
            assert narrow["room"] >= 330, narrow
            # The choice of the person is not rewritten by the width.
            assert narrow["stored"] != "0", narrow

            page.set_viewport_size({"width": 1280, "height": 800})
            wide = _until_pinned(page)
            assert wide["bar"] >= 200, wide
        finally:
            browser.close()


def test_the_button_does_what_it_shows_in_a_narrow_window(site):
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        try:
            page = browser.new_context(locale="en-US", viewport={"width": 390, "height": 800}).new_page()
            page.goto(site + "/connectors")
            page.wait_for_selector("#activity-bar .nav-section", state="attached", timeout=10000)
            page.click("#activity-bar-pin")
            shown = page.evaluate(MEASURE)
            assert shown["pinned"] is True and shown["stored"] == "1", shown
        finally:
            browser.close()

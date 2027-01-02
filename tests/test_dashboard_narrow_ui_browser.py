"""The dashboard keeps its page in a window up to 900 px wide.

Below 900 px the files column of the dashboard is hidden (display:none).
A grid places the next child in the free column, so the page itself fell
into the 0 px column of the files: in any window up to 900 px wide (half of
a laptop screen) the dashboard showed its sidebar and nothing else. Each
column now says where it goes. Skipped without Playwright/Chrome unless
CONNECTORS_BROWSER_REQUIRED=1 (the CI browser step).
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

# The page of the dashboard: where it starts and how wide it is.
MEASURE = """() => {
  const main = document.querySelector('.app > .main');
  const bar = document.getElementById('activity-bar');
  const r = main.getBoundingClientRect();
  return {left: Math.round(r.left), width: Math.round(r.width),
          bar: Math.round(bar.getBoundingClientRect().right), viewport: window.innerWidth};
}"""


@pytest.fixture
def site(tmp_path, monkeypatch):
    assert sync_playwright is not None and CHROME, "Playwright and Chrome are required"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(tmp_path / "dash.db"))
    from ops_dashboard import brain, db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "dash.db")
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


@pytest.mark.parametrize("width", [1280, 820, 600])
def test_the_page_of_the_dashboard_fills_what_the_sidebar_leaves(site, width):
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        try:
            page = browser.new_context(locale="en-US", viewport={"width": width, "height": 800}).new_page()
            page.goto(site + "/")
            page.wait_for_selector(".app > .main .main-header", state="attached", timeout=10000)
            shown = page.evaluate(MEASURE)
            # The page starts where the sidebar ends and takes the rest of
            # the window, less the files column when the window has room
            # for it (above 900 px).
            assert shown["left"] >= shown["bar"], shown
            assert shown["width"] >= 0.5 * (shown["viewport"] - shown["bar"]), shown
            if width <= 900:
                assert shown["left"] == shown["bar"], shown
                assert shown["width"] == shown["viewport"] - shown["bar"], shown
        finally:
            browser.close()

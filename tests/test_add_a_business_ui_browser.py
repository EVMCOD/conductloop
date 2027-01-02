"""From an empty portfolio to a business with a CEO, in the browser (first run, 24.3).

A new install opened the portfolio on "No projects discovered." and nothing
to press, and the "New CEO" form asked for a "project slug" in kebab-case.
Now the empty portfolio opens a small form (a name, and a site if there is
one), each business without a CEO links to the form with the business
already chosen, and the form takes the name of a business, new or not.

This test drives a real browser because all of it is drawn by the pages'
own scripts. It only talks to its own server on 127.0.0.1. Names are
invented (Acme, Northwind).
"""
from __future__ import annotations

import os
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


@pytest.fixture
def board(tmp_path, monkeypatch):
    """A clean install: no business, no CEO, an empty registry of its own."""
    assert sync_playwright is not None and CHROME, "Playwright and Chrome are required"
    dbp = tmp_path / "b.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    monkeypatch.setenv("OPS_PROJECTS_FILE", str(tmp_path / "projects.local.json"))
    monkeypatch.delenv("CONDUCTLOOP_DEMO", raising=False)
    from ops_dashboard import db
    from ops_dashboard import projects as projects_mod
    monkeypatch.setattr(db, "DB_PATH", dbp)
    monkeypatch.setattr(projects_mod, "PROJECTS", [])
    db.init_db()
    db.create_team("holding", "Holding")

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


def _page(browser, width=1280):
    # English words: the page follows the language of the browser.
    return browser.new_page(viewport={"width": width, "height": 900}, locale="en-US")


def _empty_portfolio(browser, board, width=1280):
    page = _page(browser, width)
    page.goto(board + "/boardroom/portfolio", wait_until="domcontentloaded")
    page.wait_for_selector("#tbody td.empty", timeout=20000)
    page.wait_for_selector("#add-form:not([hidden])", timeout=20000)
    return page


def _row_names(page):
    return [n.inner_text().strip() for n in page.query_selector_all("#tbody tr td strong")]


def test_the_empty_portfolio_says_what_to_do_and_opens_the_form(browser, board):
    page = _empty_portfolio(browser, board)
    assert "No business yet" in page.inner_text("#tbody td.empty")
    assert page.is_visible("#add-name") and page.is_visible("#add-site")
    assert not page.is_visible("#add-open")


def test_a_name_is_required(browser, board):
    page = _empty_portfolio(browser, board)
    page.click("#add-submit")
    assert "Type the name" in page.inner_text("#add-error")
    assert _row_names(page) == []


def test_a_business_is_added_and_given_a_ceo(browser, board):
    page = _empty_portfolio(browser, board)
    page.fill("#add-name", "Acme Store")
    page.fill("#add-site", "acme.test")
    page.click("#add-submit")
    page.wait_for_selector("#tbody tr td strong", timeout=20000)
    assert _row_names(page) == ["Acme Store"]
    assert page.inner_text("#tbody tr .key").strip() == "acme.test"
    assert page.inner_text("#kpi-total").strip() == "1"
    # The form closes; the button to add another one is back.
    assert page.is_visible("#add-open") and not page.is_visible("#add-form")

    # "Assign a CEO" opens the form with the business chosen.
    page.click("#tbody a.assign")
    page.wait_for_url("**/boardroom/create?project=acme-store", timeout=20000)
    page.wait_for_function("document.getElementById('slug').value === 'Acme Store'", timeout=20000)
    assert "slug" not in page.inner_text("#step1").lower()
    page.fill("#name", "Acme CEO")
    page.fill("#persona", "Runs the shop.")
    page.click("#next1")
    page.wait_for_selector("#step2", state="visible", timeout=20000)
    page.click("#next2")
    page.wait_for_selector("#step3", state="visible", timeout=20000)
    page.click("#create")
    page.wait_for_selector("#success", state="visible", timeout=20000)

    page.goto(board + "/boardroom/portfolio", wait_until="domcontentloaded")
    page.wait_for_selector("#tbody tr td strong", timeout=20000)
    assert _row_names(page) == ["Acme Store"]
    assert page.inner_text("#tbody tr td:last-child a").strip() == "Acme CEO"
    assert page.inner_text("#kpi-ceo").strip() == "1"


def test_a_ceo_made_for_a_new_name_brings_its_business(browser, board):
    page = _page(browser)
    page.goto(board + "/boardroom/create", wait_until="domcontentloaded")
    page.wait_for_selector("#slug", timeout=20000)
    page.fill("#name", "Northwind CEO")
    page.fill("#slug", "Northwind Books")
    page.fill("#persona", "Runs the bookshop.")
    page.click("#next1")
    page.wait_for_selector("#step2", state="visible", timeout=20000)
    page.click("#next2")
    page.wait_for_selector("#step3", state="visible", timeout=20000)
    page.click("#create")
    page.wait_for_selector("#success", state="visible", timeout=20000)

    page.goto(board + "/boardroom/portfolio", wait_until="domcontentloaded")
    page.wait_for_selector("#tbody tr td strong", timeout=20000)
    assert _row_names(page) == ["Northwind Books"]
    assert page.inner_text("#tbody tr .key").strip() == "northwind-books"
    assert page.inner_text("#tbody tr td:last-child a").strip() == "Northwind CEO"


def test_the_form_fits_a_narrow_window(browser, board):
    page = _empty_portfolio(browser, board, width=390)
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    box = page.query_selector("#add-submit").bounding_box()
    assert box and box["x"] + box["width"] <= 390

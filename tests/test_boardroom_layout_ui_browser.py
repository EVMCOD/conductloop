"""The Boardroom reads at a glance, wide and narrow (design critique, 2-jan).

The five findings the critique called "worth fixing":

* a narrow window lost the buttons of the Boardroom and the portfolio table
  ran off the side: the buttons wrap under the title and, below 700 px, each
  business is one block;
* fourteen equal cards sat in one narrow column: the cards are grouped by
  state (needs you, working, waiting for work) in a grid, and the dormant
  ones are folded away;
* the state was told twice, with emoji: it is one coloured dot and one word;
* the accent sat on numbers nobody can press: the numbers are in ink, the
  one action of a row ("Plan the work") carries the accent, and the third
  counter is the businesses behind on a goal instead of the audit log;
* two businesses with close names could not be told apart: the line under
  the name is the site of the business when it has one.

This test drives a real browser because all of it is drawn by the page's own
script and styles. It only talks to its own server on 127.0.0.1. Names are
invented (Acme, Northwind).
"""
from __future__ import annotations

import os
import shutil
import socket
import threading
import time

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

DAY = 86400
FAILED = (
    "(configured provider minimax raised APIStatusError: Error code: 402 - "
    "{'type': 'error', 'error': {'type': 'insufficient_balance_erro; falling back)"
)


@pytest.fixture
def board(tmp_path, monkeypatch):
    """A server with a CEO whose provider failed, one at work, one asleep for
    ten days and one that never did anything; Acme has a site, Northwind has
    a goal that is behind."""
    assert sync_playwright is not None and CHROME, "Playwright and Chrome are required"
    dbp = tmp_path / "l.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    from ops_dashboard import db
    monkeypatch.setattr(db, "DB_PATH", dbp)
    db.init_db()
    from ops_dashboard import boardroom, business_goals, db_ga
    from ops_dashboard import projects as projects_mod
    from ops_dashboard.projects import Project
    db.create_team("holding", "Holding")
    db.create_team("acme", "Acme Shop", type="mixed")
    db.create_team("northwind", "Northwind")
    monkeypatch.setattr(projects_mod, "PROJECTS", [
        Project(key="acme", name="Acme", aliases=[]),
        Project(key="northwind", name="Northwind", aliases=[]),
    ])
    now = int(time.time())
    failed = boardroom.create_ceo(name="Acme CEO", project_slug="acme", persona_summary="runs the shop")
    busy = boardroom.create_ceo(name="Busy CEO", project_slug=None, persona_summary="at work")
    asleep = boardroom.create_ceo(name="Sleepy CEO", project_slug=None, persona_summary="asleep")
    boardroom.create_ceo(name="Quiet CEO", project_slug=None, persona_summary="never asked")
    with db.get_connection() as conn:
        conn.execute(
            "INSERT INTO ceo_messages (member_id, user_id, role, content, created_at) VALUES (?, NULL, 'ceo', ?, ?)",
            (failed["id"], FAILED, now - 3600),
        )
        conn.execute("UPDATE team_members SET status = 'working', last_active_at = ? WHERE id = ?",
                     (now - 600, busy["id"]))
        conn.execute("UPDATE team_members SET status = 'working', last_active_at = ? WHERE id = ?",
                     (now - 10 * DAY, asleep["id"]))
    # Acme has a site; the table of sites is made when the first one is added.
    from ops_dashboard.indexers import live_urls as live_urls_indexer
    live_urls_indexer.upsert_url("www.acme.test", "https://www.acme.test/", project="acme", kind="marketing")
    # Northwind reads its visits from a site with no visits yet: 0 of 100 is behind.
    db_ga.add_ga_site("properties/1", "northwind.test", "northwind")
    business_goals.set_goal("northwind", "sessions_7d", 100)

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


def _page(browser, width):
    # English words: the page follows the language of the browser.
    return browser.new_page(viewport={"width": width, "height": 900}, locale="en-US")


def _boardroom(browser, board, width=1280):
    page = _page(browser, width)
    page.goto(board + "/boardroom", wait_until="domcontentloaded")
    page.wait_for_selector(".ceo", timeout=20000)
    return page


def _portfolio(browser, board, width=1280):
    page = _page(browser, width)
    page.goto(board + "/boardroom/portfolio", wait_until="domcontentloaded")
    page.wait_for_selector("#tbody tr td strong", timeout=20000)
    return page


def test_the_cards_are_grouped_by_state_and_the_dormant_ones_folded(board, browser):
    page = _boardroom(browser, board)

    groups = page.locator(".group").evaluate_all("els => els.map(e => e.dataset.group)")
    needs = page.locator('[data-group="needs"]').inner_text()
    working = page.locator('[data-group="working"]').inner_text()
    dormant = page.locator('details[data-group="dormant"]')

    assert groups == ["needs", "working", "idle", "dormant"]
    assert "Acme CEO" in needs
    assert "Busy CEO" in working
    assert "Sleepy CEO" in (dormant.text_content() or "")
    assert dormant.get_attribute("open") is None, "the dormant cards start folded"
    assert not page.locator("a.ceo", has_text="Sleepy CEO").is_visible()


def test_the_state_is_one_dot_and_one_word(board, browser):
    page = _boardroom(browser, board)

    failed = page.locator("a.ceo", has_text="Acme CEO")
    busy = page.locator("a.ceo", has_text="Busy CEO")

    assert failed.locator(".status").inner_text().strip() == "failed"
    assert failed.locator(".dot.s-blocked").count() == 1
    assert busy.locator(".status").inner_text().strip() == "working"
    assert busy.locator(".dot.s-working").count() == 1
    for text in page.locator("a.ceo").all_inner_texts():
        assert not any(ch in text for ch in "🟢🟡🔴⚪💤"), text


def test_the_accent_is_on_the_action_not_on_the_numbers(board, browser):
    page = _portfolio(browser, board)

    colors = page.evaluate(
        "() => { const css = getComputedStyle(document.documentElement);"
        " const probe = document.createElement('span'); document.body.appendChild(probe);"
        " probe.style.color = css.getPropertyValue('--cl-accent'); const accent = getComputedStyle(probe).color;"
        " probe.remove();"
        " return {accent, number: getComputedStyle(document.getElementById('kpi-total')).color,"
        "  plan: getComputedStyle(document.querySelector('.goal-plan')).borderColor}; }")
    labels = page.locator(".kpi .label").all_inner_texts()

    assert colors["number"] != colors["accent"]
    assert colors["plan"] == colors["accent"]
    assert labels[2].strip().lower() == "behind on a goal"
    assert page.locator("#kpi-behind").inner_text() == "1"


def test_a_business_shows_its_site_under_its_name(board, browser):
    page = _portfolio(browser, board)

    acme = page.locator("#tbody tr", has_text="Acme").locator(".key").inner_text()
    northwind = page.locator("#tbody tr", has_text="Northwind").locator(".key").inner_text()

    assert acme == "acme.test"
    assert northwind == "northwind", "no site: the key of the business"


def test_a_narrow_window_keeps_the_buttons_and_the_table_on_screen(board, browser):
    page = _boardroom(browser, board, width=390)
    right = page.evaluate("() => Math.max(...[...document.querySelectorAll('.topbar .btn')]"
                          ".map(b => b.getBoundingClientRect().right))")
    assert right <= 390, "the buttons of the Boardroom stay inside the window"

    page = _portfolio(browser, board, width=390)
    wide = page.evaluate("() => document.documentElement.scrollWidth")
    head = page.locator("thead").is_visible()
    first = page.locator("#tbody tr").first.inner_text()

    assert wide <= 390, "nothing runs off the side"
    assert not head, "one block per business: no header row"
    assert "Northwind" in first and "Sessions, last 7 days" in first

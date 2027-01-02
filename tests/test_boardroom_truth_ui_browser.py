"""The Boardroom tells the truth at a glance (design critique, 2-jan).

Three things the critique put first:

* a CEO whose last message is a failure of the provider shows one line that
  says what failed, never the raw error of the provider;
* a CEO that never did anything shows no time at all, never "just now";
* the portfolio says how each business is doing first: its goals, then its
  last activity, then its CEO; the businesses with goals lead, an empty cell
  stays blank instead of a dash, and a business with no CEO gets one link.

This test drives a real browser because the cards and the table are drawn by
the page's own script. It only talks to its own server on 127.0.0.1. Names
are invented (Acme, Northwind).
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

FAILED = (
    "(configured provider minimax raised APIStatusError: Error code: 402 - "
    "{'type': 'error', 'error': {'type': 'insufficient_balance_erro; falling back)"
)


@pytest.fixture
def board(tmp_path, monkeypatch):
    """A server with two businesses: Acme has a CEO whose provider failed,
    Northwind has a goal and no CEO; and a CEO that never did anything."""
    assert sync_playwright is not None and CHROME, "Playwright and Chrome are required"
    dbp = tmp_path / "b.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    from ops_dashboard import db
    monkeypatch.setattr(db, "DB_PATH", dbp)
    db.init_db()
    from ops_dashboard import boardroom, business_goals
    from ops_dashboard import projects as projects_mod
    from ops_dashboard.projects import Project
    db.create_team("holding", "Holding")
    db.create_team("acme", "Acme Shop", type="mixed")
    db.create_team("northwind", "Northwind")
    # Acme comes first in the registry; Northwind has the goal.
    monkeypatch.setattr(projects_mod, "PROJECTS", [
        Project(key="acme", name="Acme", aliases=[]),
        Project(key="northwind", name="Northwind", aliases=[]),
    ])
    acme = boardroom.create_ceo(name="Acme CEO", project_slug="acme", persona_summary="runs the shop")
    boardroom.create_ceo(name="Quiet CEO", project_slug=None, persona_summary="never asked")
    with db.get_connection() as conn:
        conn.execute(
            "INSERT INTO ceo_messages (member_id, user_id, role, content, created_at) VALUES (?, NULL, 'ceo', ?, ?)",
            (acme["id"], FAILED, int(time.time()) - 3600),
        )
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
def page(board):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROME)
        try:
            # English words: the page follows the language of the browser.
            yield browser.new_page(viewport={"width": 1280, "height": 900}, locale="en-US")
        finally:
            browser.close()


def test_a_failed_provider_is_a_line_of_state_not_words_of_the_ceo(board, page):
    page.goto(board + "/boardroom", wait_until="domcontentloaded")
    page.wait_for_selector(".ceo", timeout=20000)

    card = page.locator("a.ceo", has_text="Acme CEO").inner_text()

    assert "Could not answer: MiniMax has no credit left" in card
    assert "APIStatusError" not in card
    assert "402" not in card


def test_a_ceo_that_never_did_anything_shows_no_time(board, page):
    page.goto(board + "/boardroom", wait_until="domcontentloaded")
    page.wait_for_selector(".ceo", timeout=20000)

    card = page.locator("a.ceo", has_text="Quiet CEO").inner_text()

    assert "No recent activity" in card
    assert "just now" not in card


def test_the_portfolio_puts_the_goals_first_and_leaves_no_dashes(board, page):
    page.goto(board + "/boardroom/portfolio", wait_until="domcontentloaded")
    page.wait_for_selector("#tbody tr td strong", timeout=20000)

    heads = [h.strip().lower() for h in page.locator("thead th").all_inner_texts()]
    names = page.locator("#tbody tr td:first-child strong").all_inner_texts()
    cells = [c.strip() for c in page.locator("#tbody td").all_inner_texts()]
    northwind = page.locator("#tbody tr", has_text="Northwind")

    assert heads == ["business", "goals this week", "last activity", "ceo"]
    assert names[0] == "Northwind", "the business with a goal comes first"
    assert "—" not in cells
    assert not any("unassigned" in c for c in cells)
    # the CEO form opens with the business chosen
    assert northwind.locator("a.assign").get_attribute("href") == "/boardroom/create?project=northwind"
    assert "Sessions, last 7 days" in northwind.inner_text()

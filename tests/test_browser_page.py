"""/browser page (browser design PR 4): served, inert outside the app,
behind the experimental flag, and only talks to the browser_* commands."""
from __future__ import annotations

import re
from pathlib import Path

from ops_dashboard.routing import router

WEB = Path(__file__).resolve().parent.parent / "ops_dashboard" / "web"
HTML = (WEB / "browser.html").read_text()
# The page is the markup plus the script it loads: the code of the page
# lives in browser.js (the .html keeps the structure and the dictionary
# keys). Both are the page.
JS = (WEB / "browser.js").read_text()
PAGE = HTML + JS
# The page's words live in its dictionary now; the page keeps them as the
# default and as the fallback. Both are the same words.
DICT = (WEB / "i18n" / "browser.en.json").read_text()
WORDS = HTML + DICT


def test_route_registered():
    from ops_dashboard import routes_meta  # noqa: F401
    assert any(m == "GET" and p == "/browser" for m, _, _, p in router._routes)


def test_page_uses_only_browser_commands():
    cmds = set(re.findall(r'inv\("([a-z_]+)"', PAGE))
    assert cmds and all(c.startswith("browser_") for c in cmds), cmds


def test_page_is_inert_without_tauri_and_behind_flag():
    assert "__TAURI_INTERNALS__" in PAGE
    assert "only available inside the ConductLoop desktop app" in WORDS
    assert 'cl.browser.experimental' in PAGE


def test_no_innerhtml_with_page_data():
    # Titles/URLs come from untrusted pages: only textContent.
    for line in PAGE.splitlines():
        if "innerHTML" in line:
            assert "t." not in line and "url" not in line.lower(), line


def test_hides_tabs_when_leaving():
    # The app hides the tabs when the main webview starts loading any page and
    # shows them when the browser page has loaded (also from the history cache).
    lib = (Path(__file__).resolve().parent.parent / "desktop" / "src-tauri" / "src" / "lib.rs").read_text()
    started = lib.index("PageLoadEvent::Started => {")
    assert "browser::set_visible(webview.app_handle(), false)" in lib[started:started + 200]
    finished = lib.index("PageLoadEvent::Finished => {")
    assert "browser::set_visible(webview.app_handle(), true)" in lib[finished:finished + 300]
    assert '"/browser" | "/browser.html"' in lib
    # A visibility call from the page while it is being left gets frozen in the
    # history cache and delivered on the way back, hiding the tabs again.
    assert '"pagehide"' not in PAGE and '"visibilitychange"' not in PAGE
    assert '"pageshow"' in PAGE


def test_save_page_not_send_to_vault():
    """Clips go into ConductLoop's index (source=web), not the notes folder.
    The old label "Send to vault" sounded like writing into the Obsidian vault."""
    assert "Send to vault" not in WORDS
    assert "Saved to vault" not in WORDS
    assert 'id="clip"' in HTML and ">Save page<" in HTML
    assert "not written into your notes folder" in WORDS
    assert "Saved: " in WORDS


def test_tab_strip_survives_a_refresh_during_a_click():
    # setInterval(refresh) used to rebuild #tabs between mousedown and click,
    # which drops the gesture. Act on pointerdown and skip identical rebuilds.
    assert 'addEventListener("pointerdown"' in PAGE
    assert "tabsSig" in PAGE
    assert "data-id" in PAGE
    assert "browser_focus_ui" in PAGE


def test_blank_tabs_do_not_steal_the_keyboard():
    rs = (Path(__file__).resolve().parent.parent / "desktop" / "src-tauri" / "src" / "browser.rs").read_text()
    assert "fn tab_should_show" in rs
    assert "blank_user_tabs_stay_hidden" in rs
    assert "browser_focus_ui" in rs
    # The old 300ms sleep-then-focus race is gone; blank tabs stay hidden instead.
    assert "from_millis(300)" not in rs
    assert "focus_ui(app)" in rs

"""The pairing QR in the desktop app: a door, two one-click buttons, a clean page.

Task #197. Pairing a phone is a first-class feature of the app, so it is
easy to find: the sidebar of every page carries a door to it (/pair), the
page says how to go back to the app, and the QR can be copied as a link or
saved as a file with one click.

What is checked here (no browser, no Mac needed):

* the server answers the page (200) and draws the QR (a real SVG);
* the nav of the app opens /pair in one click, and the word of that door is
  written in English and in Spanish;
* the dictionaries of the page hold the same keys on both sides, and every
  word the page uses exists in both languages;
* the page carries no inline code (no ``style=`` attribute, no ``on*=``
  handler, no inline ``<script>``) and the server sends it with the strict
  policy of the app.

    pytest tests/test_pair_qr_ui.py -q
"""
from __future__ import annotations

import json
import re
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"
PAIR_HTML = (WEB / "pair.html").read_text(encoding="utf-8")
PAIR_JS = (WEB / "pair.js").read_text(encoding="utf-8")
PAIR_CSS = (WEB / "pair.css").read_text(encoding="utf-8")
NAV = (WEB / "app-nav.js").read_text(encoding="utf-8")


# ── the server ──────────────────────────────────────────────────────────────

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on a real port."""
    from ops_dashboard import db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "pair-qr.db")
    db.init_db()
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path))
    from ops_dashboard.server import DashboardHandler

    class Quiet(DashboardHandler):
        def log_message(self, *args):
            pass

    port = _free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Quiet)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    httpd.shutdown()


def _get(base: str, path: str):
    """(status, body, headers) of a GET, errors included."""
    try:
        with urllib.request.urlopen(base + path, timeout=20) as r:
            return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


# ── the page and the QR ─────────────────────────────────────────────────────

def test_the_pair_page_is_served(server):
    """The page of the pairing answers: it is a door of the app."""
    status, body, _headers = _get(server, "/pair")
    assert status == 200
    assert b"<html" in body.lower()


def test_the_qr_is_a_real_svg(server):
    """The QR of a payload is drawn by the server, as an SVG."""
    payload = json.dumps({"v": 1, "name": "iPhone", "token": "abc",
                          "hosts": ["http://127.0.0.1:7777"]})
    status, body, headers = _get(server, "/api/pair/qr.svg?data=" + urllib.parse.quote(payload))
    assert status == 200
    assert headers.get("Content-Type", "").startswith("image/svg+xml")
    assert "<svg" in body.decode("utf-8")
    # Without a payload there is nothing to draw.
    status, _body, _headers = _get(server, "/api/pair/qr.svg")
    assert status == 400


# ── the door in the nav ─────────────────────────────────────────────────────

def test_the_nav_opens_the_pairing_in_one_click():
    """The sidebar of every page carries the door: it is not only in ⌘K."""
    entries = re.findall(r"\['link', '([^']+)', '([a-z_.]+)', '([^']*)', '([a-z]+)'", NAV)
    assert ("/pair", "nav.pair") in [(href, key) for href, key, _label, _icon in entries]


def test_the_word_of_the_door_is_in_both_languages():
    """The door says what it is, in the language of the person."""
    en = json.loads((I18N / "en.json").read_text(encoding="utf-8"))
    es = json.loads((I18N / "es.json").read_text(encoding="utf-8"))
    assert en["nav"]["pair"] == "Pair phone (QR)"
    assert es["nav"]["pair"]
    assert en["nav"]["pair"] != es["nav"]["pair"]


def test_the_page_says_how_to_go_back_to_the_app():
    """The page stands on its own (no sidebar): it says where to go back to."""
    assert 'href="/"' in PAIR_HTML
    assert 'data-i18n="pair.back"' in PAIR_HTML


# ── the two one-click doors of the QR ──────────────────────────────────────

def test_the_qr_has_a_copy_button_and_a_download_button():
    """One click each: the link on the clipboard and the QR as a file."""
    assert 'id="copy-link"' in PAIR_HTML
    assert 'id="download-qr"' in PAIR_HTML
    assert "copyLink" in PAIR_JS
    assert "downloadQr" in PAIR_JS
    # The clipboard is written, and the person is told about it.
    assert "copyText(last.payload)" in PAIR_JS
    assert "notify(tr('pair.copied'))" in PAIR_JS
    assert "notifyError(tr('pair.copy_failed'))" in PAIR_JS
    # The QR is saved as a file, not opened in a tab (the window has no tabs).
    assert "a.download = 'conductloop-pair-'" in PAIR_JS
    assert "notify(tr('pair.downloaded'))" in PAIR_JS


def test_the_buttons_sit_next_to_the_qr():
    """The buttons are of the QR: the same row, under the picture."""
    assert 'class="qr-row"' in PAIR_HTML
    assert 'class="qr-actions"' in PAIR_HTML
    assert ".qr-row" in PAIR_CSS and ".qr-actions" in PAIR_CSS


# ── the strict policy ──────────────────────────────────────────────────────

class _Scan(HTMLParser):
    """What the policy of the page would have to allow or forbid."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.style_attrs = 0
        self.handlers = 0
        self.inline_scripts = 0

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "script" and "src" not in a:
            self.inline_scripts += 1
        for name in a:
            if name == "style":
                self.style_attrs += 1
            elif name.startswith("on"):
                self.handlers += 1

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)


def test_the_page_carries_no_inline_code():
    """No style= attribute, no on*= handler, no inline <script>: the page
    can be served with the strict policy (style-src 'self')."""
    scan = _Scan()
    scan.feed(PAIR_HTML)
    assert scan.style_attrs == 0
    assert scan.handlers == 0
    assert scan.inline_scripts == 0
    assert "<style" not in PAIR_HTML
    # The styles are a file of their own now.
    assert 'href="/pair.css"' in PAIR_HTML


def test_the_server_sends_the_strict_policy_to_the_pairing_page(server):
    """One policy, the strict one: nothing to allow, nothing inline."""
    status, _body, headers = _get(server, "/pair")
    assert status == 200
    policies = headers.get_all("Content-Security-Policy")
    assert policies, "the page is served with no policy"
    assert len(policies) == 1, policies
    policy = policies[0]
    assert "'unsafe-inline'" not in policy
    assert "script-src 'self'" in policy
    assert "style-src 'self'" in policy


def test_the_styles_of_the_page_are_served(server):
    """The file of the styles answers, as a stylesheet."""
    status, body, headers = _get(server, "/pair.css")
    assert status == 200
    assert headers.get("Content-Type", "").startswith("text/css")
    assert b".qr-row" in body


# ── the two languages ──────────────────────────────────────────────────────

def _leaves(obj: dict, prefix: str = "") -> dict:
    """Every word of a dictionary, as dotted paths."""
    out: dict[str, str] = {}
    for key, value in obj.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            out.update(_leaves(value, path))
        else:
            out[path] = value
    return out


def test_the_dictionary_of_the_page_holds_the_same_keys_in_both_languages():
    """A word in one language and not in the other is a word nobody reads."""
    en = _leaves(json.loads((I18N / "pair.en.json").read_text(encoding="utf-8")))
    es = _leaves(json.loads((I18N / "pair.es.json").read_text(encoding="utf-8")))
    assert set(en) == set(es)
    for key in ("pair.back", "pair.copy_link", "pair.copied", "pair.copy_failed",
                "pair.download_qr", "pair.downloaded", "pair.download_failed",
                "pair.qr_hint"):
        assert en.get(key), key
        assert es.get(key), key
    for key in en:
        assert en[key].strip(), key
        assert es[key].strip(), key


def test_the_shared_dictionaries_hold_the_same_keys_in_the_same_order():
    """The shared dictionary is one list, in both languages."""
    en = _leaves(json.loads((I18N / "en.json").read_text(encoding="utf-8")))
    es = _leaves(json.loads((I18N / "es.json").read_text(encoding="utf-8")))
    assert list(en) == list(es)
    assert "nav.pair" in en
    assert "nav.pair" in es


def test_every_word_the_page_uses_exists_in_both_languages():
    """The page must not ask for a word it does not have: it would show the
    key itself instead of the sentence."""
    used = set(re.findall(r'data-i18n(?:-ph|-title|-label)?="([a-z0-9_.]+)"', PAIR_HTML))
    used |= set(re.findall(r"tr\('([a-z0-9_.]+)'", PAIR_JS))
    served = set()
    for name in ("pair.en.json", "en.json"):
        for section, body in json.loads((I18N / name).read_text(encoding="utf-8")).items():
            served |= {f"{section}.{key}" for key in body}
    assert used
    for key in used:
        assert key in served, key

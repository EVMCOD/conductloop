"""The cap of the day and the summary of the morning (task #184).

Two things the page of the jobs grew:

* **the quick caps** — one click sets the cap of the day, so the person
  does not have to type the number of the money;
* **the summary of the morning** — the night the person slept through, in
  Markdown, with one click to copy it into their notes or into Slack.

The corners of the cap are pinned here, because a client may still ask for
them: a cap that is not a number of cents (a word, a boolean, a NaN, a
number with cents left in it), a cap that is negative and a cap that is too
big to be kept are a 400 of the route and **never** a 500 of the server.
A cap of 0 is not a corner: it is the cap of the day with no limit, and
the loop spends what the work needs.

The summary of the morning is read the way the panel of the jobs reads
everything else: a summary that cannot be read is an empty summary, not a
500 — the page asks for it on every visit.

The checks of the page read the source: they run in CI without a browser.
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "ops_dashboard" / "web"
JOBS_JS = (WEB / "jobs.js").read_text(encoding="utf-8")
JOBS_HTML = (WEB / "jobs.html").read_text(encoding="utf-8")
JOBS_CSS = (WEB / "jobs.css").read_text(encoding="utf-8")


def _words(lang: str) -> dict:
    path = WEB / "i18n" / f"jobs.{lang}.json"
    return json.loads(path.read_text(encoding="utf-8"))["jobs"]


class _FakeHandler:
    """A handler that only records what it was told to answer: the gate of
    the group (local only, the size of the body) is what is under test."""

    def __init__(self, *, local: bool = True, body: bytes = b"{}"):
        self.local = local
        self.sent: tuple = ()
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = io.BytesIO(body)

    def _is_local(self) -> bool:
        return self.local

    def _send(self, status, body, content_type="text/html", headers=None):
        self.sent = (status, body, content_type)

    def json(self):
        return json.loads(self.sent[1])


def _post(handler, fn, body: dict, **path):
    """Call a route with a body, the way the router does."""
    handler.rfile = io.BytesIO(json.dumps(body).encode())
    handler.headers = {"Content-Length": str(len(handler.rfile.getvalue()))}
    fn(handler, **path)
    return handler.json()


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from ops_dashboard import db as _db

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "jobs.db")
    _db.init_db()
    return _db


# ── the cap of the day ──────────────────────────────────────────────────────

def test_the_cap_of_the_day_is_set_through_the_route(db):
    """POST /api/agent-jobs/budget — the money the loop may spend today."""
    from ops_dashboard import routes_jobs

    handler = _FakeHandler()
    data = _post(handler, routes_jobs.agent_jobs_budget, {"cents": 250})
    assert handler.sent[0] == 200
    assert data["ok"] is True
    assert data["app_budget_cents"] == 250


def test_a_cap_of_zero_is_the_cap_with_no_limit(db):
    """0 is not a corner: it is the cap of the day without a limit, and the
    quick cap "Unlimited" of the page sends exactly that."""
    from ops_dashboard import routes_jobs

    handler = _FakeHandler()
    data = _post(handler, routes_jobs.agent_jobs_budget, {"cents": 0})
    assert handler.sent[0] == 200
    assert data["ok"] is True
    assert data["app_budget_cents"] == 0


CORNERS = [
    {"cents": -1},                  # a cap of negative money is not a cap
    {"cents": -100},                # the same, of another size
    {"cents": "250"},               # a word where a number was expected
    {"cents": "abc"},
    {"cents": True},                # a boolean is not a number of cents
    {"cents": False},
    {"cents": None},                # no cap at all
    {"cents": float("nan")},        # the number nobody meant
    {"cents": float("inf")},
    {"cents": float("-inf")},
    {"cents": 12.5},                # cents with cents left in them
    {"cents": [250]},               # a list of numbers is not a number
    {"cents": {"amount": 250}},
    {"cents": 10 ** 13},            # too big for the database to keep
]


@pytest.mark.parametrize("body", CORNERS)
def test_a_cap_that_is_not_a_cap_is_a_400_and_never_a_500(db, body):
    """The corners of the group: the route answers with a status of its own
    and never with the traceback of the server."""
    from ops_dashboard import routes_jobs

    handler = _FakeHandler()
    _post(handler, routes_jobs.agent_jobs_budget, body)
    assert handler.sent[0] == 400, body
    assert handler.sent[0] != 500, body
    data = handler.json()
    assert data["ok"] is False
    assert data["error"] == "validation_error"


def test_a_cap_of_the_quick_caps_is_kept(db):
    """The quick caps of the page are cents: €2, €5, €10 and no cap."""
    from ops_dashboard import routes_jobs

    for cents in (200, 500, 1000, 0):
        handler = _FakeHandler()
        data = _post(handler, routes_jobs.agent_jobs_budget, {"cents": cents})
        assert handler.sent[0] == 200, cents
        assert data["app_budget_cents"] == cents, cents


# ── the summary of the morning ──────────────────────────────────────────────

def test_the_summary_of_the_morning_is_the_night_before(db):
    """GET /api/morning-summary — the night, its numbers and the document
    the person copies."""
    from ops_dashboard import routes_jobs

    handler = _FakeHandler()
    routes_jobs.morning_summary(handler)
    assert handler.sent[0] == 200
    data = handler.json()
    assert data["ok"] is True
    assert data["date"]
    assert data["markdown"]
    summary = data["summary"]
    for key in ("sessions", "tasks", "jobs", "cost_cents", "empty"):
        assert key in summary, key


def test_the_summary_of_the_morning_is_local_only(db):
    """The gate of the group: the night of the person is not something a
    device on the network gets to read."""
    from ops_dashboard import routes_jobs

    handler = _FakeHandler(local=False)
    routes_jobs.morning_summary(handler)
    assert handler.sent[0] == 403


def test_a_summary_that_cannot_be_read_is_not_a_500(db, monkeypatch):
    """A night that cannot be written is a night that says so: the answer
    is a 200 with an empty summary, never a 500 of the server."""
    from ops_dashboard import night, routes_jobs

    def broken(*args, **kwargs):
        raise RuntimeError("the database is not there")

    monkeypatch.setattr(night, "build_report", broken)
    handler = _FakeHandler()
    routes_jobs.morning_summary(handler)
    assert handler.sent[0] == 200
    assert handler.sent[0] != 500
    data = handler.json()
    assert data["ok"] is False
    assert data["markdown"] == ""


def test_the_route_of_the_summary_is_registered():
    """The group of the jobs answers on the shared registry."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    assert ("GET", "/api/morning-summary") in set(router.registered())


# ── the quick caps ──────────────────────────────────────────────────────────

def test_the_page_has_the_quick_caps_of_the_day():
    """One click sets the cap: the buttons are next to the field of the cap
    and each of them carries the cents it sets."""
    assert 'id="cap-presets"' in JOBS_HTML
    for cents in ("200", "500", "1000", "0"):
        assert 'data-cents="' + cents + '"' in JOBS_HTML, cents
    # They are buttons of their own: they never submit the form.
    assert 'type="button" class="preset"' in JOBS_HTML


def test_a_click_on_a_quick_cap_saves_the_cap():
    """The click reads the cents of the button and puts them in the field
    and in the request: the person does not type."""
    assert "button[data-cents]" in JOBS_JS
    assert "getAttribute('data-cents')" in JOBS_JS
    assert "/api/agent-jobs/budget" in JOBS_JS
    assert "function saveCap(cents)" in JOBS_JS


def test_the_quick_cap_that_is_the_cap_of_the_day_is_marked():
    """The person sees where the money stands: the quick cap of the day is
    the one that looks like the chosen one."""
    assert "function markPreset(cents)" in JOBS_JS
    assert "classList.toggle('on'" in JOBS_JS


# ── the copy of the morning summary ─────────────────────────────────────────

def test_the_morning_card_has_a_copy_button():
    assert 'id="copy-morning"' in JOBS_HTML
    assert 'id="morning-text"' in JOBS_HTML
    assert 'id="morning-card"' in JOBS_HTML
    assert "getElementById('copy-morning')" in JOBS_JS


def test_the_copy_takes_the_markdown_of_the_night():
    """What lands in the clipboard is the document, not the page."""
    assert "/api/morning-summary" in JOBS_JS
    assert "morning.markdown = d.markdown || ''" in JOBS_JS
    assert "copyText(morning.markdown)" in JOBS_JS


def test_the_copy_falls_back_when_the_clipboard_is_not_there():
    """A WebView without the async clipboard still copies: a hidden field and
    the old command do the work. And when even that fails, the text is
    selected, so the person copies it by hand."""
    assert "navigator.clipboard" in JOBS_JS
    assert "execCommand('copy')" in JOBS_JS
    assert "selectMorning" in JOBS_JS


def test_the_copy_says_what_happened():
    """A toast says it worked, and a toast says it did not."""
    assert "notify(t('jobs.morning_copied'))" in JOBS_JS
    assert "notifyError(t('jobs.morning_copy_failed'))" in JOBS_JS
    assert "notifyError(t('jobs.morning_failed'))" in JOBS_JS


# ── the words ───────────────────────────────────────────────────────────────

NEW_KEYS = (
    "presets_label", "preset_2", "preset_5", "preset_10", "preset_unlimited",
    "cap_removed", "morning_title", "morning_hint", "morning_sessions",
    "morning_tasks", "morning_jobs", "morning_cost", "morning_copied",
    "copy_morning", "morning_copy_failed", "morning_failed",
)


def test_the_words_of_the_new_buttons_are_written_in_both_languages():
    en, es = _words("en"), _words("es")
    for key in NEW_KEYS:
        assert en.get(key), "en: jobs." + key
        assert es.get(key), "es: jobs." + key


def test_the_two_languages_have_the_same_words():
    assert set(_words("en")) == set(_words("es"))


def test_every_word_the_page_uses_is_in_the_dictionary():
    # Only the keys in quotes are words: "jobs.map" is a method of the page.
    used = set(re.findall(r"['\"]jobs\.([a-z_]+)['\"]", JOBS_JS))
    marked = set(re.findall(r'data-i18n(?:-label)?="jobs\.([a-z_]+)"', JOBS_HTML))
    assert used and marked
    for lang in ("en", "es"):
        words = _words(lang)
        for key in used | marked:
            assert key in words, lang + ": jobs." + key


def test_the_words_are_not_empty():
    for lang in ("en", "es"):
        for key in NEW_KEYS:
            assert _words(lang)[key].strip(), lang + ": jobs." + key


# ── the CSP ─────────────────────────────────────────────────────────────────

def test_the_page_writes_no_inline_code():
    """The page of the jobs is served with a strict policy: no inline
    script, no inline style, no event handler in the source."""
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", JOBS_HTML, re.I)
    assert not re.search(r"\son[a-z]+\s*=\s*[\"']", JOBS_HTML, re.I)
    assert not re.search(r"\sstyle\s*=\s*[\"']", JOBS_HTML, re.I)
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", JOBS_JS, re.I)
    assert not re.search(r"\son[a-z]+\s*=\s*[\"']", JOBS_JS, re.I)
    assert not re.search(r"\sstyle\s*=\s*[\"']", JOBS_JS, re.I)
    assert not re.search(r"setAttribute\(\s*['\"](?:style|on[a-z]+)['\"]", JOBS_JS, re.I)
    assert not re.search(r"\beval\s*\(|\bnew\s+Function\b|document\.write", JOBS_JS)


def test_the_page_of_the_jobs_is_served_with_the_strict_policy():
    from ops_dashboard import routes_jobs
    from ops_dashboard.routes_learning import PAGE_CSP

    assert "'unsafe-inline'" not in PAGE_CSP
    assert "script-src 'self'" in PAGE_CSP
    assert routes_jobs.PAGE_CSP == PAGE_CSP


def test_the_page_asks_the_server_for_nothing_outside_the_app():
    assert not re.search(r"""(?:fetch|EventSource|WebSocket)\s*\(\s*['"`]https?://""", JOBS_JS)
    assert not re.search(r"""\.(?:src|href)\s*=\s*['"`]\s*(?:https?:)?//""", JOBS_JS)


def test_the_styles_of_the_new_cards_are_in_the_stylesheet_of_the_page():
    assert ".presets" in JOBS_CSS
    assert ".morning-text" in JOBS_CSS
    assert ".morning-counts" in JOBS_CSS

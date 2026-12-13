"""The impact of the rules in the "Aprendizaje" page (task #20).

The page shows, next to every active lesson, how the tasks that carried it
went: how many came through (``helpful``), how many did not (``neutral``),
how many had to be rescued by hand (``rescued``) and how many there were in
total.

This file pins the wiring between the two halves:

* the page asks the endpoint that already exists (``/api/learning/impact``);
* the numbers it draws are the ones the server sends — the same keys, the
  same meaning — and it draws them next to the *active* lessons only;
* the words come from the dictionary of the page, in both languages;
* the page stays inside its strict CSP: no inline script, no inline style.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "ops_dashboard" / "web"

# What the server sends and what the page draws.
IMPACT_KEYS = {"total", "helpful", "neutral", "rescued", "rate", "enough", "items",
               "rules", "min_sample", "retire_rate", "retired"}
IMPACT_ITEM_KEYS = {"kind", "id", "helpful", "neutral", "rescued", "total", "rate", "enough",
                    "sample", "sample_rate", "verdict", "status", "text", "retired",
                    "retired_at", "restored_at", "timeline"}
# The keys of a rule that the page reads (the numbers it draws).
READ_KEYS = {"kind", "id", "helpful", "neutral", "rescued", "total", "rate", "enough",
             "verdict", "retired", "retired_at"}
# The words of the new panel, in both languages.
IMPACT_WORDS = ("impact_hint", "impact_summary", "impact_summary_rescued", "impact_none",
                "impact_badge", "impact_badge_rescued", "impact_rate", "impact_low",
                "impact_retired", "rule_retired", "rule_retired_why", "rule_undo",
                "verdict_helps", "verdict_does_not_help", "verdict_not_enough_tasks",
                "verdict_not_measured")


def _js() -> str:
    return (WEB / "learning.js").read_text(encoding="utf-8")


def _code() -> str:
    """The script without its comments: the header names the sinks it avoids."""
    return re.sub(r"^\s*//.*$", "", _js(), flags=re.M)


def _html() -> str:
    return (WEB / "learning.html").read_text(encoding="utf-8")


def _dict(lang: str) -> dict:
    data = json.loads((WEB / "i18n" / f"learning.{lang}.json").read_text(encoding="utf-8"))
    return data["learning"]


# ── the page asks the endpoint that already exists ────────────────────────

def test_the_page_asks_the_impact_endpoint():
    """The report is the one the server already builds: the page only reads
    it, it does not count anything on its own."""
    js = _js()
    assert "api('GET', '/api/learning/impact')" in js
    # And it asks nothing else: the page only talks to /api/learning/*.
    for path in re.findall(r"['\"](/api/[a-z0-9_/\-]*)", js):
        assert path.startswith("/api/learning/"), path


def test_the_numbers_of_the_badge_come_from_the_report():
    """The badge reads the report the server sends: ``helpful``, ``neutral``
    and the total, next to the lesson they belong to."""
    js = _js()
    for key in READ_KEYS:
        assert re.search(r"\b(?:it|d)\." + key + r"\b", js), key
    assert "impactBadge(l)" in js
    # Only the active rules are measured: a proposal has not been used yet.
    assert "if (l.status === 'active')" in js
    assert "meta.appendChild(badge)" in js


def test_the_summary_of_the_card_is_filled_by_the_page():
    html = _html()
    assert 'id="impact-summary"' in html
    assert 'data-i18n="learning.impact_hint"' in html
    js = _js()
    assert "$('impact-summary')" in js
    assert "t('impact_summary'" in js and "t('impact_none'" in js


# ── the words come from the dictionary of the page, in both languages ──────

def test_the_words_of_the_impact_are_in_both_dictionaries():
    es, en = _dict("es"), _dict("en")
    for key in IMPACT_WORDS:
        assert key in es, key
        assert key in en, key
        assert es[key] and en[key], key
    # The same keys, in the same order, in the two files.
    assert list(es) == list(en)


def test_the_copy_of_the_page_and_the_dictionary_say_the_same():
    """learning.js keeps the words for a page with no i18n loaded: they are the
    same words as the ones in the dictionary."""
    js = _js()
    for lang in ("es", "en"):
        start = js.index(f"    {lang}: {{")
        end = js.index("\n    }", start)
        block = js[start:end]
        words = dict(re.findall(r"([a-z][a-z0-9_]*):\s*'((?:[^'\\]|\\.)*)'", block))
        for key in IMPACT_WORDS:
            assert key in words, (lang, key)
            assert words[key] == _dict(lang)[key], (lang, key)


# ── the page stays inside its strict CSP ──────────────────────────────────

def test_the_page_adds_no_inline_code():
    """The page is served with a strict policy (script-src 'self', style-src
    'self'): no inline script, no handler, no style attribute."""
    html = _html()
    assert not re.search(r"<script(?![^>]*\ssrc=)", html)
    assert not re.search(r"\son[a-z]+=", html)
    assert not re.search(r"\sstyle=", html)
    js = _code()
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write", js)
    assert not re.search(r"setAttribute\(\s*['\"](?:style|on[a-z]+)['\"]", js)


# ── the shape of the report is the shape the page expects ─────────────────

def test_the_report_sends_the_keys_the_page_reads(tmp_path, monkeypatch):
    from ops_dashboard import db

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "impact.db")
    db.init_db()
    from ops_dashboard.learning import impact

    impact.record("helpful", lesson_ids=[1], session_id=1, task_id=1)
    impact.record("neutral", lesson_ids=[1], session_id=1, task_id=2)
    report = impact.report()
    assert set(report) == IMPACT_KEYS
    assert report["items"]
    assert set(report["items"][0]) == IMPACT_ITEM_KEYS

"""The Daily Recap page shows the anomalies the recap carries."""
from __future__ import annotations

import json
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "ops_dashboard" / "web"


def test_the_page_has_a_place_for_the_anomalies():
    html = (WEB / "boardroom-recap.html").read_text(encoding="utf-8")
    assert 'id="anomalies"' in html
    assert html.index('id="topOfMind"') < html.index('id="anomalies"') < html.index('id="ceos"')


def test_the_script_renders_them_escaped():
    js = (WEB / "boardroom-recap.js").read_text(encoding="utf-8")
    assert "data.anomalies" in js
    assert "escapeHtml(a.message" in js


def test_both_languages_name_the_section():
    for lang in ("en", "es"):
        data = json.loads((WEB / "i18n" / f"boardroom-recap.{lang}.json").read_text(encoding="utf-8"))
        words = data["boardroom-recap"]
        assert words["anomalies_section"].strip()
        assert words["no_anomalies"].strip()

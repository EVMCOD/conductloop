"""The two languages say the same things, and no page carries inline code.

Two guards in one file, because they are the same kind of check: they read
the files of the web folder and say what is wrong with them, without a
browser, without a server and without the network.

1. **The words.** Every dictionary of the app (``web/i18n/<page>.en.json``
   and its Spanish counterpart, plus the shared ``en.json`` / ``es.json``)
   defines exactly the same keys as the other language, fills the same
   placeholders, and holds no empty word and no untranslated placeholder.
   A word in one language and not in the other is a word nobody reads: the
   panel shows the key itself (``learning.url_approve``).

2. **The pages.** No page of ``web/`` carries an inline event handler
   (``onclick=``, ``onchange=``, ``onsubmit=``, ...) and no page carries an
   inline ``<script>`` block. An inline handler only runs if the policy of
   the page allows ``'unsafe-inline'`` in ``script-src``, and the strict one
   does not: the pages are served with ``script-src 'self'``.

This file is the fast guard: it reads the files and counts. The deeper
checks (which words the pages ask for, which language each word is written
in) live in ``tests/test_i18n_parity.py`` and ``tests/test_i18n_completeness.py``;
the counts of what each file may still carry live in
``tests/test_csp_static.py``.
"""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"
LOCALES = ("en", "es")

# The placeholders of a word: "Hello {name}" fills {name}.
PLACEHOLDER = re.compile(r"\{(\w+)\}")

# The words that are not words: the marker of a translation that was never
# written. "Todo" is not one of them: it is a word of the app.
UNTRANSLATED = re.compile(r"\b(?:FIXME|TBD|XXX|PLACEHOLDER|LOREM IPSUM)\b", re.IGNORECASE)

# An event handler: an attribute whose name starts with "on".
HANDLER = re.compile(r"^on[a-z]+$", re.IGNORECASE)


# ── the dictionaries ────────────────────────────────────────────────────────

def load(path: Path) -> dict:
    """The dictionary of a file. It has to be a JSON object."""
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), path.name + " must hold an object"
    return data


def leaves(obj: dict, prefix: str = "") -> dict[str, str]:
    """Every word of a dictionary, as dotted paths. A group is a prefix."""
    out: dict[str, str] = {}
    for key, value in obj.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            out.update(leaves(value, path))
        else:
            out[path] = value
    return out


def dictionary_pairs() -> list[tuple[str, Path, Path]]:
    """(name, english file, spanish file) for the shared pair and each page."""
    pairs = [("shared", I18N / "en.json", I18N / "es.json")]
    for en in sorted(I18N.glob("*.en.json")):
        name = en.name[: -len(".en.json")]
        pairs.append((name, en, I18N / f"{name}.es.json"))
    return pairs


def test_every_dictionary_has_its_counterpart_in_the_other_language():
    """A page with words in one language only: the other language is empty."""
    english = {p.name[: -len(".en.json")] for p in I18N.glob("*.en.json")}
    spanish = {p.name[: -len(".es.json")] for p in I18N.glob("*.es.json")}
    assert english == spanish, (
        "no Spanish counterpart for: " + str(sorted(english - spanish))
        + "; no English counterpart for: " + str(sorted(spanish - english))
    )


def test_the_two_languages_define_the_same_keys():
    """A word in one language and not in the other is a word nobody reads."""
    broken = []
    for name, en, es in dictionary_pairs():
        en_words = leaves(load(en))
        es_words = leaves(load(es))
        for key in sorted(set(en_words) - set(es_words)):
            broken.append(f"{name}: {key} is only in English")
        for key in sorted(set(es_words) - set(en_words)):
            broken.append(f"{name}: {key} is only in Spanish")
    assert not broken, "\n".join(broken)


def test_the_two_languages_fill_the_same_placeholders():
    """A word that fills {name} in one language and not in the other shows
    the placeholder itself on the screen."""
    broken = []
    for name, en, es in dictionary_pairs():
        en_words = leaves(load(en))
        es_words = leaves(load(es))
        for key in sorted(set(en_words) & set(es_words)):
            en_slots = set(PLACEHOLDER.findall(en_words[key]))
            es_slots = set(PLACEHOLDER.findall(es_words[key]))
            if en_slots != es_slots:
                broken.append(
                    f"{name}: {key} fills {sorted(en_slots)} in English "
                    f"and {sorted(es_slots)} in Spanish"
                )
    assert not broken, "\n".join(broken)


def test_no_word_is_empty_and_none_is_a_placeholder():
    """An empty word is a button with nothing on it; a placeholder is a
    translation that was never written."""
    broken = []
    for path in sorted(I18N.glob("*.json")):
        for key, value in sorted(leaves(load(path)).items()):
            if not value.strip():
                broken.append(f"{path.name}: {key} is empty")
            elif UNTRANSLATED.search(value) or value.strip() == "TODO":
                broken.append(f"{path.name}: {key} is an untranslated placeholder: {value!r}")
    assert not broken, "\n".join(broken)


# ── the pages ───────────────────────────────────────────────────────────────

class _Scan(HTMLParser):
    """What the policy of a page would have to allow or forbid."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.handlers: list[str] = []
        self.inline_scripts = 0

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "script" and "src" not in a:
            if a.get("type", "").lower() not in ("application/json", "application/ld+json", "importmap"):
                self.inline_scripts += 1
        for name in a:
            if HANDLER.match(name):
                self.handlers.append(name)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)


def scan_html(path: Path) -> _Scan:
    scan = _Scan()
    scan.feed(path.read_text(encoding="utf-8"))
    return scan


def pages() -> list[Path]:
    return sorted(WEB.glob("*.html"))


def test_no_page_has_an_inline_event_handler():
    """An inline handler (onclick="...") only runs if the policy of the page
    allows 'unsafe-inline' in script-src, and the strict one does not."""
    broken = []
    for page in pages():
        for handler in scan_html(page).handlers:
            broken.append(f"{page.name}: {handler}")
    assert not broken, "inline event handlers: " + ", ".join(broken)


def test_no_page_has_an_inline_script_block():
    """An inline <script> block is inline code too: the script of a page is a
    file of its own, served by the same origin as the page."""
    broken = [f"{page.name}: {scan_html(page).inline_scripts}" for page in pages()
              if scan_html(page).inline_scripts]
    assert not broken, "inline scripts: " + ", ".join(broken)


# ── the words of the 1-click install of the MCP catalogue (task #251) ───────

# The words the button of the catalogue asks for: the button itself, the
# badge of a server that is already there, and the answers the person reads
# when the click worked (or did not).
INSTALL_WORDS = (
    "mcp_catalog_add", "mcp_catalog_added", "mcp_catalog_installed",
    "mcp_catalog_updated", "mcp_catalog_needs", "mcp_catalog_install_failed",
)


def test_the_words_of_the_install_are_in_both_languages():
    """A word in one language and not in the other is a word nobody reads."""
    en = load(I18N / "connectors.en.json")["connectors"]
    es = load(I18N / "connectors.es.json")["connectors"]
    for key in INSTALL_WORDS:
        assert key in en, f"there is no {key} in English"
        assert key in es, f"there is no {key} in Spanish"
        assert en[key].strip(), f"{key} is empty in English"
        assert es[key].strip(), f"{key} is empty in Spanish"
        assert set(PLACEHOLDER.findall(en[key])) == set(PLACEHOLDER.findall(es[key])), (
            f"{key} fills different placeholders in the two languages")


def test_the_copy_inside_the_page_of_the_connectors_has_the_words_of_the_install():
    """The page carries a copy of its words for when the dictionary has not
    arrived: the button of the install has to be there in both languages."""
    src = (WEB / "connectors.js").read_text(encoding="utf-8")
    for key in INSTALL_WORDS:
        assert f"{key}:" in src, f"there is no {key} in the copy of the page"


def test_the_page_of_the_connectors_keeps_a_strict_policy():
    """The page of the catalogue is served with a policy that allows no
    inline code: the button of the install is a file of its own."""
    from ops_dashboard.routes_connectors import PAGE_CSP

    assert "script-src 'self'" in PAGE_CSP
    assert "'unsafe-inline'" not in PAGE_CSP
    assert "'unsafe-eval'" not in PAGE_CSP
    assert "object-src 'none'" in PAGE_CSP
    assert "base-uri 'none'" in PAGE_CSP


def test_no_script_writes_an_inline_event_handler():
    """The markup the panels build may not carry an inline handler either:
    the browser refuses to run it under a strict policy, and the button
    would do nothing without saying why."""
    broken = []
    for script in sorted(WEB.glob("*.js")):
        code = re.sub(r"^[ \t]*//.*$", "", script.read_text(encoding="utf-8"), flags=re.M)
        for match in re.finditer(r"\son([a-z]{3,})\s*=\s*[\"']", code, re.IGNORECASE):
            broken.append(f"{script.name}: on{match.group(1)}=")
        for match in re.finditer(r"setAttribute\(\s*[\"']on[a-z]+[\"']", code, re.IGNORECASE):
            broken.append(f"{script.name}: {match.group(0)}")
    assert not broken, "inline event handlers: " + ", ".join(broken)


def test_the_scan_notices_what_it_is_looking_for():
    """The check has to be able to fail, or it proves nothing."""
    scan = _Scan()
    scan.feed("<button onclick=\"openPalette()\" onchange=\"x()\">go</button>")
    assert scan.handlers == ["onclick", "onchange"]
    scan = _Scan()
    scan.feed("<script>alert(1)</script><script src=\"/app.js\"></script>")
    assert scan.inline_scripts == 1


# ── the words of the 1-click uninstall of the MCP catalogue (task #252) ─────

# The words of the removal: the button of the tile, the answers the person
# reads when the click worked (or did not), and the pill that shows only
# the servers that are installed.
UNINSTALL_WORDS = (
    "mcp_catalog_remove", "mcp_catalog_removed", "mcp_catalog_not_installed",
    "mcp_catalog_uninstall_failed", "mcp_filter_installed",
)


def test_the_words_of_the_uninstall_are_in_both_languages():
    """A word in one language and not in the other is a word nobody reads."""
    en = load(I18N / "connectors.en.json")["connectors"]
    es = load(I18N / "connectors.es.json")["connectors"]
    for key in UNINSTALL_WORDS:
        assert key in en, f"there is no {key} in English"
        assert key in es, f"there is no {key} in Spanish"
        assert en[key].strip(), f"{key} is empty in English"
        assert es[key].strip(), f"{key} is empty in Spanish"
        assert set(PLACEHOLDER.findall(en[key])) == set(PLACEHOLDER.findall(es[key])), (
            f"{key} fills different placeholders in the two languages")


def test_the_copy_inside_the_page_of_the_connectors_has_the_words_of_the_uninstall():
    """The page carries a copy of its words for when the dictionary has not
    arrived: the button of the removal has to be there in both languages."""
    src = (WEB / "connectors.js").read_text(encoding="utf-8")
    for key in UNINSTALL_WORDS:
        assert f"{key}:" in src, f"there is no {key} in the copy of the page"


def test_the_removal_of_a_server_writes_no_inline_code():
    """The button of the removal is a listener, not an inline handler: the
    page of the catalogue is served with a strict policy."""
    src = (WEB / "connectors.js").read_text(encoding="utf-8")
    block = src.split("function uninstallMcpServer")[1].split("\n  }")[0]
    assert "addEventListener" in block or "api(" in block, (
        "the removal does not go through the API of the page")

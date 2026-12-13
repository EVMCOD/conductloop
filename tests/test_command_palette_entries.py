"""The command palette (⌘K / Ctrl+K) knows the working views of the app.

The palette is one door to everything, but a door that only opens the pages
whose names the person happens to remember is half a door. The six views
where the work of the day happens — the sessions and the handover they
leave, the jobs and the morning summary, the learning, the mini-CRM of the
leads, the twenty business workflows and the smart browser — have to be
there, with the words of both languages, so that typing "presupuesto" or
"budget", "handover" or "traspaso", "navegador" or "browser" opens the
right page straight away.

What is checked here:

* the six views are registered in the palette (web/app-nav.js), each one
  with a label and a line that say what it is;
* the aliases of every view work in the two languages: the search of the
  palette — the one of web/app-nav.js, replicated here — finds the right
  view for every word a person would type, in English and in Spanish;
* the dictionary of the palette holds the same words in the two languages
  (web/i18n/en.json and web/i18n/es.json), and every word the palette
  uses is written in both;
* the palette writes no inline code: no inline script, no inline style
  and no inline handler, so the strict policy of the server has nothing
  to allow.

These checks read the source: they run in CI without a browser.

    pytest tests/test_command_palette_entries.py -q
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "ops_dashboard" / "web"
NAV = (WEB / "app-nav.js").read_text(encoding="utf-8")

LOCALES = ("en", "es")


def _pairs(*items):
    """A dictionary written as pairs, so the file stays easy to read."""
    return dict(items)


# The six views where the work of the day happens. Each one: the page it
# opens and the word of the dictionary that names it in the palette.
CORE_VIEWS = _pairs(
    ("/sessions", "command_palette.view_sessions"),
    ("/jobs", "command_palette.view_jobs"),
    ("/learning", "command_palette.view_learning"),
    ("/leads", "command_palette.view_leads"),
    ("/workflows", "command_palette.view_workflows"),
    ("/browser", "command_palette.view_browser"),
)

# The words a person types to reach each view, in the two languages. The
# first view that matches is the one the palette opens: these words must
# find the right door and no other door before it.
CORE_ALIASES = _pairs(
    ("/sessions", ("sessions", "session", "handover", "traspaso")),
    ("/jobs", ("jobs", "job", "morning", "summary", "resumen", "budget", "presupuesto")),
    ("/learning", ("learning", "aprendizaje", "formacion")),
    ("/leads", ("leads", "lead", "crm", "clientes", "contactos")),
    ("/workflows", ("workflows", "workflow", "business", "flujos", "negocio")),
    ("/browser", ("browser", "web", "navegador")),
)

# The words that have to open one door and one door only.
QUERIES = (
    ("sessions", "/sessions"),
    ("handover", "/sessions"),
    ("traspaso", "/sessions"),
    ("jobs", "/jobs"),
    ("morning", "/jobs"),
    ("summary", "/jobs"),
    ("resumen", "/jobs"),
    ("budget", "/jobs"),
    ("presupuesto", "/jobs"),
    ("learning", "/learning"),
    ("aprendizaje", "/learning"),
    ("leads", "/leads"),
    ("crm", "/leads"),
    ("clientes", "/leads"),
    ("workflows", "/workflows"),
    ("flujos", "/workflows"),
    ("browser", "/browser"),
    ("navegador", "/browser"),
)

# The name of each of the six views, in the two languages.
LABELS = _pairs(
    ("en", _pairs(
        ("/sessions", "Sessions & Handover"),
        ("/jobs", "Jobs & Morning Summary"),
        ("/learning", "Self-Measured Learning"),
        ("/leads", "Mini-CRM & Leads"),
        ("/workflows", "20 Business Workflows"),
        ("/browser", "Smart Browser"),
    )),
    ("es", _pairs(
        ("/sessions", "Sesiones y traspaso"),
        ("/jobs", "Trabajos y resumen de la mañana"),
        ("/learning", "Aprendizaje medido"),
        ("/leads", "Mini-CRM y leads"),
        ("/workflows", "20 flujos de negocio"),
        ("/browser", "Navegador inteligente"),
    )),
)


# ── helpers ────────────────────────────────────────────────────────────────

def _commands() -> list[dict[str, str]]:
    """The commands of the palette, as they are written in the source."""
    block = NAV.split("var CMDK_COMMANDS = [")[1].split("];")[0]
    out = []
    for line in block.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        item = dict(re.findall(r"(\w+):\s*'([^']*)'", line))
        assert item, line
        out.append(item)
    return out


def _dictionary(lang: str) -> dict:
    return json.loads((WEB / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))


def _fold(text: str) -> str:
    """The fold of web/app-nav.js: lower case, without the accents."""
    s = str(text or "").lower()
    return "".join(c for c in unicodedata.normalize("NFD", s)
                   if not unicodedata.combining(c))


def _words_of(command: dict[str, str], lang: str) -> str:
    """What the search of the palette matches for one command.

    It is the same string web/app-nav.js builds: the label of the
    dictionary, the aliases of the command, the English label and the line
    under it — all folded.
    """
    words = _dictionary(lang)["command_palette"]
    label = words[command["key"].split(".")[-1]]
    desc = words[command["desc"].split(".")[-1]]
    return _fold(label + " " + command.get("words", "") + " "
                 + command.get("label", "") + " " + desc)


def _first_match(query: str, lang: str) -> str:
    """The page the palette opens for a word: the first command that matches."""
    q = _fold(query.strip())
    for command in _commands():
        if q in _words_of(command, lang):
            return command.get("href", "")
    return ""


# ── the six views ──────────────────────────────────────────────────────────

def test_the_six_working_views_are_registered_in_the_palette():
    """Each of them is a command of the palette, with its own word."""
    commands = _pairs(*[(c.get("href"), c) for c in _commands()])
    for path, key in sorted(CORE_VIEWS.items()):
        command = commands.get(path)
        assert command, path + " is not in the command palette"
        assert command.get("key") == key, path
        assert command.get("group") == "views", path
        assert command.get("label"), path
        assert command.get("desc"), path
        assert command.get("descText"), path
        assert command.get("icon"), path


def test_the_six_views_are_the_ones_the_product_names():
    """Sessions & Handover, Jobs & Morning Summary, Self-Measured Learning,
    Mini-CRM & Leads, 20 Business Workflows and Smart Browser."""
    for lang, expected in sorted(LABELS.items()):
        words = _dictionary(lang)["command_palette"]
        for path, label in sorted(expected.items()):
            key = CORE_VIEWS[path].split(".")[-1]
            assert words.get(key) == label, f"{lang}: {path}"


def test_the_pages_the_six_views_open_exist():
    """A door that opens nothing is a door nobody uses."""
    pages = set(p.stem for p in WEB.glob("*.html"))
    for path in CORE_VIEWS:
        assert path.strip("/") in pages, path


def test_the_icons_of_the_six_views_are_in_the_sprite():
    sprite = set(re.findall(r"^\s*\['([a-z]+)', '<", NAV, re.M))
    commands = _pairs(*[(c.get("href"), c) for c in _commands()])
    for path in CORE_VIEWS:
        icon = commands[path].get("icon")
        assert icon in sprite, f"{path}: {icon}"


# ── the words of the two languages ─────────────────────────────────────────

def test_the_aliases_of_every_view_find_that_view():
    """The words of a view are part of what the search matches."""
    commands = _pairs(*[(c.get("href"), c) for c in _commands()])
    for path, aliases in sorted(CORE_ALIASES.items()):
        words = _words_of(commands[path], "en")
        for alias in aliases:
            assert _fold(alias) in words, f"{path}: {alias}"


def test_a_word_finds_the_right_view_in_both_languages():
    """Typing "presupuesto" or "budget" opens the jobs; "navegador" or
    "browser" opens the browser — in English and in Spanish."""
    for lang in LOCALES:
        for query, path in QUERIES:
            found = _first_match(query, lang)
            assert found == path, f"{lang}: '{query}' opens {found or 'nothing'}, not {path}"


def test_the_words_of_the_palette_are_written_in_both_languages():
    """The same keys on both sides, and no empty word."""
    en = _dictionary("en").get("command_palette")
    es = _dictionary("es").get("command_palette")
    assert en and es, "the palette needs its words in both languages"
    assert set(en) == set(es), "the same keys in both languages"
    for lang, words in (("en", en), ("es", es)):
        for key, value in words.items():
            assert isinstance(value, str) and value.strip(), f"{lang}: {key}"


def test_every_word_the_palette_uses_is_in_the_dictionary():
    """A word that is not in the dictionary is shown as the key itself."""
    used = set(re.findall(r"command_palette\.([a-z_0-9]+)", NAV))
    assert len(used) > 15
    for lang in LOCALES:
        words = _dictionary(lang)["command_palette"]
        for key in sorted(used):
            assert key in words, f"{lang}: command_palette.{key}"


def test_the_line_of_every_view_is_a_translation():
    """The Spanish line is a translation, not the English one copied."""
    en = _dictionary("en")["command_palette"]
    es = _dictionary("es")["command_palette"]
    for path, key in sorted(CORE_VIEWS.items()):
        name = key.split(".")[-1]
        assert en[name] != es[name], f"{path}: {name} is the same word in both languages"
        desc = "desc_" + name.split("_", 1)[1]
        assert en[desc] != es[desc], f"{path}: {desc} is the same word in both languages"


# ── the CSP ────────────────────────────────────────────────────────────────

def test_the_palette_writes_no_inline_code():
    """No inline script, no inline style, no inline handler: the palette is
    built with classes and addEventListener, so the strict policy of the
    server has nothing to allow."""
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", NAV, re.I)
    assert not re.search(r"\son[a-z]+\s*=\s*[\"']", NAV, re.I)
    assert not re.search(r"\sstyle\s*=\s*[\"']", NAV, re.I)
    assert not re.search(r"setAttribute\(\s*['\"](?:style|on[a-z]+)['\"]", NAV, re.I)
    assert not re.search(r"\beval\s*\(|\bnew\s+Function\b|document\.write", NAV)


def test_the_dictionary_files_are_valid_json():
    """The words of the palette are read from the disk: a broken file is a
    palette that speaks no language."""
    for lang in LOCALES:
        payload = (WEB / "i18n" / f"{lang}.json").read_text(encoding="utf-8")
        assert json.loads(payload)


def test_the_english_of_the_source_is_the_english_of_the_dictionary():
    """The label of a command is written in the code too, for the moment
    before the dictionary arrives: the two must say the same thing."""
    en = _dictionary("en")["command_palette"]
    for command in _commands():
        label = command["key"].split(".")[-1]
        desc = command["desc"].split(".")[-1]
        assert en[label] == command["label"], label
        assert en[desc] == command["descText"], desc

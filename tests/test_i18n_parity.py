"""English and Spanish say the same things, each in its own language.

Every page takes its words from a dictionary: the shared one
(``web/i18n/<locale>.json``) and, for the pages with a vocabulary of their
own, a dictionary of their own (``web/i18n/<page>.<locale>.json``). The
browser merges them and then translates every element marked with
``data-i18n`` (its text), ``data-i18n-ph`` (its placeholder),
``data-i18n-title`` (its tooltip) or ``data-i18n-label`` (its accessible
name).

Four things can go wrong, and every one of them is seen on the screen:

1. A word is written in one language and not in the other: the person who
   chose the other language reads the key itself (``skills.dismiss_failed``).
2. A page asks for a word that nobody wrote: the translator falls back to
   the key and the panel shows ``learning.url_approve`` instead of a label.
3. A word is empty: the button shows nothing at all.
4. A word is written in the wrong language: the English panel speaks
   Spanish, or the other way round.

What is checked here:

* every dictionary has its counterpart in the other language, and both are
  valid JSON objects;
* the two languages define exactly the same keys, and fill the same
  placeholders;
* no word is empty;
* every key the pages ask for exists in both languages;
* the English dictionaries hold English and the Spanish ones hold Spanish.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"
LOCALES = ("en", "es")

# A word marked in a page for the translator: data-i18n="key" (its text),
# data-i18n-ph="key" (its placeholder), data-i18n-title="key" (its tooltip)
# and data-i18n-label="key" (its accessible name). The attribute
# data-i18n-pages is not one of them: it says which dictionaries the page
# asks for, not which word to write.
MARKED = re.compile(r"""data-i18n(?!-pages\b)(?:-[a-z]+)?\s*=\s*["']([^"']*)["']""")

# The dictionaries a page asks for: data-i18n-pages="chat learning".
PAGES_ATTR = re.compile(r"""data-i18n-pages\s*=\s*["']([^"']+)["']""")

# The placeholders of a word: "Hello {name}" fills {name}.
PLACEHOLDER = re.compile(r"\{(\w+)\}")

# Words that exist only in Spanish. An English label that holds one of them
# is Spanish text that was never translated: the person who chose English
# reads Spanish. The list is made of words the app never uses in English.
SPANISH_WORDS = (
    "aprobar", "apruebas", "asignar", "autonomía", "avanzado", "bloqueado",
    "buscando", "cambios", "cancelar", "cargando", "carpeta", "coincidan",
    "configurar", "copiarán", "creado", "descarga", "descartada", "descartar",
    "decisiones", "defecto", "dirección", "documentos", "edad", "entradas",
    "esperando", "ejecutan", "ejecutarán", "filtrar", "ficheros", "guardar",
    "guardado", "habilitadas", "hoy", "importada", "importar", "inactivo",
    "libre", "madurez", "menciones", "nunca", "nota", "origen", "prioridad",
    "proyecto", "proyectos", "recientes", "recomendaciones", "resetear",
    "resumen", "revisar", "ruta", "trabajando", "valores", "vista",
)

# The Spanish that only shows up inside a phrase (the words around it are
# ordinary English ones).
SPANISH_PHRASES = (
    "en pausa", "no hay", "con ceo", "nota libre", "se descarga", "se valida",
    "se copian", "nunca se", "sin asignar", "por defecto", "de madurez",
    "hasta que apruebas", "una fila por", "de un vistazo", "una carpeta",
)

# Words that exist only in English. A Spanish label that holds one of them
# is English text that was never translated.
ENGLISH_WORDS = (
    "Cancel", "Delete", "Download", "Export", "Import", "Loading", "Overview",
    "Password", "Preview", "Refresh", "Retry", "Save", "Search", "Settings",
    "Submit", "Unknown", "Upload", "Username",
)

# The names of products and services are the same in every language. They
# are left out before a label is read, so that "Search Console" is not
# taken for an untranslated "Search".
PRODUCT_NAMES = (
    "ConductLoop", "Anthropic", "Claude", "OpenAI", "MiniMax", "Ollama",
    "Whisper", "GitHub", "Sentry", "Google Analytics", "Search Console",
    "Slack", "Discord", "Notion", "Telegram", "Vercel", "OpenRouter",
    "agentskills.io", "MCP", "LLM", "API", "JSON", "URL", "CSV", "AUC",
)

SPANISH_WORD_RE = re.compile(r"\b(?:" + "|".join(SPANISH_WORDS) + r")\b", re.IGNORECASE)
SPANISH_PHRASE_RE = re.compile("|".join(re.escape(p) for p in SPANISH_PHRASES), re.IGNORECASE)
ENGLISH_WORD_RE = re.compile(r"\b(?:" + "|".join(ENGLISH_WORDS) + r")\b", re.IGNORECASE)


# ── helpers ────────────────────────────────────────────────────────────────

def load(path: Path) -> dict:
    """The dictionary of a file. It has to be a JSON object."""
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), path.name + " must hold an object"
    return data


def shape(obj: dict, prefix: str = "") -> dict[str, str]:
    """Every node of a dictionary: the groups and the words, as dotted paths."""
    out: dict[str, str] = {}
    for key, value in obj.items():
        path = prefix + key
        if isinstance(value, dict):
            out[path] = "group"
            out.update(shape(value, path + "."))
        elif isinstance(value, str):
            out[path] = "text"
        else:
            out[path] = "other"
    return out


def words(obj: dict, prefix: str = "") -> dict[str, str]:
    """Every leaf of a dictionary, as dotted paths."""
    out: dict[str, str] = {}
    for key, value in obj.items():
        path = prefix + key
        if isinstance(value, dict):
            out.update(words(value, path + "."))
        elif isinstance(value, str):
            out[path] = value
    return out


def dictionary_pairs() -> list[tuple[str, Path, Path]]:
    """(name, english file, spanish file) for the shared pair and each page."""
    pairs = [("shared", I18N / "en.json", I18N / "es.json")]
    for en in sorted(I18N.glob("*.en.json")):
        name = en.name[: -len(".en.json")]
        pairs.append((name, en, I18N / (name + ".es.json")))
    return pairs


def deep_merge(base: dict, extra: dict) -> dict:
    """The dictionary of a page: the shared words plus the page's own."""
    out = dict(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def merged(locale: str, dictionaries: list[str]) -> dict:
    """The words the browser has on a page, in one language."""
    out: dict = {}
    sources = [I18N / (locale + ".json")]
    sources += [I18N / (page + "." + locale + ".json") for page in dictionaries]
    for source in sources:
        if source.exists():
            out = deep_merge(out, load(source))
    return out


def resolves(dictionary: dict, key: str) -> bool:
    """Whether a key is in the dictionary, the way the translator looks it up."""
    if not key:
        return False
    if key in dictionary and not isinstance(dictionary[key], dict):
        return True
    current = dictionary
    for part in key.split("."):
        if not isinstance(current, dict) or part not in current:
            return False
        current = current[part]
    return not isinstance(current, dict)


def page_dictionaries(source: str) -> list[str]:
    """The dictionaries a page asks for (data-i18n-pages="chat notes")."""
    found: list[str] = []
    for value in PAGES_ATTR.findall(source):
        for name in value.split():
            if name not in found:
                found.append(name)
    return found


def pages() -> list[Path]:
    """The pages of the app, in a fixed order."""
    return sorted(WEB.glob("*.html"))


def marked_keys(source: str) -> list[str]:
    """The words a page asks the translator for."""
    return sorted({key for key in MARKED.findall(source) if key})


def strip_products(text: str) -> str:
    """A label without the names of products: they are the same everywhere."""
    for name in PRODUCT_NAMES:
        text = text.replace(name, " ")
    return text


def spanish_marker(text: str) -> str:
    """The Spanish word of a label, or an empty string when there is none."""
    match = SPANISH_WORD_RE.search(text) or SPANISH_PHRASE_RE.search(text)
    return match.group(0) if match else ""


def english_marker(text: str) -> str:
    """The English word of a label, or an empty string when there is none."""
    match = ENGLISH_WORD_RE.search(text)
    return match.group(0) if match else ""


# ── 1. every dictionary has its counterpart ─────────────────────────────────

def test_every_dictionary_has_a_counterpart_in_the_other_language():
    """A page with words in one language only: the other language is empty."""
    english = {p.name[: -len(".en.json")] for p in I18N.glob("*.en.json")}
    spanish = {p.name[: -len(".es.json")] for p in I18N.glob("*.es.json")}
    without_spanish = sorted(name + ".es.json" for name in english - spanish)
    without_english = sorted(name + ".en.json" for name in spanish - english)
    assert not without_spanish, "no Spanish counterpart for: " + str(without_spanish)
    assert not without_english, "no English counterpart for: " + str(without_english)


def test_every_dictionary_is_a_json_object():
    """A file that does not parse is a file nobody can translate."""
    broken = []
    for path in sorted(I18N.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            broken.append(path.name + " is not valid JSON: " + str(exc))
            continue
        if not isinstance(data, dict):
            broken.append(path.name + " must hold an object, not " + type(data).__name__)
    assert not broken, "\n".join(broken)


def test_no_dictionary_writes_the_same_key_twice():
    """The last one wins, silently: the other one is lost."""
    broken = []
    for path in sorted(I18N.glob("*.json")):
        duplicates: list[str] = []

        def hook(pairs, found=duplicates):
            seen = set()
            for key, _ in pairs:
                if key in seen:
                    found.append(key)
                seen.add(key)
            return dict(pairs)

        json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=hook)
        if duplicates:
            broken.append(path.name + " writes " + str(sorted(set(duplicates))) + " twice")
    assert not broken, "\n".join(broken)


# ── 2. the two languages define the same words ─────────────────────────────

def test_the_two_languages_define_the_same_keys():
    """A word in one language and not in the other is a word nobody reads."""
    broken = []
    for name, en, es in dictionary_pairs():
        en_shape = shape(load(en))
        es_shape = shape(load(es))
        for path in sorted(set(en_shape) | set(es_shape)):
            if en_shape.get(path) != es_shape.get(path):
                broken.append(
                    name + ": " + path + " is " + str(en_shape.get(path, "missing"))
                    + " in English and " + str(es_shape.get(path, "missing")) + " in Spanish"
                )
    assert not broken, "\n".join(broken)


def test_no_word_is_empty():
    """An empty word is a button with nothing on it."""
    broken = []
    for path in sorted(I18N.glob("*.json")):
        for key, value in sorted(words(load(path)).items()):
            if not value.strip():
                broken.append(path.name + ": " + key + " is empty")
    assert not broken, "\n".join(broken)


def test_the_two_languages_fill_the_same_placeholders():
    """A word that fills {name} in one language and not in the other shows
    the placeholder itself on the screen."""
    broken = []
    for name, en, es in dictionary_pairs():
        en_words = words(load(en))
        es_words = words(load(es))
        for key in sorted(set(en_words) & set(es_words)):
            en_slots = set(PLACEHOLDER.findall(en_words[key]))
            es_slots = set(PLACEHOLDER.findall(es_words[key]))
            if en_slots != es_slots:
                broken.append(
                    name + ": " + key + " fills " + str(sorted(en_slots))
                    + " in English and " + str(sorted(es_slots)) + " in Spanish"
                )
    assert not broken, "\n".join(broken)


# ── 3. every word the pages ask for is written in both languages ───────────

def test_every_key_the_pages_ask_for_exists_in_both_languages():
    """A word that is not in the dictionary is shown as the key itself."""
    broken = []
    for page in pages():
        source = page.read_text(encoding="utf-8")
        keys = marked_keys(source)
        if not keys:
            continue
        dictionaries = page_dictionaries(source)
        for locale in LOCALES:
            dictionary = merged(locale, dictionaries)
            for key in keys:
                if not resolves(dictionary, key):
                    broken.append(page.name + ": " + key + " is not in the " + locale + " dictionary")
    assert not broken, "\n".join(broken)


def test_every_page_asks_for_dictionaries_that_exist():
    """A page that asks for a dictionary nobody wrote shows the keys."""
    broken = []
    for page in pages():
        for name in page_dictionaries(page.read_text(encoding="utf-8")):
            for locale in LOCALES:
                if not (I18N / (name + "." + locale + ".json")).exists():
                    broken.append(page.name + " asks for " + name + "." + locale + ".json")
    assert not broken, "\n".join(broken)


def test_every_dictionary_of_a_page_is_used_by_a_page():
    """A dictionary nobody asks for is a dictionary nobody reads."""
    used: set[str] = set()
    for page in pages():
        used.update(page_dictionaries(page.read_text(encoding="utf-8")))
    declared = {p.name[: -len(".en.json")] for p in I18N.glob("*.en.json")}
    assert declared <= used, "no page asks for: " + str(sorted(declared - used))


# ── 4. every word is written in the language of its dictionary ─────────────

def test_the_english_dictionaries_are_english():
    """A Spanish word in an English label: the panel speaks Spanish."""
    broken = []
    for path in [I18N / "en.json"] + sorted(I18N.glob("*.en.json")):
        for key, value in sorted(words(load(path)).items()):
            marker = spanish_marker(strip_products(value))
            if marker:
                broken.append(path.name + ": " + key + " holds " + repr(marker) + ": " + repr(value))
    assert not broken, "\n".join(broken)


def test_the_spanish_dictionaries_are_spanish():
    """An English word in a Spanish label: the panel speaks English."""
    broken = []
    for path in [I18N / "es.json"] + sorted(I18N.glob("*.es.json")):
        for key, value in sorted(words(load(path)).items()):
            marker = english_marker(strip_products(value))
            if marker:
                broken.append(path.name + ": " + key + " holds " + repr(marker) + ": " + repr(value))
    assert not broken, "\n".join(broken)


def test_the_language_check_notices_a_word_in_the_wrong_language():
    """The check has to be able to fail, or it proves nothing."""
    assert spanish_marker("Guardar cambios")
    assert spanish_marker("cargando...")
    assert spanish_marker("No hay CEOs que coincidan.")
    assert not spanish_marker("Save changes")
    assert not spanish_marker("loading...")
    assert english_marker("Save changes")
    assert not english_marker("Guardar cambios")
    assert not english_marker("cargando...")

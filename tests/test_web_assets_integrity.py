"""Every asset a page asks for exists, and every dictionary is valid JSON.

A page can ask for a script or a stylesheet that nobody wrote (the file was
renamed and the page was not): the browser answers 404, the page loads
without its logic or its styles and the console shows the error. Nothing on
the screen says the page is broken. The same happens with a dictionary of
the i18n folder that is not valid JSON: the browser cannot read it and every
word of that page is shown as its own key.

What is checked here: every local ``<script src>`` and
``<link rel=stylesheet href>`` of every page of ``ops_dashboard/web`` points
to a file that exists inside the web directory (a reference to another origin
or an inline ``data:`` payload is left alone: the browser does not ask this
server for it), and every dictionary of ``ops_dashboard/web/i18n`` is valid
UTF-8, is a JSON object, does not write the same key twice and is formatted
like the others. Only the standard library is used (``html.parser``), so the
check runs everywhere, with or without node.
"""
from __future__ import annotations

import json
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

# References the browser does not fetch from this server: another origin
# (http:, https:, //), an inline payload (data:, blob:) or a fragment (#).
FOREIGN = ("http:", "https:", "//", "data:", "blob:", "mailto:", "tel:", "javascript:", "#")


class _Assets(HTMLParser):
    """The scripts and the stylesheets a page asks the browser to load."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.assets: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        source = attributes.get("src")
        href = attributes.get("href")
        rel = (attributes.get("rel") or "").lower().split()
        if tag == "script" and source:
            self.assets.append(("script", source))
        elif tag == "link" and href and "stylesheet" in rel:
            self.assets.append(("stylesheet", href))


def _assets_of(page: Path) -> list[tuple[str, str]]:
    """The assets a page asks for, as (kind, reference) pairs."""
    parser = _Assets()
    parser.feed(page.read_text(encoding="utf-8"))
    parser.close()
    return parser.assets


def _target(reference: str, base: Path) -> Path | None:
    """The file a reference points to, or None when it is not a local file.

    An absolute reference ("/app.js", "/static/app.js") is read from the web
    directory; a relative one ("app.js") from the folder of the page that
    holds it. The static prefix is dropped: the server answers those files
    without it.
    """
    if reference.startswith(FOREIGN):
        return None
    path = urlsplit(reference).path
    if not path:
        return None
    parts = Path(path.lstrip("/")).parts
    if parts[:1] == ("static",):
        parts = parts[1:]
    if path.startswith("/"):
        return WEB.joinpath(*parts)
    return base.joinpath(*parts)


def _dictionaries() -> list[Path]:
    """The dictionaries of the app, in a fixed order."""
    return sorted(I18N.glob("*.json"))


def _duplicates(path: Path) -> list[str]:
    """The keys a dictionary writes more than once (the last one wins)."""
    found: list[str] = []

    def hook(pairs, seen=found):
        written: set[str] = set()
        for key, _ in pairs:
            if key in written:
                seen.append(key)
            written.add(key)
        return dict(pairs)

    json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=hook)
    return sorted(set(found))


def test_every_asset_a_page_asks_for_exists():
    """A page that asks for a file nobody wrote loads without it."""
    broken: list[str] = []
    for page in sorted(WEB.glob("*.html")):
        for kind, reference in _assets_of(page):
            target = _target(reference, page.parent)
            if target is None:
                continue
            if not target.resolve().is_relative_to(WEB.resolve()):
                broken.append(f"{page.name}: {kind} {reference} points outside the web directory")
            elif not target.is_file():
                broken.append(f"{page.name}: {kind} {reference} does not exist")
    assert not broken, "page points to a file that does not exist:\n  " + "\n  ".join(broken)


def test_the_scan_finds_the_assets_of_the_pages():
    """A parser that finds nothing would make the check above meaningless."""
    pages = sorted(WEB.glob("*.html"))
    assert len(pages) >= 20
    found = sum(len(_assets_of(page)) for page in pages)
    assert found >= 100, f"the scan found only {found} assets: the parser is broken"


def test_every_dictionary_is_valid_utf8_json():
    """A dictionary the browser cannot read shows its keys on the screen."""
    broken: list[str] = []
    for path in _dictionaries():
        raw = path.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            broken.append(f"{path.name} starts with a byte order mark")
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            broken.append(f"{path.name} is not UTF-8: {exc}")
            continue
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            broken.append(f"{path.name} is not valid JSON: {exc}")
            continue
        if not isinstance(data, dict):
            broken.append(f"{path.name} holds a {type(data).__name__}, not an object")
        if _duplicates(path):
            broken.append(f"{path.name} writes {_duplicates(path)} twice")
        if b"\r" in raw or b"\t" in raw:
            broken.append(f"{path.name} has carriage returns or tab characters")
        if not raw.endswith(b"\n") or raw.endswith(b"\n\n"):
            broken.append(f"{path.name} does not end with a single newline")
    assert not broken, "dictionary the browser cannot read:\n  " + "\n  ".join(broken)


def test_the_check_notices_what_it_is_for(tmp_path):
    """The check has to be able to fail, or it proves nothing."""
    page = tmp_path / "page.html"
    page.write_text(
        '<html><head><link rel="stylesheet" href="/missing.css"></head>'
        '<body><script src="also-missing.js"></script></body></html>',
        encoding="utf-8",
    )
    assets = _assets_of(page)
    assert [kind for kind, _ in assets] == ["stylesheet", "script"]
    assert all(_target(reference, page.parent) is not None for _, reference in assets)
    assert not any(_target(reference, page.parent).is_file() for _, reference in assets)

    broken = tmp_path / "broken.json"
    broken.write_text(json.dumps(dict(a="one"))[:-1] + ', "a": "two"}', encoding="utf-8")
    assert _duplicates(broken) == ["a"]

    good = tmp_path / "good.json"
    good.write_text(json.dumps(dict(a="one", b=dict(c="two"))), encoding="utf-8")
    assert _duplicates(good) == []

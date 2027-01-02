"""Privacy guard: the sources carry no local path and no real key prefix.

A commit that carries the home directory of the person who wrote it
(``/Users/<somebody>/…``) or a key that works on a real account
(``sk-ant-api03-…``) leaks into the repository, into the packages built from
it and into a history that cannot be deleted. Neither is ever needed: a path
is read from the environment and a key from the keyring.

What is checked here: every source file of the repository — the app
(``ops_dashboard/``), its tests, the docs, the scripts, the desktop shell,
the evals and the files at the root, in every text format they use — is read
and looked for (the files that are committed and the ones that are not, so a
leak is caught before it becomes a commit)

* the three key prefixes that work on a real account: an Anthropic key, a
  GitHub token and an AWS access key id;
* a macOS home directory whose name is not one of the generic placeholders
  (``/Users/alex``, ``/Users/user``, …).

The sample data of ``tests/fixtures/`` is left alone: those files are tokens
and skills written on purpose, not code. This file is left alone too: it
names the prefixes on purpose, so every fake key of the other tests is
written in two pieces and the guard never flags its own fixtures.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SELF = Path(__file__).resolve()

ROOTS = ("ops_dashboard", "tests", "docs", "scripts", "desktop", "desktop-demo", "evals",
         "plugins", "bin")
SUFFIXES = frozenset((".py", ".js", ".html", ".css", ".json", ".md", ".sh", ".ps1", ".spec",
                      ".toml", ".yml", ".yaml", ".rs", ".txt", ".ini"))
SKIP_DIRS = frozenset(("__pycache__", ".git", ".mypy_cache", ".node_modules", ".pytest_cache",
                        ".ruff_cache", ".venv", "build", "dist", "node_modules", "target", "gen"))
SKIP_TREES = ("tests/fixtures",)

# The key prefixes, in two pieces, so that this file does not carry them.
ANTHROPIC_PREFIX = "sk-ant" + "-api03-"
SECRET_PATTERNS = (
    ("an Anthropic key", re.compile(re.escape(ANTHROPIC_PREFIX))),
    ("a GitHub token", re.compile(r"ghp_[A-Za-z0-9]{36}")),
    ("an AWS access key id", re.compile(r"AKIA[0-9A-Z]{16}")),
)

# A macOS home directory: the name of the person is part of the path. The
# name always holds a letter or a digit, so the placeholders of the
# documentation ("/Users/<name>/…", "C:/Users/…") are not a leak.
HOME_PATH = re.compile(r"(?<![A-Za-z0-9])/Users/([A-Za-z0-9._-]*[A-Za-z0-9][A-Za-z0-9._-]*)")

# The names a text may use: they are placeholders, not people.
GENERIC_NAMES = frozenset(("alex", "alice", "bob", "dev", "example", "me",
                            "name", "test", "user", "you"))


def _sources() -> list[Path]:
    """Every source file the guard reads, in a fixed order."""
    found: list[Path] = [path for path in ROOT.iterdir()
                         if path.is_file() and path.suffix in SUFFIXES]
    for name in ROOTS:
        base = ROOT / name
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            if not path.is_file() or path.suffix not in SUFFIXES:
                continue
            relative = path.relative_to(ROOT)
            if any(part in SKIP_DIRS for part in relative.parts):
                continue
            if relative.as_posix().startswith(SKIP_TREES):
                continue
            try:
                if path.resolve() == SELF:
                    continue
            except OSError:
                pass
            found.append(path)
    return sorted(found)


def _secrets_in(text: str) -> list[str]:
    """The key prefixes a text carries."""
    return [what for what, pattern in SECRET_PATTERNS if pattern.search(text)]


def _home_names_in(text: str) -> list[str]:
    """The home directories of a text, when the name is not a placeholder."""
    return [name for name in HOME_PATH.findall(text) if name.lower() not in GENERIC_NAMES]


def _lines(path: Path) -> list[tuple[int, str]]:
    """The lines of a file, when it can be read as text."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    return list(enumerate(text.splitlines(), 1))


def test_no_source_carries_a_real_key_prefix():
    """A key that works on a real account must never reach the repository."""
    found: list[str] = []
    for path in _sources():
        for number, line in _lines(path):
            for what in _secrets_in(line):
                found.append(f"{path.relative_to(ROOT)}:{number}: {what}")
    assert not found, "a key prefix is in the sources:\n  " + "\n  ".join(found)


def test_no_source_carries_a_local_home_path():
    """A path with the name of a person must never reach the repository."""
    found: list[str] = []
    for path in _sources():
        for number, line in _lines(path):
            for name in _home_names_in(line):
                found.append(f"{path.relative_to(ROOT)}:{number}: home path of {name!r}")
    assert not found, "a local home path is in the sources:\n  " + "\n  ".join(found)


def test_the_guard_notices_what_it_is_for(tmp_path):
    """A guard that cannot fail proves nothing."""
    key = "sk-ant" + "-api03-" + "A" * 24
    token = "ghp_" + "b" * 36
    aws = "AKIA" + "ABCDEFGHIJKLMNOP"
    sample = tmp_path / "sample.py"
    sample.write_text(
        f'KEY = "{key}"\nTOKEN = "{token}"\nAWS = "{aws}"\nPATH = "/Users/somebody/repo"\n',
        encoding="utf-8",
    )
    text = sample.read_text(encoding="utf-8")
    assert _secrets_in(text) == ["an Anthropic key", "a GitHub token", "an AWS access key id"]
    assert _home_names_in(text) == ["somebody"]
    # A placeholder is not a leak, and a clean file has nothing to report.
    assert _home_names_in('path = "/Users/alex/repo"') == []
    assert _secrets_in('path = "/Users/alex/repo"') == []

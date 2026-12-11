"""The paths of the product are the same on every platform.

The vault, the skills and the notes of the agent are addressed with "/",
the way the vault itself writes them: a note of a project is
"projects/alex/architecture.md" on macOS and on Windows alike. Windows
writes "projects\\alex\\architecture.md" when a path is built with ``str()``,
and that string is not the path of the vault: it does not match the links of
the notes, the names of the projects or the rows of the database.

These tests are the proof, and they run on every platform: the Windows form
of a path is checked with ``PureWindowsPath``, so the rule is proved here
without waiting for a Windows machine.
"""
from __future__ import annotations

import re
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest

from ops_dashboard import relpaths

ROOT = Path(__file__).resolve().parent.parent
PRODUCT = ROOT / "ops_dashboard"


# ── the rule itself ────────────────────────────────────────────────────────

def test_a_windows_path_of_the_vault_is_the_same_string():
    """The path of a note of the vault, written the way Windows writes it."""
    win_root = PureWindowsPath("C:/vault")
    win_note = PureWindowsPath("C:/vault/projects/alex/architecture.md")
    assert relpaths.relative(win_note, win_root) == "projects/alex/architecture.md"


def test_a_posix_path_of_the_vault_is_the_same_string():
    """The same note, written the way macOS writes it."""
    posix_root = PurePosixPath("/vault")
    posix_note = PurePosixPath("/vault/projects/alex/architecture.md")
    assert relpaths.relative(posix_note, posix_root) == "projects/alex/architecture.md"


def test_a_path_outside_the_root_is_still_posix():
    """A path that is not inside the root keeps its own form, with "/."""
    assert relpaths.posix(PureWindowsPath("C:/elsewhere/a.md")) == "C:/elsewhere/a.md"


def test_the_product_never_builds_a_relative_path_with_str():
    """No module of the product writes a relative path with ``str()``.

    ``str(path.relative_to(root))`` is the Windows separator on Windows and
    the POSIX one on macOS: the same line, two different paths. The rule
    lives in ``ops_dashboard/relpaths.py`` and this is the guard that keeps
    it there.
    """
    offenders: list[str] = []
    for path in sorted(PRODUCT.rglob("*.py")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"str\([^)]*relative_to\(", line):
                offenders.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()}")
    assert not offenders, "a relative path is written with str():\n" + "\n".join(offenders)


# ── the paths of the vault, read ───────────────────────────────────────────

def test_the_notes_of_the_vault_carry_a_posix_path(tmp_path):
    """Every note of the vault is addressed the same way on every platform."""
    from ops_dashboard import notes_parser

    vault = tmp_path / "vault"
    (vault / "projects" / "alex").mkdir(parents=True)
    (vault / "projects" / "alex" / "architecture.md").write_text(
        "---\ntype: note\n---\n\n# Architecture\n", encoding="utf-8")
    notes = notes_parser.read_notes([vault])
    rels = [note["rel"] for note in notes]
    assert rels == ["projects/alex/architecture.md"], rels
    assert not any("\\" in rel for rel in rels), rels


def test_a_project_page_is_recognised_on_every_platform(tmp_path):
    """A note directly in the projects folder is a project page everywhere.

    The check is a comparison with "projects/", so it only holds if the
    path of the note is the POSIX one.
    """
    from ops_dashboard import notes_parser

    vault = tmp_path / "vault"
    (vault / "projects").mkdir(parents=True)
    (vault / "projects" / "alex.md").write_text(
        "---\ntype: project\n---\n\n# Alex\n", encoding="utf-8")
    (vault / "projects" / "alex").mkdir()
    (vault / "projects" / "alex" / "roadmap.md").write_text(
        "---\ntype: note\n---\n\n# Roadmap\n", encoding="utf-8")
    notes = {note["stem"]: note for note in notes_parser.read_notes([vault])}
    assert notes["alex"]["is_project_page"] is True
    assert notes["alex"]["in_projects"] is True
    assert notes["roadmap"]["is_project_page"] is False


# ── the paths of the skills ────────────────────────────────────────────────

def test_the_resources_of_a_skill_are_named_with_a_slash(tmp_path):
    """A skill names its resources with "/", and the product says the same."""
    from ops_dashboard.skills import catalog

    skill = tmp_path / "pdf-tools"
    (skill / "scripts").mkdir(parents=True)
    (skill / "scripts" / "extract.py").write_text("x = 1\n", encoding="utf-8")
    resources = catalog._resources(skill)
    assert resources == ["scripts/extract.py"], resources
    assert not any("\\" in name for name in resources), resources


# ── the refusal of the platform ────────────────────────────────────────────

def test_the_refusal_of_the_platform_is_never_a_500(server):
    """Where the platform cannot run the code, the route refuses with a 4xx.

    The answer of the product is right: a clean refusal that says what is
    wrong. It must never be a 500 on any platform, and it must name itself.
    """
    import json
    import urllib.error
    import urllib.request

    req = urllib.request.Request(f"{server}/api/sessions", method="POST",
                                 data=json.dumps({"role": "x", "provider": "mock",
                                                  "model": "m"}).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            status, body = resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        status, body = exc.code, exc.read().decode("utf-8", "replace")

    assert status < 500, f"the server answered {status}: {body[:200]}"
    assert "Traceback (most recent call last)" not in body
    if status == 409:
        assert json.loads(body)["error"] == "platform_unsupported", body[:200]


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, with a throwaway database."""
    import threading
    from http.server import ThreadingHTTPServer

    from ops_dashboard import db
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "portable.db")
    db.init_db()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), DashboardHandler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                     daemon=True).start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()

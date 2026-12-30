"""The portable skill: a SKILL.md out of the workshop and into it (task #293).

A skill of the Skill Workshop can leave the app as a standard ``SKILL.md``
— YAML frontmatter (``name`` and ``description``) and the instructions
below it, the shape Claude Code, OpenClaw 2.0, Hermes and Antigravity all
read — and a ``SKILL.md`` that somebody else wrote can come in the other
way, as a new skill of the workshop.

Three things are checked here, and they are the three of the task:

1. **The storage** (``ops_dashboard/skills/workshop.py``): the export of a
   custom skill and of a built-in one, the reading of a ``SKILL.md``, and
   the round trip between the two: what leaves the workshop comes back
   the way it went out.
2. **The API** (``GET /api/skills/<skill_id>/export`` and ``POST
   /api/skills/import``): every bad body, every bad id and every bad type
   is a clean 400 / 404 / 403 with a JSON body. Never a 500 of the server.
3. **The page** (``/workflows``): the button that exports a skill and the
   panel that imports one, with no inline code at all and with its words
   in English and in Spanish.

The names of the people in the fixtures are fictional on purpose.
"""
from __future__ import annotations

import io
import json
import re
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import db
from ops_dashboard.skills import packs, workshop

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

# The built-in skill of the fixture: one pack, one skill.
BUILTIN_ID = "builtin-cto-code-review"

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")


# ── the machine of the tests ────────────────────────────────────────────────

@pytest.fixture()
def env(tmp_path, monkeypatch):
    """A throwaway machine: its own database, its vault and its own packs."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "export.db")
    db.init_db()
    monkeypatch.setenv("OPS_SKILLS_DIR", str(tmp_path / "vault" / "skills"))
    packs_root = tmp_path / "packs"
    pack_dir = packs_root / "cto"
    (pack_dir / "code-review").mkdir(parents=True)
    (pack_dir / "code-review" / "SKILL.md").write_text(
        "---\nname: code-review\ndescription: Review code carefully\n---\n\n"
        "# Code review\n\nRead the diff before you answer.\n"
        "Then say what is wrong with it.\n",
        encoding="utf-8")
    (pack_dir / "pack.json").write_text(
        json.dumps({"id": "cto", "title": "CTO", "role": "cto", "description": "d",
                    "skills": ["code-review"]}), encoding="utf-8")
    monkeypatch.setattr(packs, "PACKS_DIR", packs_root)
    return tmp_path


@pytest.fixture()
def server(env):
    """The real handler on an ephemeral port."""
    from ops_dashboard.server import DashboardHandler

    class Handler(DashboardHandler):
        def log_message(self, *args):
            pass

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                     daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    httpd.shutdown()


def _req(base: str, path: str, method: str = "GET", *, raw: bytes | None = None):
    """(status, the body, the headers) of a request.

    A 400, a 404 or a 409 is a status and not an exception: the tests are
    about them. ``raw`` is the body of the request as it goes on the wire.
    """
    req = urllib.request.Request(f"{base}{path}", data=raw, method=method)
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def _body(payload) -> bytes:
    """The body of a request, as it goes on the wire."""
    return json.dumps(payload).encode()


class FakeHandler:
    """The little a route needs: somewhere to send the answer, and a body."""

    def __init__(self, body: dict | None = None, *, local: bool = True):
        self.sent: list = []
        self._local = local
        payload = json.dumps(body if body is not None else {}).encode()
        self.headers = {"Content-Length": str(len(payload))}
        self.rfile = io.BytesIO(payload)

    def _is_local(self) -> bool:
        return self._local

    def _send(self, status, body, ctype, headers=None):
        self.sent.append((status, ctype, headers or {}, body.decode()))

    @property
    def answer(self) -> tuple[int, str, str, dict]:
        return self.sent[-1]


# ── 1. the storage ──────────────────────────────────────────────────────────

def test_a_custom_skill_is_exported_as_a_skill_md(env):
    skill = workshop.create_skill(name="Deploy checklist",
                                  description="How a deploy goes",
                                  instructions="1. read the diff\n2. deploy")
    out = workshop.export_skill_markdown(str(skill["id"]))
    assert out["filename"] == "deploy-checklist-SKILL.md"
    assert out["markdown"] == (
        "---\n"
        "name: Deploy checklist\n"
        "description: How a deploy goes\n"
        "---\n"
        "\n"
        "1. read the diff\n"
        "2. deploy\n"
    )
    assert out["skill"]["id"] == skill["id"]


def test_a_skill_is_exported_by_its_slug_too(env):
    workshop.create_skill(name="Deploy checklist")
    out = workshop.export_skill_markdown("deploy-checklist")
    assert out["filename"] == "deploy-checklist-SKILL.md"
    assert "name: Deploy checklist" in out["markdown"]


def test_a_built_in_skill_is_exported_with_its_whole_text(env):
    out = workshop.export_skill_markdown(BUILTIN_ID)
    assert out["filename"] == "code-review-SKILL.md"
    assert "name: code-review" in out["markdown"]
    assert "description: Review code carefully" in out["markdown"]
    # The whole text of the pack, not the cut the list shows.
    assert "Read the diff before you answer." in out["markdown"]
    assert "Then say what is wrong with it." in out["markdown"]


def test_a_skill_that_is_not_there_is_a_404(env):
    with pytest.raises(workshop.WorkshopError) as err:
        workshop.export_skill_markdown("4242")
    assert err.value.code == "not_found"
    assert err.value.status == 404


def test_the_frontmatter_is_read_quoted_or_plain(env):
    plain = workshop.parse_skill_markdown(
        "---\nname: Deploy checklist\ndescription: How a deploy goes\n---\n\nread the diff\n")
    assert plain == {"name": "Deploy checklist",
                     "description": "How a deploy goes",
                     "instructions": "read the diff"}
    quoted = workshop.parse_skill_markdown(
        '---\nname: "Deploy: checklist"\ndescription: \'How a deploy goes\'\n---\n\nread the diff\n')
    assert quoted["name"] == "Deploy: checklist"
    assert quoted["description"] == "How a deploy goes"


def test_the_description_of_a_skill_is_optional(env):
    fields = workshop.parse_skill_markdown("---\nname: Deploy\n---\n\nread the diff\n")
    assert fields["name"] == "Deploy"
    assert fields["description"] == ""
    assert fields["instructions"] == "read the diff"


def test_a_file_without_frontmatter_is_read_by_its_heading(env):
    fields = workshop.parse_skill_markdown("# Deploy checklist\n\nread the diff\n")
    assert fields["name"] == "Deploy checklist"
    assert fields["instructions"] == "read the diff"


def test_a_file_that_is_not_a_skill_is_refused(env):
    """Every bad file is a clean 400, and never a 500 of the server."""
    bad = (
        None,
        5,
        ["a"],
        "",
        "   \n  ",
        "---\ndescription: no name\n---\n\nread the diff\n",
        "---\nname: Deploy\n---\n\n",
        "no frontmatter and no heading\n",
        "---\nname: " + "x" * (workshop.MAX_NAME + 1) + "\n---\n\nread the diff\n",
        "---\nname: Deploy\ndescription: " + "x" * (workshop.MAX_DESCRIPTION + 1)
        + "\n---\n\nread the diff\n",
        "---\nname: Deploy\n---\n\n" + "x" * (workshop.MAX_INSTRUCTIONS + 1) + "\n",
    )
    for markdown in bad:
        with pytest.raises(workshop.WorkshopError) as err:
            workshop.parse_skill_markdown(markdown)
        assert err.value.status == 400, repr(markdown)[:60]
        assert err.value.code == "bad_request"


def test_importing_a_skill_md_creates_a_skill(env):
    out = workshop.import_skill_markdown(
        "---\nname: Deploy checklist\ndescription: How a deploy goes\n---\n\nread the diff\n")
    skill = out["skill"]
    assert skill["name"] == "Deploy checklist"
    assert skill["description"] == "How a deploy goes"
    assert skill["instructions"] == "read the diff"
    assert skill["enabled"] is True
    assert skill["built_in"] is False
    assert skill["slug"] == "deploy-checklist"
    # And it is in the workshop now.
    assert skill["id"] in [s["id"] for s in workshop.list_skills()]


def test_an_imported_skill_can_come_switched_off(env):
    out = workshop.import_skill_markdown(
        "---\nname: Deploy checklist\n---\n\nread the diff\n", enabled=False)
    assert out["skill"]["enabled"] is False


def test_a_skill_leaves_the_workshop_and_comes_back(env):
    """The round trip: what is exported is what is imported."""
    skill = workshop.create_skill(name="Deploy checklist",
                                  description="How a deploy goes",
                                  instructions="1. read the diff\n2. deploy")
    out = workshop.export_skill_markdown(str(skill["id"]))
    back = workshop.import_skill_markdown(out["markdown"])
    assert back["name"] == skill["name"]
    assert back["description"] == skill["description"]
    assert back["instructions"] == skill["instructions"]


def test_a_name_with_a_colon_survives_the_round_trip(env):
    skill = workshop.create_skill(name="Deploy: checklist",
                                  description="How a deploy goes",
                                  instructions="read the diff")
    out = workshop.export_skill_markdown(str(skill["id"]))
    back = workshop.import_skill_markdown(out["markdown"])
    assert back["name"] == "Deploy: checklist"
    assert back["description"] == "How a deploy goes"


def test_the_exported_file_is_a_skill_md_that_the_agents_read(env):
    """The file that leaves the workshop is a file the reader of the app
    understands: the frontmatter is YAML and the body is the text."""
    from ops_dashboard.skills import parse

    skill = workshop.create_skill(name="Deploy: checklist",
                                  description="How a deploy goes",
                                  instructions="1. read the diff\n2. deploy")
    out = workshop.export_skill_markdown(str(skill["id"]))
    parsed = parse.parse_skill_text(out["markdown"])
    assert not parsed.errors, parsed.errors
    assert parsed.frontmatter is not None
    assert parsed.frontmatter["name"] == "Deploy: checklist"
    assert parsed.frontmatter["description"] == "How a deploy goes"
    assert parsed.body.strip() == "1. read the diff\n2. deploy"


def test_a_skill_without_a_description_is_still_a_skill_md(env):
    from ops_dashboard.skills import parse

    skill = workshop.create_skill(name="Deploy checklist", instructions="read the diff")
    out = workshop.export_skill_markdown(str(skill["id"]))
    parsed = parse.parse_skill_text(out["markdown"])
    assert not parsed.errors, parsed.errors
    assert parsed.frontmatter["name"] == "Deploy checklist"
    assert not parsed.frontmatter.get("description")
    back = workshop.import_skill_markdown(out["markdown"])
    assert back["description"] == ""


# ── 2. the API over the wire ───────────────────────────────────────────────

def test_the_routes_of_the_portable_skill_are_registered():
    """The export and the import answer on the shared registry."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    assert ("GET", "/api/skills/<skill_id>/export") in registered
    assert ("POST", "/api/skills/import") in registered


def test_the_export_answers_with_the_markdown(server):
    _status, body, _ = _req(server, "/api/skills", method="POST",
                            raw=_body({"name": "Deploy checklist",
                                       "description": "How a deploy goes",
                                       "instructions": "read the diff"}))
    skill_id = json.loads(body)["skill"]["id"]
    status, body, headers = _req(server, f"/api/skills/{skill_id}/export")
    assert status == 200, body[:200]
    assert "json" in headers.get("Content-Type", "")
    data = json.loads(body)
    assert data["ok"] is True
    assert data["filename"] == "deploy-checklist-SKILL.md"
    assert data["markdown"].startswith("---\nname: Deploy checklist\n")
    assert data["skill"]["id"] == skill_id


def test_the_export_answers_with_the_file_itself(server):
    """``?raw=1`` is the file: the browser saves it as it is."""
    _status, body, _ = _req(server, "/api/skills", method="POST",
                            raw=_body({"name": "Deploy checklist"}))
    skill_id = json.loads(body)["skill"]["id"]
    status, body, headers = _req(server, f"/api/skills/{skill_id}/export?raw=1")
    assert status == 200, body[:200]
    assert headers.get("Content-Type") == "text/markdown; charset=utf-8"
    assert headers.get("Content-Disposition") == \
        'attachment; filename="deploy-checklist-SKILL.md"'
    text = body.decode("utf-8")
    assert text.startswith("---\nname: Deploy checklist\n")
    assert text.endswith("\n")


def test_the_export_of_a_built_in_skill_answers_with_the_file(server):
    status, body, headers = _req(server, f"/api/skills/{BUILTIN_ID}/export?raw=1")
    assert status == 200, body[:200]
    assert headers.get("Content-Disposition") == \
        'attachment; filename="code-review-SKILL.md"'
    assert "Read the diff before you answer." in body.decode("utf-8")


def test_the_export_of_a_skill_that_is_not_there_is_a_404(server):
    status, body, headers = _req(server, "/api/skills/4242/export")
    assert status == 404, body[:200]
    assert "json" in headers.get("Content-Type", "")
    data = json.loads(body)
    assert data["ok"] is False and data["error"] == "not_found"


def test_the_import_creates_a_skill(server):
    status, body, headers = _req(server, "/api/skills/import", method="POST",
                                 raw=_body({"markdown": "---\nname: Deploy checklist\n"
                                                           "description: How a deploy goes\n"
                                                           "---\n\nread the diff\n"}))
    assert status == 201, body[:200]
    assert "json" in headers.get("Content-Type", "")
    data = json.loads(body)
    assert data["ok"] is True
    skill = data["skill"]
    assert skill["name"] == "Deploy checklist"
    assert skill["instructions"] == "read the diff"
    assert skill["enabled"] is True
    # And it is in the list of the workshop now.
    _status, body, _ = _req(server, "/api/skills")
    assert "deploy-checklist" in {s["slug"] for s in json.loads(body)["skills"]}


def test_the_import_of_a_file_that_is_not_a_skill_is_a_400(server):
    status, body, headers = _req(server, "/api/skills/import", method="POST",
                                 raw=_body({"markdown": "not a skill at all"}))
    assert status == 400, body[:200]
    assert "json" in headers.get("Content-Type", "")
    data = json.loads(body)
    assert data["ok"] is False and data["error"] == "bad_request"


# Every bad body of the two routes: a status of its own, a JSON body, and
# never a 500 of the server.
SWEEP = (
    ("the export without a skill", "GET", "/api/skills/4242/export", None, 404),
    ("the export of a slug that is not there", "GET", "/api/skills/ghost/export", None, 404),
    ("the import without a body", "POST", "/api/skills/import", None, 400),
    ("the import with an empty body", "POST", "/api/skills/import", b"{}", 400),
    ("the import with a broken body", "POST", "/api/skills/import", b"{not json", 400),
    ("the import with a body that is not an object", "POST", "/api/skills/import", b"[1, 2]", 400),
    ("the import with a markdown that is not text", "POST", "/api/skills/import",
     _body({"markdown": 5}), 400),
    ("the import with a markdown that is empty", "POST", "/api/skills/import",
     _body({"markdown": "   "}), 400),
    ("the import of a file without a name", "POST", "/api/skills/import",
     _body({"markdown": "---\ndescription: no name\n---\n\nread the diff\n"}), 400),
    ("the import of a file without instructions", "POST", "/api/skills/import",
     _body({"markdown": "---\nname: Deploy\n---\n\n"}), 400),
    ("the import with an enabled that is not a flag", "POST", "/api/skills/import",
     _body({"markdown": "---\nname: Deploy\n---\n\nread the diff\n", "enabled": "yes"}), 400),
)


@pytest.mark.parametrize("label,method,path,raw,status", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_route_of_the_portable_skill_answers_with_a_server_error(server, label, method,
                                                                    path, raw, status):
    """Every route of the portable skill answers with a status and never
    with the traceback of the server."""
    st, body, headers = _req(server, path, method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st == status, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert st < 500
    assert not any(m in text for m in _ERROR_MARKERS), f"{method} {path} ({label}) leaked a traceback"
    assert "json" in headers.get("Content-Type", "")
    data = json.loads(text)
    if st != 200:
        assert data["ok"] is False, f"{method} {path} ({label}) answered {text[:300]}"
        assert data["error"], f"{method} {path} ({label}) answered {text[:300]}"


def test_the_methods_the_import_does_not_have_are_a_404(server):
    """A method that is not one of the routes answers with a JSON 404."""
    for method in ("GET", "PUT", "PATCH", "DELETE"):
        st, body, headers = _req(server, "/api/skills/import", method=method, raw=b"{}")
        text = body.decode("utf-8", "replace")
        assert st == 404, f"{method} answered {st}: {text[:200]}"
        assert "json" in headers.get("Content-Type", "")
        data = json.loads(text)
        assert data["ok"] is False and data["error"] == "not_found"


def test_the_export_and_the_import_are_local_only(env):
    """The skills of the owner do not travel to another machine."""
    from ops_dashboard import routes_skills_workshop as routes

    handler = FakeHandler({"markdown": "---\nname: Deploy\n---\n\nread the diff\n"},
                           local=False)
    routes.skills_import_markdown(handler)
    status, _ctype, _headers, text = handler.answer
    assert status == 403
    assert json.loads(text)["error"] == "local_only"

    handler = FakeHandler(local=False)
    routes.skills_export_markdown(handler, skill_id="1")
    status, _ctype, _headers, text = handler.answer
    assert status == 403
    assert json.loads(text)["error"] == "local_only"


# ── 3. the page: the export, the import and the words ──────────────────────

def test_the_page_has_the_import_of_a_skill_md():
    """The button of the import, the panel and the file that is picked."""
    html = (WEB / "workflows.html").read_text(encoding="utf-8")
    for marker in ('id="wf-skill-import"', 'id="wf-skill-import-panel"',
                   'id="wf-skill-import-file"', 'id="wf-skill-import-text"',
                   'id="wf-skill-import-go"', 'id="wf-skill-import-close"',
                   'id="wf-skill-import-error"'):
        assert marker in html, marker
    assert 'accept=".md,text/markdown,text/plain"' in html
    assert 'type="file"' in html


def test_the_script_exports_and_imports_a_skill():
    """The page asks the local server for the file, and gives it the text."""
    code = (WEB / "workflows.js").read_text(encoding="utf-8")
    assert "'/export'" in code
    assert "'/api/skills/import'" in code
    assert "method: 'POST'" in code
    assert "data-skill-export" in code
    # And it says what happened: every answer of the server is a toast.
    for word in ("skills_exported", "skills_export_failed",
                 "skills_imported", "skills_import_failed"):
        assert word in code, word


def test_the_words_of_the_portable_skill_are_in_both_languages():
    """Every word is written in English and in Spanish, and both fill the
    same placeholders."""
    en = json.loads((I18N / "workflows.en.json").read_text(encoding="utf-8"))["workflows"]
    es = json.loads((I18N / "workflows.es.json").read_text(encoding="utf-8"))["workflows"]
    keys = [key for key in en if key.startswith("skills_")]
    assert keys, "the workshop has no words"
    for key in keys:
        assert key in es, key
        assert en[key].strip(), key
        assert es[key].strip(), key
        assert set(re.findall(r"\{(\w+)\}", en[key])) == set(re.findall(r"\{(\w+)\}", es[key])), key


def test_the_words_the_portable_skill_uses_exist():
    """A word that nobody wrote is shown as the key itself."""
    en = json.loads((I18N / "workflows.en.json").read_text(encoding="utf-8"))["workflows"]
    html = (WEB / "workflows.html").read_text(encoding="utf-8")
    code = (WEB / "workflows.js").read_text(encoding="utf-8")
    asked = set(re.findall(r"""data-i18n(?:-ph|-title|-label)?=["']([A-Za-z0-9_.-]+)["']""", html))
    asked |= set(re.findall(r"""\bt\(['"](workflows\.[A-Za-z0-9_.-]+)['"]""", code))
    for key in sorted(asked):
        name = key.split(".")[-1]
        if not name.startswith("skills_"):
            continue
        assert name in en, key


def test_the_page_of_the_workflows_carries_no_inline_code():
    """The page is served with the strict policy of the server: it carries
    no inline script, no inline handler and no inline style."""
    html = (WEB / "workflows.html").read_text(encoding="utf-8")
    for match in re.finditer(r"<script(?![^>]*\bsrc=)[^>]*>", html, re.IGNORECASE):
        raise AssertionError("inline script: " + match.group(0))
    for match in re.finditer(r"\son[a-z]+\s*=", html, re.IGNORECASE):
        raise AssertionError("inline handler: " + match.group(0))
    for match in re.finditer(r"\sstyle\s*=", html, re.IGNORECASE):
        raise AssertionError("inline style: " + match.group(0))


def test_the_script_of_the_page_writes_no_inline_handler():
    """The markup the workshop builds may not carry an inline handler."""
    code = (WEB / "workflows.js").read_text(encoding="utf-8")
    stripped = re.sub(r"^[ \t]*//.*$", "", code, flags=re.M)
    for match in re.finditer(r"\son([a-z]{3,})\s*=\s*[\"']", stripped, re.IGNORECASE):
        raise AssertionError("inline handler: on" + match.group(1))
    for match in re.finditer(r"setAttribute\(\s*[\"']on[a-z]+[\"']", stripped, re.IGNORECASE):
        raise AssertionError("inline handler: " + match.group(0))
    for match in re.finditer(r"\.style\s*=", stripped):
        raise AssertionError("inline style: " + match.group(0))


def test_the_stylesheet_of_the_portable_skill_keeps_the_rules_of_the_page():
    """The new rules live in the file of the page, they take their colours
    from the design system, and the narrow screen keeps its one block."""
    css = (WEB / "workflows.css").read_text(encoding="utf-8")
    assert ".wf-import" in css
    # One narrow block, and the rules of the panel are inside it.
    assert css.count("@media") == 1
    assert "@media (max-width: 768px)" in css
    narrow = css.split("@media (max-width: 768px)", 1)[1]
    assert ".wf-import" in narrow
    # Every colour is a token of the design system.
    for token in set(re.findall(r"var\((--[a-z0-9-]+)\)", css)):
        assert token.startswith("--cl-"), token

"""The Skill Workshop: the storage, the API and the page (task #271).

Three things are checked here, and they are the three of the task:

1. **The storage** (``ops_dashboard/skills/workshop.py``): a skill is
   created, edited, switched on and off, and retired. A built-in skill (one
   that ships with the app) can be switched, but not edited and not retired.
2. **The API** (``POST /api/skills``, ``PATCH /api/skills/<id>``,
   ``DELETE /api/skills/<id>`` and the list of ``GET /api/skills``): every
   bad body, every bad id and every bad type is a clean 400 / 404 / 409
   with a JSON body. Never a 500 of the server: a body that a person wrote
   wrong is a mistake of the caller, and the app says so.
3. **The page** (``/workflows``): the Skill Workshop section, with no
   inline code at all (the strict policy of the server: script-src 'self',
   style-src 'self') and with its words in English and in Spanish.

The names of the people in the fixtures are fictional on purpose.
"""
from __future__ import annotations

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

# The routes of the workshop, as they are registered on the shared registry.
WORKSHOP_ROUTES = (
    ("POST", "/api/skills"),
    ("PATCH", "/api/skills/<skill_id>"),
    ("DELETE", "/api/skills/<skill_id>"),
)

# The built-in skill of the fixture: one pack, one skill.
BUILTIN_ID = "builtin-cto-code-review"

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")


# ── the machine of the tests ────────────────────────────────────────────────

@pytest.fixture()
def env(tmp_path, monkeypatch):
    """A throwaway machine: its own database, its vault and its own packs."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "workshop.db")
    db.init_db()
    monkeypatch.setenv("OPS_SKILLS_DIR", str(tmp_path / "vault" / "skills"))
    packs_root = tmp_path / "packs"
    pack_dir = packs_root / "cto"
    (pack_dir / "code-review").mkdir(parents=True)
    (pack_dir / "code-review" / "SKILL.md").write_text(
        "---\nname: code-review\ndescription: Review code carefully\n---\n\n"
        "# Code review\n\nRead the diff before you answer.\n",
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
    """(status, the body, the content type) of a request.

    A 400, a 404 or a 409 is a status and not an exception: the tests are
    about them. ``raw`` is the body of the request as it goes on the wire.
    """
    req = urllib.request.Request(f"{base}{path}", data=raw, method=method)
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _body(payload) -> bytes:
    """The body of a request, as it goes on the wire."""
    return json.dumps(payload).encode()


# ── 1. the storage ──────────────────────────────────────────────────────────

def test_a_skill_is_created_with_its_slug(env):
    skill = workshop.create_skill(name="Deploy checklist",
                                  description="How a deploy goes",
                                  instructions="1. read the diff\n2. deploy")
    assert skill["slug"] == "deploy-checklist"
    assert skill["name"] == "Deploy checklist"
    assert skill["description"] == "How a deploy goes"
    assert skill["instructions"].startswith("1. read the diff")
    assert skill["enabled"] is True
    assert skill["built_in"] is False
    assert skill["id"] > 0


def test_two_skills_of_the_same_name_get_two_slugs(env):
    first = workshop.create_skill(name="Deploy checklist")
    second = workshop.create_skill(name="Deploy checklist")
    assert first["slug"] == "deploy-checklist"
    assert second["slug"] == "deploy-checklist-2"
    assert first["id"] != second["id"]


def test_the_list_carries_the_custom_and_the_built_in_skills(env):
    workshop.create_skill(name="Deploy checklist")
    skills = workshop.list_skills()
    names = {s["name"] for s in skills}
    assert "Deploy checklist" in names
    assert "code-review" in names
    built_in = [s for s in skills if s["built_in"]]
    assert built_in and built_in[0]["id"] == BUILTIN_ID
    assert built_in[0]["description"] == "Review code carefully"
    assert "Read the diff" in built_in[0]["instructions"]


def test_a_skill_is_edited_and_switched_off(env):
    skill = workshop.create_skill(name="Deploy checklist")
    edited = workshop.update_skill(str(skill["id"]), {
        "name": "Deploy checklist v2",
        "description": "Another text",
        "instructions": "read the notes",
    })
    assert edited["name"] == "Deploy checklist v2"
    assert edited["description"] == "Another text"
    assert edited["instructions"] == "read the notes"
    off = workshop.update_skill(str(skill["id"]), {"enabled": False})
    assert off["enabled"] is False
    assert workshop.get_skill(str(skill["id"]))["enabled"] is False


def test_a_skill_is_found_by_its_slug(env):
    skill = workshop.create_skill(name="Deploy checklist")
    assert workshop.get_skill("deploy-checklist")["id"] == skill["id"]


def test_a_skill_is_retired(env):
    skill = workshop.create_skill(name="Deploy checklist")
    deleted = workshop.delete_skill(str(skill["id"]))
    assert deleted["id"] == skill["id"]
    assert [s for s in workshop.list_skills() if s["id"] == skill["id"]] == []


def test_a_built_in_skill_cannot_be_retired(env):
    with pytest.raises(workshop.WorkshopError) as err:
        workshop.delete_skill(BUILTIN_ID)
    assert err.value.code == "built_in"
    assert err.value.status == 409


def test_a_built_in_skill_cannot_be_edited(env):
    with pytest.raises(workshop.WorkshopError) as err:
        workshop.update_skill(BUILTIN_ID, {"name": "Mine now"})
    assert err.value.code == "built_in"
    assert err.value.status == 409


def test_the_state_of_a_built_in_skill_is_kept(env):
    off = workshop.update_skill(BUILTIN_ID, {"enabled": False})
    assert off["enabled"] is False
    listed = [s for s in workshop.list_skills() if s["id"] == BUILTIN_ID]
    assert listed and listed[0]["enabled"] is False


def test_a_skill_that_is_not_there_is_a_404(env):
    with pytest.raises(workshop.WorkshopError) as err:
        workshop.get_skill("4242")
    assert err.value.status == 404


def test_the_body_of_a_skill_is_refused_when_it_is_not_text(env):
    for bad in ({"name": 5}, {"name": "x", "description": 5},
                {"name": "x", "instructions": []}, {"name": "x", "enabled": "yes"}):
        with pytest.raises(workshop.WorkshopError) as err:
            workshop.create_skill(**bad)
        assert err.value.status == 400, bad


def test_a_skill_without_a_name_is_refused(env):
    for bad in ("", "   ", None):
        with pytest.raises(workshop.WorkshopError) as err:
            workshop.create_skill(name=bad)
        assert err.value.status == 400


def test_a_skill_that_is_too_long_is_refused(env):
    with pytest.raises(workshop.WorkshopError) as err:
        workshop.create_skill(name="x" * (workshop.MAX_NAME + 1))
    assert err.value.status == 400


# ── 2. the API over the wire ───────────────────────────────────────────────

def test_the_routes_of_the_workshop_are_registered():
    """The workshop answers on the shared registry, not in the if/elif."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in WORKSHOP_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_list_carries_the_skills_of_the_workshop(server):
    status, body, ctype = _req(server, "/api/skills")
    assert status == 200 and ctype == "application/json"
    data = json.loads(body)
    assert data["ok"] is True
    assert isinstance(data["skills"], list)
    assert [s["id"] for s in data["skills"]] == [BUILTIN_ID]
    skill = data["skills"][0]
    assert set(skill) >= {"id", "slug", "name", "description", "instructions",
                           "enabled", "built_in"}
    assert skill["built_in"] is True and skill["enabled"] is True
    # The rows of the index are still there: the list grew, it did not move.
    assert "rows" in data and "summary" in data


def test_a_skill_is_created_over_http(server):
    status, body, _ = _req(server, "/api/skills", method="POST",
                           raw=_body({"name": "Deploy checklist",
                                      "description": "How a deploy goes",
                                      "instructions": "read the diff"}))
    assert status in (200, 201), body[:200]
    data = json.loads(body)
    assert data["ok"] is True
    skill = data["skill"]
    assert skill["slug"] == "deploy-checklist"
    assert skill["enabled"] is True and skill["built_in"] is False
    # And it is in the list now.
    _status, body, _ = _req(server, "/api/skills")
    assert "deploy-checklist" in {s["slug"] for s in json.loads(body)["skills"]}


def test_a_skill_is_edited_over_http(server):
    _status, body, _ = _req(server, "/api/skills", method="POST",
                            raw=_body({"name": "Deploy checklist"}))
    skill_id = json.loads(body)["skill"]["id"]
    status, body, _ = _req(server, f"/api/skills/{skill_id}", method="PATCH",
                           raw=_body({"name": "Deploy checklist v2", "enabled": False}))
    assert status == 200, body[:200]
    skill = json.loads(body)["skill"]
    assert skill["name"] == "Deploy checklist v2" and skill["enabled"] is False


def test_a_skill_is_retired_over_http(server):
    _status, body, _ = _req(server, "/api/skills", method="POST",
                            raw=_body({"name": "Deploy checklist"}))
    skill_id = json.loads(body)["skill"]["id"]
    status, body, _ = _req(server, f"/api/skills/{skill_id}", method="DELETE")
    assert status == 200, body[:200]
    assert json.loads(body)["ok"] is True
    _status, body, _ = _req(server, "/api/skills")
    assert "deploy-checklist" not in {s["slug"] for s in json.loads(body)["skills"]}


def test_a_built_in_skill_cannot_be_retired_over_http(server):
    status, body, _ = _req(server, f"/api/skills/{BUILTIN_ID}", method="DELETE")
    assert status == 409, body[:200]
    data = json.loads(body)
    assert data["ok"] is False and data["error"] == "built_in"


def test_a_built_in_skill_cannot_be_edited_over_http(server):
    status, body, _ = _req(server, f"/api/skills/{BUILTIN_ID}", method="PATCH",
                           raw=_body({"name": "Mine now"}))
    assert status == 409, body[:200]
    assert json.loads(body)["error"] == "built_in"


def test_a_built_in_skill_can_be_switched_over_http(server):
    status, body, _ = _req(server, f"/api/skills/{BUILTIN_ID}", method="PATCH",
                           raw=_body({"enabled": False}))
    assert status == 200, body[:200]
    assert json.loads(body)["skill"]["enabled"] is False
    _status, body, _ = _req(server, "/api/skills")
    listed = [s for s in json.loads(body)["skills"] if s["id"] == BUILTIN_ID]
    assert listed and listed[0]["enabled"] is False


# Every bad body, every bad id and every bad type of the workshop: a status
# of its own, a JSON body, and never a 500 of the server.
SWEEP = (
    ("the create without a body", "POST", "/api/skills", None, 400),
    ("the create with an empty body", "POST", "/api/skills", b"{}", 400),
    ("the create with a broken body", "POST", "/api/skills", b"{not json", 400),
    ("the create with a body that is not an object", "POST", "/api/skills", b"[1, 2]", 400),
    ("the create with a name that is not text", "POST", "/api/skills",
     _body({"name": 5}), 400),
    ("the create with an empty name", "POST", "/api/skills", _body({"name": "  "}), 400),
    ("the create with a description that is not text", "POST", "/api/skills",
     _body({"name": "ok", "description": 5}), 400),
    ("the create with an enabled that is not a flag", "POST", "/api/skills",
     _body({"name": "ok", "enabled": "yes"}), 400),
    ("the create with a number that is not a number", "POST", "/api/skills",
     b'{"name": "ok", "n": NaN}', 400),
    ("the edit of a skill that is not there", "PATCH", "/api/skills/4242",
     _body({"name": "ok"}), 404),
    ("the edit of a slug that is not there", "PATCH", "/api/skills/ghost",
     _body({"name": "ok"}), 404),
    ("the edit without a body", "PATCH", "/api/skills/4242", None, 400),
    ("the edit with an empty body", "PATCH", "/api/skills/4242", b"{}", 400),
    ("the edit with a broken body", "PATCH", "/api/skills/4242", b"{not json", 400),
    ("the edit with a name that is not text", "PATCH", "/api/skills/4242",
     _body({"name": 5}), 400),
    ("the edit with an enabled that is not a flag", "PATCH", "/api/skills/4242",
     _body({"enabled": 1}), 400),
    ("the retire of a skill that is not there", "DELETE", "/api/skills/4242", None, 404),
    ("the retire of a slug that is not there", "DELETE", "/api/skills/ghost", None, 404),
    ("the retire of a built-in skill", "DELETE", f"/api/skills/{BUILTIN_ID}", None, 409),
)


@pytest.mark.parametrize("label,method,path,raw,status", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_route_of_the_workshop_answers_with_a_server_error(server, label, method, path,
                                                             raw, status):
    """Every route of the workshop answers with a status and never with the
    traceback of the server: a 500 in the workshop is a broken page of the
    skills, and the panel asks these answers on every visit."""
    st, body, ctype = _req(server, path, method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st == status, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert st < 500
    assert not any(m in text for m in _ERROR_MARKERS), f"{method} {path} ({label}) leaked a traceback"
    assert ctype is not None and "json" in ctype
    data = json.loads(text)
    assert data is not None
    if st != 200:
        assert data["ok"] is False, f"{method} {path} ({label}) answered {text[:300]}"
        assert data["error"], f"{method} {path} ({label}) answered {text[:300]}"


def test_the_paths_the_server_does_not_own_answer_with_a_status(server):
    """A path under the group and a method the server does not have are
    answered by the server itself: a 404 and never a 500."""
    for method, path, raw in (("GET", "/api/skills/workshop", None),
                              ("PUT", "/api/skills", b"{}")):
        st, body, _ = _req(server, path, method=method, raw=raw)
        text = body.decode("utf-8", "replace")
        assert st == 404, f"{method} {path} answered {st}: {text[:200]}"
        assert not any(m in text for m in _ERROR_MARKERS)


# ── 3. the page: the workshop, the policy and the words ────────────────────

def test_the_page_has_the_workshop():
    """The section of the workshop is in the page of the workflows."""
    html = (WEB / "workflows.html").read_text(encoding="utf-8")
    for marker in ('id="wf-workshop"', 'id="wf-skill-list"', 'id="wf-skill-search"',
                   'id="wf-skill-new"', 'id="wf-skill-modal"', 'id="wf-skill-form"',
                   'id="wf-skill-name"', 'id="wf-skill-description"',
                   'id="wf-skill-instructions"', 'id="wf-skill-save"',
                   'id="wf-skill-delete"'):
        assert marker in html, marker


def test_the_page_of_the_workflows_carries_no_inline_code():
    """The page is served with the strict policy of the server (script-src
    'self', style-src 'self'): it carries no inline script, no inline
    handler and no inline style."""
    html = (WEB / "workflows.html").read_text(encoding="utf-8")
    for match in re.finditer(r"<script(?![^>]*\bsrc=)[^>]*>", html, re.IGNORECASE):
        raise AssertionError("inline script: " + match.group(0))
    for match in re.finditer(r"\son[a-z]+\s*=", html, re.IGNORECASE):
        raise AssertionError("inline handler: " + match.group(0))
    for match in re.finditer(r"\sstyle\s*=", html, re.IGNORECASE):
        raise AssertionError("inline style: " + match.group(0))


def test_the_script_of_the_page_writes_no_inline_handler():
    """The markup the workshop builds may not carry an inline handler either."""
    code = (WEB / "workflows.js").read_text(encoding="utf-8")
    stripped = re.sub(r"^[ \t]*//.*$", "", code, flags=re.M)
    for match in re.finditer(r"\son([a-z]{3,})\s*=\s*[\"']", stripped, re.IGNORECASE):
        raise AssertionError("inline handler: on" + match.group(1))
    for match in re.finditer(r"setAttribute\(\s*[\"']on[a-z]+[\"']", stripped, re.IGNORECASE):
        raise AssertionError("inline handler: " + match.group(0))
    for match in re.finditer(r"\.style\s*=", stripped):
        raise AssertionError("inline style: " + match.group(0))


def test_the_script_asks_the_workshop_of_the_server():
    """The page talks to the three routes of the workshop."""
    code = (WEB / "workflows.js").read_text(encoding="utf-8")
    assert "'/api/skills'" in code
    assert "method: 'POST'" in code
    assert "method: 'PATCH'" in code
    assert "method: 'DELETE'" in code
    # And it says what happened: every answer of the server is a toast.
    for word in ("skills_created", "skills_updated", "skills_deleted",
                 "skills_failed_save", "skills_failed_delete", "skills_failed_toggle"):
        assert word in code, word


def test_the_words_of_the_workshop_are_in_both_languages():
    """Every word of the workshop is written in English and in Spanish, and
    both fill the same placeholders."""
    en = json.loads((I18N / "workflows.en.json").read_text(encoding="utf-8"))["workflows"]
    es = json.loads((I18N / "workflows.es.json").read_text(encoding="utf-8"))["workflows"]
    keys = [key for key in en if key.startswith("skills_")]
    assert keys, "the workshop has no words"
    for key in keys:
        assert key in es, key
        assert en[key].strip(), key
        assert es[key].strip(), key
        assert set(re.findall(r"\{(\w+)\}", en[key])) == set(re.findall(r"\{(\w+)\}", es[key])), key


def test_the_page_asks_for_words_that_exist():
    """A word that nobody wrote is shown as the key itself."""
    en = json.loads((I18N / "workflows.en.json").read_text(encoding="utf-8"))["workflows"]
    html = (WEB / "workflows.html").read_text(encoding="utf-8")
    code = (WEB / "workflows.js").read_text(encoding="utf-8")
    asked = set(re.findall(r"""data-i18n(?:-ph|-title|-label)?=["']([A-Za-z0-9_.-]+)["']""", html))
    asked |= set(re.findall(r"""\bt\(['"](workflows\.[A-Za-z0-9_.-]+)['"]""", code))
    for key in sorted(asked):
        name = key.split(".")[-1]
        assert name in en, key

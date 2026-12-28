"""The Skill Doctor (task #280): the token budget and the health of the skills.

The doctor is the idea of Claude Code's ``/skill-doctor``: it looks at
every skill of the workshop -- the built-in ones and the custom ones, the
ones that are on and the ones that are off -- and says what it costs and
what is wrong with it.

What is checked here:

* **the analyzer** (``ops_dashboard/skills/workshop.py``): the estimate of
  the tokens of a skill, the three problems it looks for (a skill that
  is too heavy, one without instructions, two with the same name), and
  the shape of the answer;
* **the API** (``GET /api/skills/doctor``): the same over the wire, a
  ``?warn_tokens=`` that is checked, and a budget that cannot be used
  (it is not a number, it is zero, it is negative) is a clean 400;
* **Zero-500**: nothing that a caller can send makes the doctor answer
  with a traceback of the server;
* **the page** (``/workflows``): the button of the doctor, the panel it
  opens, and no inline code at all (the strict policy of the server: no
  inline script, no inline style, no inline handler);
* **the words**: the two dictionaries have exactly the same keys, and
  the words of the doctor are in both languages.

    pytest tests/test_skill_doctor.py -q
"""
from __future__ import annotations

import json
import re
import socket
import sqlite3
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

HTML = (WEB / "workflows.html").read_text(encoding="utf-8")
JS = (WEB / "workflows.js").read_text(encoding="utf-8")
CSS = (WEB / "workflows.css").read_text(encoding="utf-8")

# The keys the doctor uses in the page and in the script.
DOCTOR_WORDS = (
    "skills_doctor",
    "skills_doctor_tokens",
    "skills_doctor_warnings",
    "skills_doctor_skills",
    "skills_doctor_ok",
    "skills_doctor_found",
    "skills_doctor_failed",
    "skills_doctor_heavy",
    "skills_doctor_empty_instructions",
    "skills_doctor_duplicate_name",
    "skills_doctor_of",
)

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")


# -- the machine of the tests -----------------------------------------------

@pytest.fixture()
def env(tmp_path, monkeypatch):
    """A throwaway machine: its own database, its vault and its own packs."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "doctor.db")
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


def _req(base: str, path: str, method: str = "GET"):
    """(status, the body, the content type) of a request."""
    request = urllib.request.Request(base + path, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, response.read(), response.headers.get("Content-Type")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers.get("Content-Type")


def _get(base: str, path: str):
    """(status, the body as JSON) of a GET."""
    status, body, _ctype = _req(base, path)
    try:
        return status, json.loads(body.decode("utf-8"))
    except ValueError:
        return status, {"raw": body.decode("utf-8", "replace")}


class FakeHandler:
    """The handler of the route, without a server behind it."""

    def __init__(self, path: str, *, local: bool = True) -> None:
        self.path = path
        self.local = local
        self.status = None
        self.body = None

    def _is_local(self) -> bool:
        return self.local

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.status = status
        self.body = json.loads(body.decode("utf-8"))


def _doctor(path: str = "/api/skills/doctor", *, local: bool = True):
    """The answer of the route, as (status, body)."""
    from ops_dashboard import routes_skills_workshop

    handler = FakeHandler(path, local=local)
    routes_skills_workshop.skills_doctor(handler)
    return handler.status, handler.body


# -- 1. the analyzer ---------------------------------------------------------

def test_the_estimate_of_the_tokens_of_a_text():
    """Four characters per token, and never zero."""
    assert workshop.estimate_tokens("") == 1
    assert workshop.estimate_tokens("a") == 1
    assert workshop.estimate_tokens("abcd") == 1
    assert workshop.estimate_tokens("abcde") == 2
    assert workshop.estimate_tokens("a" * 400) == 100
    assert workshop.estimate_tokens("a" * 401) == 101


def test_the_estimate_of_a_skill_is_the_sum_of_its_three_fields():
    """The name, the description and the instructions are what the agent
    reads: the estimate is of those three together."""
    skill = {"name": "Deploy", "description": "How it goes", "instructions": "Do it"}
    expected = workshop.estimate_tokens("DeployHow it goesDo it")
    assert workshop.estimate_tokens(workshop.skill_text(skill)) == expected
    assert expected == 6  # 22 characters, four per token


def test_the_doctor_looks_at_every_skill_of_the_workshop(env):
    """The built-in ones and the custom ones, the ones that are on and the
    ones that are off."""
    workshop.create_skill(name="Deploy checklist", instructions="read the diff")
    workshop.create_skill(name="Old checklist", instructions="nothing")
    workshop.update_skill("old-checklist", {"enabled": False})
    report = workshop.diagnose_skills()
    names = set(row["name"] for row in report["skills"])
    assert "code-review" in names
    assert "Deploy checklist" in names
    assert "Old checklist" in names
    assert report["total_skills"] == 3
    assert report["enabled_skills"] == 2


def test_the_answer_of_the_doctor_has_the_same_shape_always(env):
    """The page asks for these keys and nothing else: a key that is
    missing is a panel that shows nothing."""
    report = workshop.diagnose_skills()
    for key in ("total_skills", "enabled_skills", "enabled_tokens", "total_tokens",
                "warn_tokens", "warning_count", "warnings", "skills"):
        assert key in report, key
    assert isinstance(report["warnings"], list)
    assert isinstance(report["skills"], list)
    assert report["warn_tokens"] == workshop.DEFAULT_WARN_TOKENS


def test_the_skills_are_sorted_by_their_weight(env):
    """The heaviest first: that is the order the person reads them in."""
    workshop.create_skill(name="Heavy one", instructions="x" * 4000)
    workshop.create_skill(name="Light one", instructions="x")
    report = workshop.diagnose_skills()
    weights = [row["est_tokens"] for row in report["skills"]]
    assert weights == sorted(weights, reverse=True)
    assert report["skills"][0]["name"] == "Heavy one"


def test_the_tokens_of_the_enabled_skills_are_counted_apart(env):
    """What the agent carries now is the ones that are on."""
    workshop.create_skill(name="On one", instructions="x" * 40)
    workshop.create_skill(name="Off one", instructions="y" * 400)
    workshop.update_skill("off-one", {"enabled": False})
    report = workshop.diagnose_skills()
    on = next(r for r in report["skills"] if r["name"] == "On one")
    off = next(r for r in report["skills"] if r["name"] == "Off one")
    enabled = [r for r in report["skills"] if r["enabled"]]
    assert report["enabled_tokens"] == sum(r["est_tokens"] for r in enabled)
    assert on["enabled"] is True
    assert off["enabled"] is False
    assert report["total_tokens"] > report["enabled_tokens"]


def test_a_skill_that_is_too_heavy_is_flagged(env):
    """Above the budget the skill eats the context window: it is said."""
    workshop.create_skill(name="Heavy one", instructions="x" * 4000)
    report = workshop.diagnose_skills(warn_tokens=100)
    heavy = [r for r in report["skills"] if r["name"] == "Heavy one"]
    assert heavy and "heavy" in heavy[0]["issues"]
    assert report["warning_count"] >= 1


def test_a_skill_that_fits_is_not_flagged_as_heavy(env):
    """A skill under the budget is fine, however long it is."""
    workshop.create_skill(name="Light one", instructions="x" * 4000)
    report = workshop.diagnose_skills(warn_tokens=100000)
    light = next(r for r in report["skills"] if r["name"] == "Light one")
    assert "heavy" not in light["issues"]


def test_the_budget_of_the_doctor_is_the_one_that_is_asked_for(env):
    report = workshop.diagnose_skills(warn_tokens=42)
    assert report["warn_tokens"] == 42


def test_a_skill_without_instructions_is_flagged(env):
    """A skill that says nothing teaches nothing."""
    workshop.create_skill(name="Empty one", description="What it does")
    report = workshop.diagnose_skills()
    empty = next(r for r in report["skills"] if r["name"] == "Empty one")
    assert "empty_instructions" in empty["issues"]


def test_a_skill_with_blank_instructions_is_flagged(env):
    """Blank is empty too: the spaces are not instructions."""
    workshop.create_skill(name="Blank one", instructions="   \n  ")
    report = workshop.diagnose_skills()
    blank = next(r for r in report["skills"] if r["name"] == "Blank one")
    assert "empty_instructions" in blank["issues"]


def test_a_skill_with_instructions_is_not_flagged_as_empty(env):
    workshop.create_skill(name="Full one", instructions="read the diff")
    report = workshop.diagnose_skills()
    full = next(r for r in report["skills"] if r["name"] == "Full one")
    assert "empty_instructions" not in full["issues"]


def test_two_skills_with_the_same_name_are_flagged(env):
    """The agent cannot tell which one it is using."""
    workshop.create_skill(name="Deploy checklist", instructions="one")
    workshop.create_skill(name="deploy CHECKLIST", instructions="two")
    report = workshop.diagnose_skills()
    twins = [r for r in report["skills"]
             if r["name"].strip().lower() == "deploy checklist"]
    assert len(twins) == 2
    for twin in twins:
        assert "duplicate_name" in twin["issues"], twin


def test_a_skill_with_a_name_of_its_own_is_not_flagged(env):
    workshop.create_skill(name="Deploy checklist", instructions="one")
    workshop.create_skill(name="Release checklist", instructions="two")
    report = workshop.diagnose_skills()
    for row in report["skills"]:
        assert "duplicate_name" not in row["issues"], row


def test_the_warnings_are_the_skills_with_something_wrong(env):
    """``warning_count`` is the number of them, and ``warnings`` holds them."""
    workshop.create_skill(name="Empty one")
    workshop.create_skill(name="Fine one", instructions="read the diff")
    report = workshop.diagnose_skills()
    flagged = [r for r in report["skills"] if r["issues"]]
    assert report["warning_count"] == len(flagged)
    assert len(report["warnings"]) == report["warning_count"]
    assert all(row["issues"] for row in report["warnings"])


def test_a_workshop_without_skills_is_not_an_error(env):
    """Nothing to say is a clean answer with zeros."""
    for skill in workshop.list_skills():
        if not skill["built_in"]:
            workshop.delete_skill(str(skill["id"]))
    report = workshop.diagnose_skills()
    assert report["total_skills"] == 1  # the built-in one of the fixture
    assert isinstance(report["skills"], list)


def test_the_doctor_never_raises_whatever_the_budget_is(env):
    """A budget that cannot be used is not a crash of the analyzer."""
    for budget in (0, -1, -100, "many", None, 2.5, True):
        report = workshop.diagnose_skills(warn_tokens=budget)
        assert report["warn_tokens"] > 0, budget
        assert isinstance(report["skills"], list)


# -- 2. the API over the wire ------------------------------------------------

def test_the_route_of_the_doctor_is_registered():
    """The doctor answers on the shared registry, not in the if/elif."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    assert ("GET", "/api/skills/doctor") in set(router.registered())


def test_the_answer_of_the_doctor_over_http(server):
    status, body = _get(server, "/api/skills/doctor")
    assert status == 200, body
    assert body["ok"] is True
    for key in ("total_skills", "enabled_skills", "enabled_tokens", "total_tokens",
                "warn_tokens", "warning_count", "warnings", "skills"):
        assert key in body, key
    assert body["warn_tokens"] == workshop.DEFAULT_WARN_TOKENS


def test_the_doctor_sees_the_skills_of_the_workshop(server):
    workshop.create_skill(name="Deploy checklist", instructions="read the diff")
    status, body = _get(server, "/api/skills/doctor")
    assert status == 200
    names = set(row["name"] for row in body["skills"])
    assert "Deploy checklist" in names
    assert "code-review" in names


def test_the_budget_of_the_query_is_used(server):
    workshop.create_skill(name="Heavy one", instructions="x" * 4000)
    status, body = _get(server, "/api/skills/doctor?warn_tokens=10")
    assert status == 200
    assert body["warn_tokens"] == 10
    heavy = [r for r in body["skills"] if r["name"] == "Heavy one"]
    assert heavy and "heavy" in heavy[0]["issues"]


def test_a_budget_that_is_not_a_number_is_a_clean_400(server):
    for bad in ("many", "1.5", "1e3", "abc", "--5", "%20"):
        status, body = _get(server, "/api/skills/doctor?warn_tokens=" + bad)
        assert status == 400, (bad, status)
        assert body["ok"] is False
        assert body["error"]


def test_a_budget_of_zero_or_less_is_a_clean_400(server):
    for bad in ("0", "-1", "-100"):
        status, body = _get(server, "/api/skills/doctor?warn_tokens=" + bad)
        assert status == 400, (bad, status)
        assert body["ok"] is False
        assert body["error"]


def test_a_missing_budget_is_the_default_one(server):
    for path in ("/api/skills/doctor", "/api/skills/doctor?warn_tokens="):
        status, body = _get(server, path)
        assert status == 200, (path, status)
        assert body["warn_tokens"] == workshop.DEFAULT_WARN_TOKENS


def test_a_huge_budget_is_a_budget_and_not_an_error(server):
    status, body = _get(server, "/api/skills/doctor?warn_tokens=100000000")
    assert status == 200
    assert body["warn_tokens"] > 0


def test_the_doctor_is_local_only():
    """The skills of the owner are his: they do not travel."""
    status, body = _doctor(local=False)
    assert status == 403
    assert body["ok"] is False
    assert body["error"] == "local_only"


def test_the_other_methods_of_the_doctor_are_a_clean_404(server):
    """A method the doctor does not have is a 404 of the route with a JSON
    body, never a 500 of the server."""
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        status, body, ctype = _req(server, "/api/skills/doctor", method=method)
        assert status == 404, (method, status)
        assert ctype is not None and "json" in ctype
        text = body.decode("utf-8", "replace")
        assert not any(m in text for m in _ERROR_MARKERS), (method, text[:200])


# -- 3. Zero-500 -------------------------------------------------------------

SWEEP = (
    "", "1", "10", "1500", "100000", "0", "-1", "-99999",
    "abc", "1.5", "1e3", "0x10", "%20", "NaN", "Infinity",
    "1_000", "+5", "999999999999999999999999999999",
)


@pytest.mark.parametrize("budget", SWEEP)
def test_no_budget_makes_the_doctor_answer_with_a_server_error(server, budget):
    """A budget that a person typed wrong is a mistake of the caller: the
    doctor says so with a status and never with a traceback."""
    status, body, ctype = _req(server, "/api/skills/doctor?warn_tokens=" + budget)
    text = body.decode("utf-8", "replace")
    assert status in (200, 400), (budget, status, text[:200])
    assert status < 500
    assert not any(m in text for m in _ERROR_MARKERS), (budget, text[:300])
    assert ctype is not None and "json" in ctype
    data = json.loads(text)
    assert data["ok"] is (status == 200)


def test_the_sweep_of_the_doctor_never_crashes(server):
    """Every shape of the query at once: the answer is always a JSON one."""
    paths = (
        "/api/skills/doctor",
        "/api/skills/doctor?",
        "/api/skills/doctor?warn_tokens",
        "/api/skills/doctor?warn_tokens=",
        "/api/skills/doctor?warn_tokens=&&",
        "/api/skills/doctor?warn_tokens=1&warn_tokens=2",
        "/api/skills/doctor?other=1",
        "/api/skills/doctor?warn_tokens=%2B5",
        "/api/skills/doctor?warn_tokens=1%2C2",
    )
    for path in paths:
        status, body, _ctype = _req(server, path)
        text = body.decode("utf-8", "replace")
        assert status in (200, 400), (path, status, text[:200])
        assert not any(m in text for m in _ERROR_MARKERS), (path, text[:300])
        assert json.loads(text) is not None


def test_the_doctor_survives_a_storage_that_is_not_answering(monkeypatch):
    """A storage that breaks is an empty report, never a crash."""
    from ops_dashboard.skills import workshop as workshop_module

    def broken():
        raise sqlite3.OperationalError("the database is not there")

    monkeypatch.setattr(workshop_module, "list_skills", broken)
    report = workshop_module.diagnose_skills()
    assert report["total_skills"] == 0
    assert report["skills"] == []


# -- 4. the page: the button, the panel and the policy ------------------------

def test_the_page_has_the_button_and_the_panel_of_the_doctor():
    """The button lives in the header of the Skill Workshop."""
    for marker in ('id="wf-skill-doctor"', 'id="wf-skill-doctor-panel"',
                   'id="wf-doctor-tokens"', 'id="wf-doctor-warnings"',
                   'id="wf-doctor-skills"', 'id="wf-skill-doctor-list"'):
        assert marker in HTML, marker
    # The button is inside the section of the workshop.
    assert HTML.index('id="wf-workshop"') < HTML.index('id="wf-skill-doctor"')


def test_the_page_of_the_workflows_carries_no_inline_code():
    """The page is served with the strict policy of the server (script-src
    'self', style-src 'self'): no inline script, no inline handler, no
    inline style."""
    for match in re.finditer(r"<script(?![^>]*\bsrc=)[^>]*>", HTML, re.IGNORECASE):
        raise AssertionError("inline script: " + match.group(0))
    for match in re.finditer(r"\son[a-z]+\s*=", HTML, re.IGNORECASE):
        raise AssertionError("inline handler: " + match.group(0))
    for match in re.finditer(r"\sstyle\s*=", HTML, re.IGNORECASE):
        raise AssertionError("inline style: " + match.group(0))


def test_the_script_of_the_doctor_writes_no_inline_handler():
    """The markup the panel builds may not carry an inline handler either,
    and it may not write an inline style."""
    stripped = re.sub(r"^[ \t]*//.*$", "", JS, flags=re.M)
    for match in re.finditer(r"\son([a-z]{3,})\s*=\s*[\"']", stripped, re.IGNORECASE):
        raise AssertionError("inline handler: on" + match.group(1))
    for match in re.finditer(r"setAttribute\(\s*[\"']on[a-z]+[\"']", stripped, re.IGNORECASE):
        raise AssertionError("inline handler: " + match.group(0))
    for match in re.finditer(r"\.style\s*=", stripped):
        raise AssertionError("inline style: " + match.group(0))


def test_the_script_asks_the_doctor_of_the_server():
    """The panel is fed by the local API, in one request."""
    assert "'/api/skills/doctor'" in JS
    assert "loadDoctor" in JS
    assert "renderDoctor" in JS
    # And it says what happened when the answer is not there.
    assert "skills_doctor_failed" in JS


def test_the_button_of_the_doctor_opens_the_panel():
    """The button is a listener, not an inline handler: the panel opens and
    closes with it."""
    assert "wf-skill-doctor" in JS
    listener = "document.getElementById('wf-skill-doctor').addEventListener"
    assert listener in JS
    block = JS.split(listener)[1].split("});")[0]
    assert "toggleDoctorPanel" in block
    assert "toggleDoctorPanel" in JS


def test_the_styles_of_the_doctor_live_in_the_stylesheet():
    """The strict policy allows no inline style: the look is in the file."""
    for marker in (".wf-doctor", ".wf-doctor-list", ".wf-doctor-item",
                   ".wf-doctor-stats", "button#wf-skill-doctor"):
        assert marker in CSS, marker


def test_the_words_of_the_doctor_are_in_both_languages():
    """Every word of the doctor is written in English and in Spanish, and
    both fill the same placeholders."""
    en = json.loads((I18N / "workflows.en.json").read_text(encoding="utf-8"))["workflows"]
    es = json.loads((I18N / "workflows.es.json").read_text(encoding="utf-8"))["workflows"]
    for key in DOCTOR_WORDS:
        assert key in en, key
        assert key in es, key
        assert en[key].strip(), key
        assert es[key].strip(), key
        assert set(re.findall(r"\{(\w+)\}", en[key])) == set(re.findall(r"\{(\w+)\}", es[key])), key


def test_the_page_asks_for_words_that_exist():
    """A word that nobody wrote is shown as the key itself."""
    en = json.loads((I18N / "workflows.en.json").read_text(encoding="utf-8"))["workflows"]
    es = json.loads((I18N / "workflows.es.json").read_text(encoding="utf-8"))["workflows"]
    asked = set(re.findall(r"""data-i18n(?:-ph|-title|-label)?=["']([A-Za-z0-9_.-]+)["']""", HTML))
    asked = asked | set(re.findall(r"""\bt\(['"](workflows\.[A-Za-z0-9_.-]+)['"]""", JS))
    for key in sorted(asked):
        name = key.split(".")[-1]
        assert name in en, key
        assert name in es, key

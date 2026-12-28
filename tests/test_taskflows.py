"""The TaskFlows: the library, the API, the page and the two languages.

Task #273 adds the 1-click multi-step playbooks of /workflows (the
TaskFlows of OpenClaw and the autonomous Dots of ChatGPT): a curated
library of ten playbooks in five families, one click that writes a run,
and the recent runs of the page.

What is checked here:

* the library: ten templates, five families, the same shape in every one
  of them, the steps written in both languages, and the connectors that
  are really connectors of the app;
* the API: 200 for the library, for a run and for the recent runs; 400
  for a body that is not JSON, not an object, without a template, with a
  field that is not text or with a category that does not exist; 404 for
  a template that is not there. Never a 500: every one of those mistakes
  is a mistake of the caller, and the app says so in JSON;
* the page: the section of the TaskFlows, the pills of the families, the
  button of the run, and no inline code at all (the strict policy of the
  server allows none: no inline script, no inline style, no handler);
* the words: the two dictionaries have exactly the same keys and the same
  placeholders in them.

    pytest tests/test_taskflows.py -q
"""
from __future__ import annotations

import json
import re
import socket
import threading
import urllib.error
import urllib.request
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import taskflows

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

HTML = (WEB / "workflows.html").read_text(encoding="utf-8")
SCRIPT = (WEB / "workflows.js").read_text(encoding="utf-8")
STYLE = (WEB / "workflows.css").read_text(encoding="utf-8")

# The five families of the library.
CATEGORIES = ("engineering", "ops", "sales", "support", "executive")

# The words of the TaskFlows, in both languages.
TASKFLOW_WORDS = (
    "tf_title",
    "tf_sub",
    "tf_filter_label",
    "tf_cat_all",
    "tf_cat_engineering",
    "tf_cat_ops",
    "tf_cat_sales",
    "tf_cat_support",
    "tf_cat_executive",
    "tf_steps",
    "tf_connectors",
    "tf_run",
    "tf_running",
    "tf_runs_title",
    "tf_runs_empty",
    "tf_ran",
    "tf_failed",
    "tf_failed_load",
    "tf_no_match",
    "tf_showing",
)


def test_the_library_holds_ten_templates_in_five_families():
    assert len(taskflows.TASKFLOWS) == 10
    assert taskflows.CATEGORIES == CATEGORIES
    assert taskflows.categories() == list(CATEGORIES)


def test_every_family_holds_its_own_templates():
    """The pills of the page are the five families, and none of them is
    empty: a pill with no template in it is a pill that leads nowhere."""
    for category in CATEGORIES:
        rows = taskflows.list_taskflows(category)
        assert rows, category
        for template in rows:
            assert template.category == category


def test_every_template_has_the_same_shape():
    """A template is a new entry and nothing else: the page, the API and
    the tests do not change when one is added."""
    ids = [template.id for template in taskflows.TASKFLOWS]
    assert len(set(ids)) == len(ids), "two templates share an id"
    for template in taskflows.TASKFLOWS:
        assert template.id and template.id.replace("_", "").isalnum(), template.id
        assert template.category in CATEGORIES, template.id
        assert template.name_en.strip() and template.name_es.strip(), template.id
        assert template.description_en.strip() and template.description_es.strip(), template.id
        assert len(template.steps) >= 3, template.id
        assert template.default_prompt.strip(), template.id
        for step in template.steps:
            assert isinstance(step, str) and step.strip(), template.id
        for connector in template.recommended_connectors:
            assert connector and connector == connector.strip().lower(), template.id


def test_every_template_is_written_in_both_languages():
    """A template that is only in one language is half a template: the
    person reads it in the language they chose."""
    for template in taskflows.TASKFLOWS:
        assert template.name_es != template.name_en, template.id
        assert template.description_es != template.description_en, template.id


def test_the_steps_are_the_same_number_in_the_two_languages():
    """The steps are what the person reads before pressing the button. A
    step without a sentence in their language is a step they cannot
    follow."""
    for template in taskflows.TASKFLOWS:
        assert len(template.steps_es) == len(template.steps), template.id
        for step in template.steps_es:
            assert isinstance(step, str) and step.strip(), template.id
        assert template.steps_es != template.steps, template.id


def test_the_steps_of_a_template_are_the_ones_of_its_language():
    template = taskflows.get_taskflow("lead_to_proposal")
    assert template is not None
    assert template.steps_for("en") == list(template.steps)
    assert template.steps_for("es") == list(template.steps_es)


def test_the_recommended_connectors_are_connectors_of_the_app():
    """A playbook that asks for a connector that does not exist is a
    playbook that cannot run."""
    from ops_dashboard import connector_registry, connectors_native, connectors_token

    connectors_token.load_all()
    connectors_native.load_all()
    known = set()
    for connector in connectors_token.base.all_connectors():
        known.add(connector.id)
    for spec in connector_registry.all_specs():
        known.add(spec.id)
    assert known, "the catalog of the connectors is empty"
    for template in taskflows.TASKFLOWS:
        for connector in template.recommended_connectors:
            assert connector in known, template.id + ": " + connector


def test_a_template_that_does_not_exist_is_not_there():
    assert taskflows.get_taskflow("nope") is None
    assert taskflows.get_taskflow("") is None
    assert taskflows.get_taskflow(None) is None


def test_the_body_fields_are_validated_before_anything_is_written():
    """A body that a person wrote wrong is a refusal of the module, never
    a row with a strange name in it."""
    with pytest.raises(taskflows.TaskFlowError):
        taskflows.valid_template_id(None)
    with pytest.raises(taskflows.TaskFlowError):
        taskflows.valid_template_id(42)
    with pytest.raises(taskflows.TaskFlowError):
        taskflows.valid_project_key(["a", 1])
    with pytest.raises(taskflows.TaskFlowError):
        taskflows.valid_project_key("not a key")
    with pytest.raises(taskflows.TaskFlowError):
        taskflows.valid_note(["a"])
    assert taskflows.valid_project_key(None) is None
    assert taskflows.valid_note(None) == ""
    assert taskflows.valid_template_id(" lead_to_proposal ") == "lead_to_proposal"


# ── the server of the tests ────────────────────────────────────────────────

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """The real handler on a real port, with a throwaway database."""
    data_dir = tmp_path_factory.mktemp("taskflows")
    db_path = data_dir / "taskflows.db"

    patch = pytest.MonkeyPatch()
    patch.setenv("CONDUCTLOOP_DB_PATH", str(db_path))
    patch.setenv("OPS_DATA_DIR", str(data_dir))

    from ops_dashboard import db
    from ops_dashboard.server import DashboardHandler

    patch.setattr(db, "DB_PATH", db_path)
    db.init_db()

    class _Quiet(DashboardHandler):
        def log_message(self, *_a):
            pass

    port = _free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _Quiet)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        patch.undo()


def _get(base: str, path: str) -> tuple[int, dict, object]:
    """(status, the JSON of the answer, the headers of the answer)."""
    request = urllib.request.Request(base + path)
    request.add_header("Accept-Language", "en")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8")), response.headers
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8")), exc.headers


def _post(base: str, path: str, payload=None) -> tuple[int, dict]:
    """A POST with a JSON body (a dict, or raw bytes for a broken body)."""
    if isinstance(payload, bytes):
        body = payload
    else:
        body = json.dumps(payload if payload is not None else dict()).encode("utf-8")
    headers = dict()
    headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base + path, data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


# ── the API ────────────────────────────────────────────────────────────────

def test_the_api_lists_the_library(server):
    status, body, _headers = _get(server, "/api/taskflows/templates")
    assert status == 200
    assert body["ok"] is True
    assert len(body["templates"]) == 10
    assert body["categories"] == list(CATEGORIES)
    assert [t["id"] for t in body["templates"]] == [t.id for t in taskflows.TASKFLOWS]


def test_the_api_sends_the_shape_the_page_needs(server):
    _status, body, _headers = _get(server, "/api/taskflows/templates")
    for template in body["templates"]:
        for key in ("id", "category", "name", "name_en", "name_es", "description",
                    "description_en", "description_es", "steps", "steps_es",
                    "recommended_connectors", "default_prompt"):
            assert key in template, template["id"] + ": " + key
        assert isinstance(template["steps"], list) and template["steps"]
        assert isinstance(template["recommended_connectors"], list)


def test_the_api_filters_by_family(server):
    for category in CATEGORIES:
        status, body, _headers = _get(server, "/api/taskflows/templates?category=" + category)
        assert status == 200
        assert body["templates"], category
        for template in body["templates"]:
            assert template["category"] == category


def test_the_api_refuses_a_family_that_does_not_exist(server):
    status, body, _headers = _get(server, "/api/taskflows/templates?category=nope")
    assert status == 400
    assert body["ok"] is False
    assert body["error"] == "bad_category"


def test_the_api_runs_a_template(server):
    status, body = _post(server, "/api/taskflows/run", dict(template_id="lead_to_proposal"))
    assert status == 200
    assert body["ok"] is True
    assert body["template_id"] == "lead_to_proposal"
    assert body["status"] == "queued"
    assert isinstance(body["run_id"], int) and body["run_id"] > 0
    assert body["steps"] == list(taskflows.get_taskflow("lead_to_proposal").steps)


def test_the_api_runs_a_template_with_a_project_and_a_note(server):
    status, body = _post(server, "/api/taskflows/run", dict(
        template_id="morning_health_check", project_key="acme", custom_note="the EU site"))
    assert status == 200
    assert body["ok"] is True
    assert body["project_key"] == "acme"
    assert body["custom_note"] == "the EU site"


def test_the_api_lists_the_recent_runs(server):
    status, body = _post(server, "/api/taskflows/run", dict(template_id="weekly_executive_brief"))
    assert status == 200
    run_id = body["run_id"]
    status, body, _headers = _get(server, "/api/taskflows/runs")
    assert status == 200
    assert body["ok"] is True
    assert body["runs"], "the run that was just written is not there"
    assert body["runs"][0]["run_id"] == run_id
    assert body["runs"][0]["template_id"] == "weekly_executive_brief"
    assert body["runs"][0]["status"] == "queued"


def test_the_api_says_when_there_is_no_run_yet(server):
    status, body, _headers = _get(server, "/api/taskflows/runs?limit=1")
    assert status == 200
    assert body["ok"] is True
    assert isinstance(body["runs"], list)


def test_the_api_refuses_a_template_that_does_not_exist(server):
    status, body = _post(server, "/api/taskflows/run", dict(template_id="nope"))
    assert status == 404
    assert body["ok"] is False
    assert body["error"] == "not_found"


def test_the_api_refuses_a_body_without_a_template(server):
    status, body = _post(server, "/api/taskflows/run", dict())
    assert status == 400
    assert body["ok"] is False
    assert body["error"]


@pytest.mark.parametrize("payload", [
    dict(template_id=42),
    dict(template_id=None),
    dict(template_id=""),
    dict(template_id="   "),
    dict(template_id="lead_to_proposal", project_key=7),
    dict(template_id="lead_to_proposal", project_key="not a key"),
    dict(template_id="lead_to_proposal", custom_note=["a"]),
    dict(template_id="lead_to_proposal", custom_note=3),
    dict(template_id="lead_to_proposal", custom_note="x" * 5000),
])
def test_the_api_never_answers_500_to_a_body_that_is_wrong(server, payload):
    """A body that a person wrote wrong is a mistake of the caller: the
    answer is a 400 (or a 404), never a 500 of the server."""
    status, body = _post(server, "/api/taskflows/run", payload)
    assert status in (400, 404), payload
    assert status != 500
    assert body["ok"] is False
    assert body["error"]


@pytest.mark.parametrize("payload", [
    b"not json at all",
    b"[1, 2, 3]",
    b'"a string"',
    b"null",
    b"",
    b"{}",
])
def test_the_api_never_answers_500_to_a_body_that_is_not_json(server, payload):
    status, body = _post(server, "/api/taskflows/run", payload)
    assert status in (400, 404), payload
    assert status != 500
    assert body["ok"] is False
    assert body["error"]


def test_the_routes_are_registered():
    from ops_dashboard.routing import router

    registered = set(router.registered())
    assert ("GET", "/api/taskflows/templates") in registered
    assert ("POST", "/api/taskflows/run") in registered
    assert ("GET", "/api/taskflows/runs") in registered


# ── the page ────────────────────────────────────────────────────────────────

class _Scan(HTMLParser):
    """What the policy of a page would have to allow or forbid."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.handlers: list[str] = []
        self.inline_scripts = 0
        self.inline_styles: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict()
        for name, value in attrs:
            a[name.lower()] = value or ""
        if tag == "script" and "src" not in a:
            self.inline_scripts += 1
        for name in a:
            if re.match(r"^on[a-z]+$", name):
                self.handlers.append(name)
            if name == "style":
                self.inline_styles.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)


def _scan(html: str) -> _Scan:
    scan = _Scan()
    scan.feed(html)
    return scan


def test_the_page_has_the_section_of_the_taskflows():
    """The section is in the page: the pills of the families, the cards of
    the playbooks and the list of the recent runs."""
    for marker in ("id=\"tf-filters\"", "id=\"tf-list\"", "id=\"tf-runs\"",
                   "data-tf-filter"):
        assert marker in HTML, marker
    # The button of a card is written by the script: the cards are built
    # there, because every playbook has its own steps.
    assert "data-tf-run" in SCRIPT


def test_the_page_ships_no_inline_code():
    """The strict policy of the server (script-src 'self', style-src 'self')
    allows no inline script, no inline style and no event handler."""
    scan = _scan(HTML)
    assert scan.inline_scripts == 0
    assert scan.handlers == []
    assert scan.inline_styles == []


def test_the_script_writes_no_inline_handler_either():
    """The markup the panels build may not carry an inline handler."""
    code = re.sub(r"^[ \t]*//.*$", "", SCRIPT, flags=re.M)
    assert re.search(r"\son[a-z]{3,}\s*=\s*[\"']", code, re.IGNORECASE) is None
    assert re.search(r"setAttribute\(\s*[\"']on[a-z]+[\"']", code, re.IGNORECASE) is None


def test_the_script_asks_the_local_server_for_the_taskflows():
    """The page talks to the three endpoints of the TaskFlows: the
    library, the run and the recent runs."""
    assert "/api/taskflows/templates" in SCRIPT
    assert "/api/taskflows/run" in SCRIPT
    assert "/api/taskflows/runs" in SCRIPT


def test_the_script_escapes_what_it_writes():
    """The names of the playbooks and their steps end up in innerHTML: they
    are escaped, or a title with a tag in it runs in the webview."""
    assert "const esc =" in SCRIPT
    assert "esc(localized(tf, 'name'))" in SCRIPT
    assert "esc(steps[i])" in SCRIPT


def test_the_styles_of_the_taskflows_are_in_the_stylesheet():
    """The strict policy allows no inline style, so the look of the
    section lives in workflows.css."""
    assert ".tf-" in STYLE
    assert "tf-card" in STYLE
    assert "tf-run" in STYLE


def test_the_page_answers_with_the_strict_policy(server):
    request = urllib.request.Request(server + "/workflows")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            status = response.status
            headers = response.headers
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        status = exc.code
        headers = exc.headers
        body = exc.read().decode("utf-8")
    assert status == 200
    policy = headers.get("Content-Security-Policy", "")
    assert "script-src 'self'" in policy
    assert "style-src 'self'" in policy
    assert "'unsafe-inline'" not in policy
    assert "tf-list" in body


# ── the two languages ──────────────────────────────────────────────────────

def _words(locale: str) -> dict:
    data = json.loads((I18N / ("workflows." + locale + ".json")).read_text(encoding="utf-8"))
    return data["workflows"]


def test_the_words_of_the_taskflows_are_in_both_languages():
    """A word in one language and not in the other is a word nobody reads:
    the panel shows the key itself."""
    en = _words("en")
    es = _words("es")
    for key in TASKFLOW_WORDS:
        assert key in en, key + " is only in Spanish"
        assert key in es, key + " is only in English"
        assert en[key].strip(), key + " is empty in English"
        assert es[key].strip(), key + " is empty in Spanish"


def test_the_two_languages_fill_the_same_placeholders():
    """A word that fills {n} in one language and not in the other shows the
    placeholder itself on the screen."""
    en = _words("en")
    es = _words("es")
    slots = re.compile(r"\{(\w+)\}")
    for key in TASKFLOW_WORDS:
        assert set(slots.findall(en[key])) == set(slots.findall(es[key])), key


def test_the_words_of_the_taskflows_are_translated():
    """The panel of the TaskFlows speaks the language of the person: the
    name of the section and the sentence of the run are not the same text
    in the two languages."""
    en = _words("en")
    es = _words("es")
    assert en["tf_title"] != es["tf_title"]
    assert en["tf_sub"] != es["tf_sub"]
    assert en["tf_run"] != es["tf_run"]


def test_the_words_of_the_taskflows_are_the_ones_the_page_uses():
    """Every word the page asks the translator for is in the dictionary."""
    for key in TASKFLOW_WORDS:
        assert "workflows." + key in HTML or "workflows." + key in SCRIPT, key

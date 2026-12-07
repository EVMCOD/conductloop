"""The Business Workflows catalog (/workflows): the registry, the API, the page.

Four things are checked here, and none of them touches the network:

* the catalog: the twenty workflows of the four families (sales, marketing,
  ops, product), the filter by family and the search;
* the prompt: the fields are poured into the template, the ones that are
  required are refused when they are missing, and the prompt that comes out
  is clean;
* the API: 200 for the list and for a rendered prompt, 400 for a field that
  is missing, 404 for a workflow that does not exist;
* the page: it answers 200 with the strict policy of the server, it ships no
  inline code, and its words are written in both languages.

    pytest tests/test_workflows.py -v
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

from ops_dashboard import workflows_catalog

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

# The seven workflows of Sales & Clients, in the order of the catalog.
SALES_WORKFLOWS = (
    "lead_prospector",
    "outreach_drafter",
    "followup_bot",
    "email_triage",
    "meeting_prep",
    "proposal_generator",
    "churn_detector",
)

# The five workflows of Marketing & Content, in the order of the catalog.
MARKETING_WORKFLOWS = (
    "content_factory",
    "competitor_radar",
    "seo_opportunities",
    "mentions_monitor",
    "content_repurposer",
)

# The four workflows of Admin & Operations, in the order of the catalog.
OPS_WORKFLOWS = (
    "invoice_extractor",
    "subscription_auditor",
    "contract_reviewer",
    "notes_to_tasks",
)

# The four workflows of Product & Business, in the order of the catalog.
PRODUCT_WORKFLOWS = (
    "morning_briefing",
    "uptime_monitor",
    "weekly_metrics_analyst",
    "website_qa_audit",
)

# The twenty workflows of the catalog, in the order they are shown.
ALL_WORKFLOWS = (
    SALES_WORKFLOWS + MARKETING_WORKFLOWS + OPS_WORKFLOWS + PRODUCT_WORKFLOWS
)

# The placeholder of a field that was not filled in.
NOT_SPECIFIED = "(not specified)"

# A placeholder left in a prompt: the name of a field between braces.
_LEFT_PLACEHOLDER = re.compile(r"\{[A-Za-z_][A-Za-z0-9_]*\}")


# ── the catalog ────────────────────────────────────────────────────────────

def test_the_catalog_holds_the_twenty_workflows_of_the_four_families():
    ids = [w.id for w in workflows_catalog.WORKFLOWS]
    assert ids == list(ALL_WORKFLOWS)
    assert len(workflows_catalog.WORKFLOWS) == 20


def test_every_family_holds_its_own_workflows():
    """The four families are there, and none of them is empty."""
    assert [w.id for w in workflows_catalog.list_workflows(category="sales")] == list(SALES_WORKFLOWS)
    assert [w.id for w in workflows_catalog.list_workflows(category="marketing")] == list(MARKETING_WORKFLOWS)
    assert [w.id for w in workflows_catalog.list_workflows(category="ops")] == list(OPS_WORKFLOWS)
    assert [w.id for w in workflows_catalog.list_workflows(category="product")] == list(PRODUCT_WORKFLOWS)


def test_every_workflow_has_the_same_shape():
    """A workflow is a new entry and nothing else: the page, the API and
    the tests do not change when one is added."""
    for workflow in workflows_catalog.WORKFLOWS:
        assert workflow.category in workflows_catalog.CATEGORIES
        assert workflow.title_en and workflow.title_es
        assert workflow.description_en and workflow.description_es
        assert workflow.prompt_template.strip()
        assert workflow.inputs, workflow.id
        for field in workflow.inputs:
            assert field.name and field.name.isidentifier()
            assert field.label_en and field.label_es
            assert field.placeholder_en and field.placeholder_es
            assert isinstance(field.required, bool)


def test_every_workflow_is_written_in_both_languages():
    """A workflow that is only in one language is half a workflow: the
    person reads it in the language they chose."""
    for workflow in workflows_catalog.WORKFLOWS:
        assert workflow.title_en.strip() and workflow.title_es.strip(), workflow.id
        assert workflow.description_en.strip() and workflow.description_es.strip(), workflow.id
        assert workflow.title_es != workflow.title_en, workflow.id
        assert workflow.description_es != workflow.description_en, workflow.id
        for field in workflow.inputs:
            assert field.label_en.strip() and field.label_es.strip(), workflow.id
            assert field.placeholder_en.strip() and field.placeholder_es.strip(), workflow.id
            assert field.label_es != field.label_en, workflow.id
            assert field.placeholder_es != field.placeholder_en, workflow.id


def test_every_field_of_a_workflow_is_used_by_its_prompt():
    """A field that the prompt never mentions is a field the person fills
    in for nothing."""
    for workflow in workflows_catalog.WORKFLOWS:
        mentioned = set(re.findall(r"[{]([A-Za-z_][A-Za-z0-9_]*)[}]", workflow.prompt_template))
        for field in workflow.inputs:
            assert field.name in mentioned, (workflow.id, field.name)


def test_the_ids_of_the_catalog_are_unique():
    ids = [w.id for w in workflows_catalog.WORKFLOWS]
    assert len(ids) == len(set(ids))


def test_the_filter_narrows_the_catalog_to_one_family():
    assert len(workflows_catalog.list_workflows(category="sales")) == 7
    assert len(workflows_catalog.list_workflows(category="marketing")) == 5
    assert len(workflows_catalog.list_workflows(category="ops")) == 4
    assert len(workflows_catalog.list_workflows(category="product")) == 4
    # The families do not leak into each other.
    for category in workflows_catalog.CATEGORIES:
        for workflow in workflows_catalog.list_workflows(category=category):
            assert workflow.category == category


def test_the_search_finds_the_workflows_by_name_and_description():
    found = [w.id for w in workflows_catalog.list_workflows(q="proposal")]
    assert found == ["proposal_generator"]
    # The search is in both languages: the person searches for what they read.
    assert [w.id for w in workflows_catalog.list_workflows(q="propuesta")] == ["proposal_generator"]
    assert workflows_catalog.list_workflows(q="a workflow that is not there") == []


def test_the_search_reaches_every_family():
    """The search is in both languages, and it finds a workflow in each
    one of the four families."""
    assert [w.id for w in workflows_catalog.list_workflows(q="newsletter")] == ["content_factory"]
    assert [w.id for w in workflows_catalog.list_workflows(q="facturas")] == ["invoice_extractor"]
    assert [w.id for w in workflows_catalog.list_workflows(q="briefing")] == ["morning_briefing"]
    assert [w.id for w in workflows_catalog.list_workflows(q="radar")] == ["competitor_radar"]
    assert [w.id for w in workflows_catalog.list_workflows(q="uptime")] == ["uptime_monitor"]


def test_the_search_and_the_filter_can_be_combined():
    found = [w.id for w in workflows_catalog.list_workflows(category="sales", q="drafter")]
    assert found == ["outreach_drafter", "followup_bot"]
    found = [w.id for w in workflows_catalog.list_workflows(category="product", q="audit")]
    assert found == ["website_qa_audit"]


def test_the_counts_describe_every_family():
    counts = workflows_catalog.workflow_counts()
    assert counts["all"] == 20
    assert counts["sales"] == 7
    assert counts["marketing"] == 5
    assert counts["ops"] == 4
    assert counts["product"] == 4


def test_one_workflow_is_found_by_its_id():
    workflow = workflows_catalog.get_workflow("email_triage")
    assert workflow is not None
    assert workflow.id == "email_triage"
    assert workflows_catalog.get_workflow("there_is_no_such_workflow") is None


def test_the_workflow_speaks_in_both_languages():
    workflow = workflows_catalog.get_workflow("lead_prospector")
    assert workflow is not None
    assert workflow.title("en") == workflow.title_en
    assert workflow.title("es") == workflow.title_es
    assert workflow.description("en") == workflow.description_en
    assert workflow.description("es") == workflow.description_es


# ── the prompt ─────────────────────────────────────────────────────────────

def test_the_prompt_pours_the_fields_into_the_template():
    prompt = workflows_catalog.render_workflow_prompt(
        "outreach_drafter",
        {"prospect": "Alex Turner, Northwind", "context": "they run the same stack"},
    )
    assert "Alex Turner, Northwind" in prompt
    assert "they run the same stack" in prompt
    assert not _LEFT_PLACEHOLDER.search(prompt)


def test_an_empty_optional_field_says_that_it_is_empty():
    prompt = workflows_catalog.render_workflow_prompt("outreach_drafter", {"prospect": "Alex Turner"})
    assert NOT_SPECIFIED in prompt
    # The prompt is clean: no hole where the field was.
    assert "  \n" not in prompt
    assert "\n\n\n" not in prompt


def test_a_missing_required_field_is_refused():
    with pytest.raises(workflows_catalog.MissingInputs) as excinfo:
        workflows_catalog.render_workflow_prompt("outreach_drafter", {"context": "something"})
    assert excinfo.value.fields == ["prospect"]
    assert excinfo.value.code == "missing_inputs"


def test_a_field_that_is_only_spaces_is_not_filled_in():
    with pytest.raises(workflows_catalog.MissingInputs):
        workflows_catalog.render_workflow_prompt("outreach_drafter", {"prospect": "   "})


def test_an_unknown_workflow_is_refused():
    with pytest.raises(workflows_catalog.UnknownWorkflow):
        workflows_catalog.render_workflow_prompt("there_is_no_such_workflow", {})


def test_every_workflow_can_be_rendered_with_its_own_fields():
    """The twenty workflows of the catalog write a prompt: none of them is
    a template that cannot be filled in."""
    for workflow in workflows_catalog.WORKFLOWS:
        values = {field.name: "value of " + field.name for field in workflow.inputs}
        prompt = workflows_catalog.render_workflow_prompt(workflow.id, values)
        assert prompt.strip()
        assert NOT_SPECIFIED not in prompt
        assert not _LEFT_PLACEHOLDER.search(prompt)


def test_a_workflow_of_another_family_also_refuses_a_missing_field():
    """The rule is the same in the four families: a required field that is
    not filled in is a refusal, not a prompt about nothing."""
    with pytest.raises(workflows_catalog.MissingInputs) as excinfo:
        workflows_catalog.render_workflow_prompt("invoice_extractor", {"currency": "EUR"})
    assert excinfo.value.fields == ["invoices"]


# ── the server of the tests ───────────────────────────────────────────────

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """The real handler on a real port, with a throwaway database."""
    data_dir = tmp_path_factory.mktemp("workflows")
    db_path = data_dir / "workflows.db"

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


def _post(base: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
    body = json.dumps(payload or {}).encode("utf-8")
    request = urllib.request.Request(
        base + path, data=body, method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _page(base: str, path: str) -> tuple[int, str, object]:
    """(status, the HTML of the answer, the headers of the answer)."""
    request = urllib.request.Request(base + path)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read().decode("utf-8", "replace"), response.headers
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace"), exc.headers


# ── the API ────────────────────────────────────────────────────────────────

def test_the_api_lists_the_catalog(server):
    status, body, _headers = _get(server, "/api/workflows")
    assert status == 200
    assert body["ok"] is True
    assert [w["id"] for w in body["workflows"]] == list(ALL_WORKFLOWS)
    assert body["counts"]["all"] == 20


def test_the_api_sends_the_shape_the_page_needs(server):
    _status, body, _headers = _get(server, "/api/workflows")
    for workflow in body["workflows"]:
        assert set(workflow) >= {
            "id", "category", "title", "description", "inputs", "required", "target_route",
        }
        for field in workflow["inputs"]:
            assert set(field) >= {
                "name", "label", "placeholder", "required", "label_en", "label_es",
                "placeholder_en", "placeholder_es",
            }


def test_the_api_sends_both_languages_of_every_workflow(server):
    """The page repaints itself when the language changes: the API has to
    carry the two languages of every workflow and every field."""
    _status, body, _headers = _get(server, "/api/workflows")
    assert len(body["workflows"]) == 20
    for workflow in body["workflows"]:
        assert workflow["title_en"].strip() and workflow["title_es"].strip(), workflow["id"]
        assert workflow["description_en"].strip() and workflow["description_es"].strip(), workflow["id"]
        assert workflow["title_es"] != workflow["title_en"], workflow["id"]
        assert workflow["description_es"] != workflow["description_en"], workflow["id"]
        for field in workflow["inputs"]:
            assert field["label_en"].strip() and field["label_es"].strip(), workflow["id"]
            assert field["placeholder_en"].strip() and field["placeholder_es"].strip(), workflow["id"]
            assert field["label_es"] != field["label_en"], workflow["id"]
            assert field["placeholder_es"] != field["placeholder_en"], workflow["id"]


def test_the_api_filters_by_family_and_searches(server):
    for category, expected in (
        ("sales", SALES_WORKFLOWS),
        ("marketing", MARKETING_WORKFLOWS),
        ("ops", OPS_WORKFLOWS),
        ("product", PRODUCT_WORKFLOWS),
    ):
        status, body, _headers = _get(server, "/api/workflows?category=" + category)
        assert status == 200
        assert [w["id"] for w in body["workflows"]] == list(expected)

    status, body, _headers = _get(server, "/api/workflows?q=proposal")
    assert status == 200
    assert [w["id"] for w in body["workflows"]] == ["proposal_generator"]

    status, body, _headers = _get(server, "/api/workflows?category=product&q=audit")
    assert status == 200
    assert [w["id"] for w in body["workflows"]] == ["website_qa_audit"]


def test_the_api_refuses_a_family_that_does_not_exist(server):
    status, body, _headers = _get(server, "/api/workflows?category=nope")
    assert status == 400
    assert body["ok"] is False
    assert body["error"] == "bad_category"


def test_the_api_renders_the_prompt_of_a_workflow(server):
    status, body = _post(server, "/api/workflows/outreach_drafter/render", {
        "values": {"prospect": "Alex Turner, Northwind"},
    })
    assert status == 200
    assert body["ok"] is True
    assert body["workflow_id"] == "outreach_drafter"
    assert body["title"]
    assert "Alex Turner, Northwind" in body["prompt"]
    assert not _LEFT_PLACEHOLDER.search(body["prompt"])


def test_the_api_refuses_a_field_that_is_missing(server):
    status, body = _post(server, "/api/workflows/outreach_drafter/render", {"values": {}})
    assert status == 400
    assert body["ok"] is False
    assert body["error"] == "missing_inputs"
    assert body["fields"] == ["prospect"]


def test_the_api_renders_every_workflow_of_the_catalog(server):
    """The twenty workflows write a prompt through the API: none of them
    is a template that cannot be filled in, and none of them leaves a
    placeholder behind."""
    for workflow in workflows_catalog.WORKFLOWS:
        values = {field.name: "value of " + field.name for field in workflow.inputs}
        status, body = _post(
            server, "/api/workflows/" + workflow.id + "/render", {"values": values},
        )
        assert status == 200, workflow.id
        assert body["ok"] is True, workflow.id
        assert body["workflow_id"] == workflow.id
        assert body["title"]
        assert body["prompt"].strip(), workflow.id
        assert NOT_SPECIFIED not in body["prompt"], workflow.id
        assert not _LEFT_PLACEHOLDER.search(body["prompt"]), workflow.id


def test_the_api_answers_404_for_a_workflow_that_does_not_exist(server):
    status, body = _post(server, "/api/workflows/nope/render", {"values": {}})
    assert status == 404
    assert body["ok"] is False
    assert body["error"] == "not_found"


def test_the_api_speaks_the_language_of_the_request(server):
    request = urllib.request.Request(server + "/api/workflows")
    request.add_header("Accept-Language", "es")
    with urllib.request.urlopen(request, timeout=10) as response:
        body = json.loads(response.read().decode("utf-8"))
    workflow = body["workflows"][0]
    assert workflow["title"] == workflow["title_es"]
    assert workflow["title"] != workflow["title_en"]


# ── the page ───────────────────────────────────────────────────────────────

def test_the_page_answers_with_a_document(server):
    status, html, headers = _page(server, "/workflows")
    assert status == 200
    assert "<html" in html.lower()
    assert "</html>" in html.lower()
    assert "<title" in html.lower()
    assert "Traceback (most recent call last)" not in html


def test_the_page_is_served_with_the_strict_policy(server):
    _status, _html, headers = _page(server, "/workflows")
    policy = headers.get("Content-Security-Policy") or ""
    assert "script-src 'self'" in policy
    assert "style-src 'self'" in policy
    assert "unsafe-inline" not in policy


def test_the_assets_of_the_page_are_served(server):
    for asset in ("/workflows.js", "/workflows.css"):
        status, _body, headers = _page(server, asset)
        assert status == 200, asset
        assert headers.get("Content-Type"), asset


class _Scan(HTMLParser):
    """What a strict page may not carry: an inline script, an inline style
    or an event handler."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.inline_scripts = 0
        self.style_attrs = 0
        self.handlers: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "script" and "src" not in a:
            self.inline_scripts += 1
        for key in a:
            if key.startswith("on"):
                self.handlers.append(key)
            elif key == "style":
                self.style_attrs += 1


def test_the_page_ships_no_inline_code():
    """The strict policy of the server (script-src 'self', style-src 'self')
    allows none of it: the script is workflows.js and the styles are
    workflows.css."""
    scanner = _Scan()
    scanner.feed((WEB / "workflows.html").read_text(encoding="utf-8"))
    assert scanner.inline_scripts == 0
    assert scanner.style_attrs == 0
    assert scanner.handlers == []


def test_the_script_of_the_page_ships_no_inline_code():
    source = (WEB / "workflows.js").read_text(encoding="utf-8")
    # No inline style attribute and no event handler written in the script.
    assert not re.search(r"""\sstyle\s*=\s*["']""", source)
    assert not re.search(r"""setAttribute\(\s*["'](?:style|on)""", source)
    assert "eval(" not in source


# ── the words of the page ──────────────────────────────────────────────────

def _words(locale: str) -> dict:
    data = json.loads((I18N / f"workflows.{locale}.json").read_text(encoding="utf-8"))
    return data["workflows"]


def test_both_languages_say_the_same_words():
    """A word in one language and not in the other is English in a panel
    that was supposed to speak something else."""
    assert set(_words("en")) == set(_words("es"))


def test_every_word_of_the_page_is_written_in_both_languages():
    """A word that is not in the dictionary is shown as the key itself."""
    html = (WEB / "workflows.html").read_text(encoding="utf-8")
    script = (WEB / "workflows.js").read_text(encoding="utf-8")
    keys = set(re.findall(r"""data-i18n(?:-ph|-title|-label)?\s*=\s*["']([A-Za-z0-9_.-]+)["']""", html))
    keys |= set(re.findall(r"""\bt\(\s*["']([A-Za-z0-9_.-]+)["']""", script))
    keys = {key for key in keys if key.startswith("workflows.")}
    assert keys, "the page asks for no word at all"
    for locale in ("en", "es"):
        words = _words(locale)
        missing = sorted(key for key in keys if key.split(".", 1)[1] not in words)
        assert not missing, f"{locale}: {missing}"


def test_the_words_of_the_page_come_from_the_dictionary():
    """The script writes its words through the translator, so the page
    repaints itself when the person changes the language. The page marks
    its own words for the translator too (the English inside the elements
    is only the fallback, until the dictionary arrives)."""
    script = (WEB / "workflows.js").read_text(encoding="utf-8")
    for word in ("Loading…", "Reset filters", "No workflows yet.", "Copy prompt"):
        assert word not in script, word
    html = (WEB / "workflows.html").read_text(encoding="utf-8")
    for key in ("workflows.loading", "workflows.reset_filters", "workflows.copy"):
        assert key in html, key


# ── the live tools of the drawer ────────────────────────────────────────────
# Two of the workflows of the catalog need something that the prompt cannot
# know: how the website answers right now (the check of a URL) and what is
# in the inbox (the preview of the triage). The drawer of the workflow
# carries them, and they ask the local server — no model, no cost.

# The words of the panel of the drawer, in both languages.
LIVE_WORDS = (
    "live_title", "live_url_label", "live_url_ph", "live_check", "live_checking",
    "live_inbox", "live_inbox_loading", "live_url_missing", "live_check_failed",
    "live_status", "live_latency", "live_warnings", "live_no_warnings",
    "live_no_subject", "live_inbox_not_configured", "live_inbox_configure",
    "live_inbox_failed", "live_inbox_empty",
    "live_warn_missing_title", "live_warn_missing_meta_description",
    "live_warn_slow_response", "live_warn_http_error",
    "live_err_bad_url", "live_err_bad_scheme", "live_err_credentials_refused",
    "live_err_dns_failed", "live_err_host_not_public", "live_err_url_too_long",
    "live_err_timeout", "live_err_tls_error", "live_err_network_error",
    "live_err_bad_response", "live_err_fetch_failed", "live_err_redirect_blocked",
    "live_cat_urgent", "live_cat_client", "live_cat_invoice", "live_cat_noise",
)


def test_the_drawer_carries_the_panel_of_the_live_tools():
    """The panel is in the page, hidden: it only shows for the workflows
    that have one of the tools."""
    html = (WEB / "workflows.html").read_text(encoding="utf-8")
    for element_id in ("wf-live", "wf-live-url", "wf-live-check",
                       "wf-live-inbox", "wf-live-result"):
        assert f'id="{element_id}"' in html, element_id
    assert re.search(r'id="wf-live"[^>]*hidden', html), "the panel starts visible"


def test_the_live_tools_ask_the_local_server():
    """The check of a URL and the preview of the inbox are the two doors
    of the local server, and the drawer uses both."""
    script = (WEB / "workflows.js").read_text(encoding="utf-8")
    assert "/api/workflows/check-url" in script
    assert "/api/email/inbox?limit=10" in script
    # The tools belong to the workflows that need them.
    for workflow_id in ("uptime_monitor", "website_qa_audit", "email_triage"):
        assert workflow_id in script, workflow_id


def test_the_live_tools_speak_in_both_languages():
    """A word of the panel that is not in the dictionary is shown as the
    key itself."""
    for locale in ("en", "es"):
        words = _words(locale)
        missing = sorted(word for word in LIVE_WORDS if not words.get(word))
        assert not missing, f"{locale}: {missing}"

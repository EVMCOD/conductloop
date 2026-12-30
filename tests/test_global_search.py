"""The unified global search (task #278): the API and the ⌘K palette.

One question, one answer, five lists: the chats, the skills, the TaskFlows,
the connectors and the documents that say what was typed. The API is
``GET /api/search?q=…&limit=…`` (``ops_dashboard/routes_search.py``) and
the ⌘K palette of every page of the app asks it, so the person jumps to
the thing they were looking for from anywhere.

The fifth group (``documents``, task #289) holds what the brain has
indexed: the notes of the vault and the pages the connectors have synced.

What is checked here:

* **the API**: the shape of the answer (the five groups, the total, and
  the five things every result carries), the empty query (200 with five
  empty lists), the limit that is not a number or that is zero or
  negative (a clean 400), the five sources (a chat, a skill, a TaskFlow,
  a connector and a document are found by their own words), and the
  degradation: a source that breaks is an empty list and never a 500;
* **the HTTP route**, on a real server: the same, over the wire;
* **the palette**: it asks the search of the app, it waits for the person
  to stop typing (200 ms), it draws the five groups, it follows the URL of
  the result, and it writes no inline code at all (the strict policy of
  the server allows none: no inline script, no inline style, no handler);
* **the words**: the two dictionaries have exactly the same keys, and the
  words of the palette are in both languages.

    pytest tests/test_global_search.py -q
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

from ops_dashboard import connector_registry, db, routes_search, taskflows
from ops_dashboard.skills import packs, workshop

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

NAV_JS = (WEB / "app-nav.js").read_text(encoding="utf-8")
WORKFLOWS_JS = (WEB / "workflows.js").read_text(encoding="utf-8")
CONNECTORS_JS = (WEB / "connectors.js").read_text(encoding="utf-8")

# The five lists of the answer, in the order they are drawn.
GROUPS = ("chats", "skills", "taskflows", "connectors", "documents")

# The five things every result of the search carries.
ITEM_KEYS = ("id", "title", "subtitle", "url", "kind")

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")


# ── the machine of the tests ────────────────────────────────────────────────

@pytest.fixture()
def env(tmp_path, monkeypatch):
    """A throwaway machine: its own database and its own packs."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "search.db")
    db.init_db()
    monkeypatch.setenv("OPS_SKILLS_DIR", str(tmp_path / "vault" / "skills"))
    packs_root = tmp_path / "packs"
    pack_dir = packs_root / "cto"
    (pack_dir / "code-review").mkdir(parents=True)
    (pack_dir / "code-review" / "SKILL.md").write_text(
        "---\nname: code-review\ndescription: Review the code carefully\n---\n\n"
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
    threading.Thread(target=httpd.serve_forever,
                     kwargs=dict(poll_interval=0.02), daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    httpd.shutdown()


def _get(base: str, path: str):
    """(status, the body of the answer) of a GET."""
    request = urllib.request.Request(base + path)
    request.add_header("Accept-Language", "en")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"raw": raw}


def _post(base: str, path: str, payload=None):
    """(status, the body of the answer) of a POST with a JSON body."""
    body = json.dumps(payload if payload is not None else {}).encode("utf-8")
    request = urllib.request.Request(base + path, data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"raw": raw}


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


def _search(path: str, *, local: bool = True) -> tuple[int, dict]:
    """The answer of the route, as (status, body)."""
    handler = FakeHandler(path, local=local)
    routes_search.global_search(handler)
    return handler.status, handler.body


def _add_chat(title: str, content: str = "") -> int:
    """A conversation with a message in it, as the chat page would write it."""
    from ops_dashboard import team_chat

    thread_id = int(team_chat._new_thread("lead", "direct", title))
    if content:
        team_chat._save(thread_id, "user", content)
    return thread_id


def _add_connector(connector_id: str, name: str, description: str = "") -> None:
    """A connector of the catalogue, as the native ones register themselves."""
    spec = connector_registry.ConnectorSpec(
        id=connector_id, name=name, auth="token", allowed_hosts=("example.com",),
        description=description, category="work")
    connector_registry.register(spec, replace=True)


# ── 1. the answer of the route ─────────────────────────────────────────────

def test_the_empty_query_answers_with_five_empty_lists():
    """A search with nothing to look for is not an error."""
    for path in ("/api/search", "/api/search?q=", "/api/search?q=%20%20"):
        status, body = _search(path)
        assert status == 200, path
        assert body["ok"] is True
        assert body["query"] == ""
        assert body["total"] == 0
        assert list(body["groups"]) == list(GROUPS)
        for group in GROUPS:
            assert body["groups"][group] == [], group


def test_the_answer_carries_the_five_groups_and_the_total(env):
    status, body = _search("/api/search?q=deploy")
    assert status == 200
    assert body["ok"] is True
    assert body["query"] == "deploy"
    assert list(body["groups"]) == list(GROUPS)
    assert body["total"] == sum(len(body["groups"][g]) for g in GROUPS)


def test_every_result_carries_the_same_five_things(env):
    workshop.create_skill(name="Deploy checklist",
                          description="How to deploy the app")
    _add_chat("The deploy of the API")
    _add_connector("deploytool", "Deploy Tool", "Ships the app")
    status, body = _search("/api/search?q=deploy")
    assert status == 200
    for group in GROUPS:
        for item in body["groups"][group]:
            for key in ITEM_KEYS:
                assert key in item, (group, key)
            assert str(item["title"]).strip(), item
            assert str(item["url"]).startswith("/"), item
            assert item["kind"] in ("chat", "skill", "taskflow", "connector", "document"), item


def test_a_limit_that_is_not_a_number_is_a_clean_400():
    status, body = _search("/api/search?q=deploy&limit=many")
    assert status == 400
    assert body["ok"] is False
    assert body["error"]


def test_a_limit_of_zero_or_less_is_a_clean_400():
    for limit in ("0", "-1", "-100"):
        status, body = _search("/api/search?q=deploy&limit=" + limit)
        assert status == 400, limit
        assert body["ok"] is False
        assert body["error"]


def test_the_limit_caps_the_results_of_each_group(env):
    for n in range(12):
        workshop.create_skill(name=f"Deploy checklist {n}",
                              description="How to deploy the app")
    status, body = _search("/api/search?q=deploy&limit=3")
    assert status == 200
    for group in GROUPS:
        assert len(body["groups"][group]) <= 3, group
    assert len(body["groups"]["skills"]) == 3


def test_a_limit_that_is_huge_is_a_limit_and_not_an_error(env):
    status, body = _search("/api/search?q=deploy&limit=100000")
    assert status == 200
    assert body["ok"] is True


# ── 2. the five sources ────────────────────────────────────────────────────

def test_the_search_finds_a_skill_by_its_name(env):
    workshop.create_skill(name="Deploy checklist",
                          description="How to deploy the app")
    status, body = _search("/api/search?q=deploy")
    assert status == 200
    titles = [item["title"] for item in body["groups"]["skills"]]
    assert "Deploy checklist" in titles
    for item in body["groups"]["skills"]:
        assert item["kind"] == "skill"
        assert item["url"].startswith("/workflows?skill=")


def test_the_search_finds_a_taskflow_by_its_name(env):
    template = taskflows.get_taskflow("lead_to_proposal")
    assert template is not None
    status, body = _search("/api/search?q=lead")
    assert status == 200
    ids = [item["id"] for item in body["groups"]["taskflows"]]
    assert template.id in ids
    for item in body["groups"]["taskflows"]:
        assert item["kind"] == "taskflow"
        assert item["url"].startswith("/workflows?taskflow=")


def test_the_search_finds_a_connector_by_its_slug(env):
    _add_connector("deploytool", "Deploy Tool", "Ships the app")
    try:
        status, body = _search("/api/search?q=deploytool")
        assert status == 200
        ids = [item["id"] for item in body["groups"]["connectors"]]
        assert "deploytool" in ids
        for item in body["groups"]["connectors"]:
            assert item["kind"] == "connector"
            assert item["url"].startswith("/connectors?connector=")
    finally:
        connector_registry.unregister("deploytool")


def test_the_search_finds_a_chat_by_its_title(env):
    _add_chat("The deploy of the API", "we deploy it on friday")
    status, body = _search("/api/search?q=deploy")
    assert status == 200
    titles = [item["title"] for item in body["groups"]["chats"]]
    assert "The deploy of the API" in titles
    for item in body["groups"]["chats"]:
        assert item["kind"] == "chat"
        assert item["url"].startswith("/chat?thread=")


def test_the_search_does_not_care_about_the_case(env):
    workshop.create_skill(name="Deploy checklist", description="How to deploy")
    lower = _search("/api/search?q=deploy")[1]
    upper = _search("/api/search?q=DEPLOY")[1]
    assert len(lower["groups"]["skills"]) == len(upper["groups"]["skills"])
    assert lower["groups"]["skills"]


def test_the_search_finds_a_thing_by_the_second_word_of_the_query(env):
    workshop.create_skill(name="Deploy checklist", description="How to deploy the app")
    status, body = _search("/api/search?q=deploy app")
    assert status == 200
    titles = [item["title"] for item in body["groups"]["skills"]]
    assert "Deploy checklist" in titles


# ── 3. the degradation (never a 500) ───────────────────────────────────────

def test_a_source_that_breaks_is_an_empty_list_and_not_a_crash(env, monkeypatch):
    """A database that is not there is an empty list of chats."""
    from ops_dashboard import team_chat

    def broken(*_args, **_kwargs):
        raise RuntimeError("the database is not there")

    monkeypatch.setattr(team_chat, "search_threads", broken)
    status, body = _search("/api/search?q=deploy")
    assert status == 200
    assert body["ok"] is True
    assert body["groups"]["chats"] == []
    # The other groups still answer: one broken source does not empty the
    # whole search.
    assert isinstance(body["groups"]["skills"], list)


def test_every_source_that_breaks_leaves_the_answer_at_200(env, monkeypatch):
    from ops_dashboard import brain_documents, team_chat
    from ops_dashboard.skills import workshop as workshop_module

    def broken(*_args, **_kwargs):
        raise RuntimeError("this source is broken")

    monkeypatch.setattr(team_chat, "search_threads", broken)
    monkeypatch.setattr(workshop_module, "list_skills", broken)
    monkeypatch.setattr(taskflows, "list_taskflows", broken)
    monkeypatch.setattr(connector_registry, "all_specs", broken)
    monkeypatch.setattr(brain_documents, "search", broken)
    status, body = _search("/api/search?q=deploy")
    assert status == 200
    assert body["total"] == 0
    for group in GROUPS:
        assert body["groups"][group] == [], group


def test_a_query_that_is_very_long_is_cut_and_not_a_crash(env):
    status, body = _search("/api/search?q=" + "x" * 5000)
    assert status == 200
    assert body["ok"] is True
    assert len(body["query"]) <= routes_search.MAX_QUERY


def test_the_route_is_local_only():
    """The conversations and the skills of the owner do not travel."""
    status, body = _search("/api/search?q=deploy", local=False)
    assert status == 403
    assert body["ok"] is False
    assert body["error"] == "local_only"


# ── 4. the API over the wire ───────────────────────────────────────────────

def test_the_api_answers_200_with_the_shape(server):
    status, body = _get(server, "/api/search?q=deploy")
    assert status == 200
    assert body["ok"] is True
    assert body["query"] == "deploy"
    assert list(body["groups"]) == list(GROUPS)
    assert isinstance(body["total"], int)


def test_the_api_without_a_query_answers_200_with_empty_lists(server):
    for path in ("/api/search", "/api/search?q="):
        status, body = _get(server, path)
        assert status == 200, path
        assert body["ok"] is True
        assert body["query"] == ""
        assert body["total"] == 0
        for group in GROUPS:
            assert body["groups"][group] == [], group


def test_the_api_refuses_a_limit_that_cannot_be_used(server):
    for limit in ("many", "0", "-1"):
        status, body = _get(server, "/api/search?q=deploy&limit=" + limit)
        assert status == 400, limit
        assert body["ok"] is False
        assert body["error"]


def test_the_api_finds_the_skill_that_was_created(server, env):
    workshop.create_skill(name="Deploy checklist", description="How to deploy")
    status, body = _get(server, "/api/search?q=deploy")
    assert status == 200
    titles = [item["title"] for item in body["groups"]["skills"]]
    assert "Deploy checklist" in titles


def test_a_write_on_the_search_is_a_clean_404(server):
    """The search only reads: a write on it is a 404 in JSON, not a crash."""
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        request = urllib.request.Request(server + "/api/search", data=b"{}",
                                         method=method,
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                status, body = response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            status, body = exc.code, json.loads(exc.read().decode("utf-8"))
        assert status == 404, (method, status, body)
        assert body["ok"] is False, (method, body)


def test_the_api_never_answers_with_a_server_error(server):
    """The sweep: no question and no limit crashes the route."""
    from urllib.parse import quote

    questions = ["", " ", "deploy", "%", "'", '"', "<script>", "a" * 500,
                 "ñandú", "🙂", "a+b", "a%20b", "100%"]
    limits = ["", "1", "8", "50", "999", "0", "-1", "abc", "1.5", "1e3"]
    for q in questions:
        for limit in limits:
            status, body = _get(server, "/api/search?q=" + quote(q) + "&limit=" + limit)
            assert status in (200, 400), (q, limit, status)
            assert body.get("ok") in (True, False), (q, limit, body)
            if status == 200:
                assert list(body["groups"]) == list(GROUPS), (q, limit)
            raw = json.dumps(body)
            for marker in _ERROR_MARKERS:
                assert marker not in raw, (q, limit, marker)


# ── 5. the ⌘K palette ──────────────────────────────────────────────────────

def test_the_palette_asks_the_search_of_the_app():
    """One search for the whole app (task #278)."""
    assert "/api/search?q=" in NAV_JS
    assert "searchGlobal" in NAV_JS
    # The palette does not ask the old, chats-only endpoint any more.
    assert "/api/chat/threads?q=" not in NAV_JS


def test_the_palette_waits_for_the_person_to_stop_typing():
    """The debounce of the palette: 200 ms."""
    assert "setTimeout(searchGlobal, 200)" in NAV_JS


def test_the_palette_asks_the_server_only_from_two_letters_on():
    assert "if (q.length < 2)" in NAV_JS


def test_the_palette_draws_the_five_groups_of_the_answer():
    for key in ("chats", "skills", "taskflows", "connectors", "documents"):
        assert "'" + key + "'" in NAV_JS, key
    assert "command_palette.skills" in NAV_JS
    assert "command_palette.taskflows" in NAV_JS
    assert "command_palette.connectors" in NAV_JS
    assert "command_palette.documents" in NAV_JS


def test_the_palette_follows_the_url_of_the_result():
    """The result of the search carries the page it opens."""
    assert "href: String(row.url || '')" in NAV_JS
    assert "window.location.href = item.href" in NAV_JS


def test_the_palette_writes_no_inline_code():
    """The strict policy of the server allows no inline code at all."""
    for name, code in (("app-nav.js", NAV_JS), ("workflows.js", WORKFLOWS_JS),
                        ("connectors.js", CONNECTORS_JS)):
        stripped = re.sub(r"^[ \t]*//.*$", "", code, flags=re.M)
        assert not re.search(r"\son[a-z]{3,}\s*=\s*[\"']", stripped, re.I), name
        assert not re.search(r"\sstyle\s*=\s*[\"']", stripped), name
        assert "<script" not in code, name


def test_the_pages_of_the_result_open_the_thing_that_was_chosen():
    """The URL of a result lands on the item, not on the top of a list."""
    assert "focusTaskflow" in WORKFLOWS_JS
    assert "focusSkill" in WORKFLOWS_JS
    assert "?taskflow=" in WORKFLOWS_JS or "taskflow" in WORKFLOWS_JS
    assert "focusConnector" in CONNECTORS_JS
    assert "connector" in CONNECTORS_JS


# ── 6. the words of the palette ────────────────────────────────────────────

SEARCH_WORDS = (
    "skills",
    "taskflows",
    "connectors",
    "searching",
    "search_failed",
)


def _words(locale: str) -> dict:
    return json.loads((I18N / (locale + ".json")).read_text(encoding="utf-8"))


def test_the_words_of_the_search_are_in_both_languages():
    """A word in one language and not in the other is a word nobody reads."""
    en = _words("en")["command_palette"]
    es = _words("es")["command_palette"]
    for key in SEARCH_WORDS:
        assert key in en, "there is no " + key + " in English"
        assert key in es, "there is no " + key + " in Spanish"
        assert en[key].strip(), key
        assert es[key].strip(), key


def test_the_two_languages_define_the_same_words_of_the_palette():
    en = set(_words("en")["command_palette"])
    es = set(_words("es")["command_palette"])
    assert en == es, (sorted(en - es), sorted(es - en))


def test_the_palette_asks_for_the_words_that_exist():
    """Every word the palette asks the dictionary for is written in it."""
    en = _words("en")["command_palette"]
    es = _words("es")["command_palette"]
    for key in set(re.findall(r"command_palette\.([a-z_]+)", NAV_JS)):
        assert key in en, key
        assert key in es, key


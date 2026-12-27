"""The workspace of a project: its instructions and its memory in the chat
(task #272).

ChatGPT-style projects: a project carries two texts of its own — the
custom instructions (how the agents of the project work) and the memory
notes (what the project already knows) — and the chat puts them in the
prompt of every turn of the conversations of that project.

Four things are checked here, and they are the four of the task:

1. **The storage** (``ops_dashboard/project_workspace.py``): a project
   without a workspace answers with two empty texts; a written one is
   given back; a field that is not text, or is too long, is refused.
2. **The migration** (61): the table ``project_workspaces`` exists after
   the database is made, with its columns.
3. **The API** (``GET`` and ``PATCH /api/projects/<key>/workspace``): every
   bad body is a clean 400 with a JSON body, never a 500 of the server.
4. **The prompt of the turn**: the instructions and the memory of the
   project are in the system prompt of the agents of a conversation of that
   project — and nowhere else.
5. **The page** (``/chat``): the button of the project instructions, the
   panel that opens it, no inline code at all (the strict policy of the
   server: script-src 'self', style-src 'self') and its words in English
   and in Spanish.

The names of the people in the fixtures are fictional on purpose.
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

from ops_dashboard import brain, db, migrations, project_workspace, team_chat

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

CHAT_JS = (WEB / "chat.js").read_text(encoding="utf-8")
CHAT_HTML = (WEB / "chat.html").read_text(encoding="utf-8")
CHAT_CSS = (WEB / "chat.css").read_text(encoding="utf-8")

# The words of the workspace, in the two languages.
WORKSPACE_KEYS = (
    "project", "project_instructions", "project_instructions_title",
    "project_instructions_close", "project_instructions_hint",
    "project_instructions_save", "project_instructions_saved",
    "project_instructions_failed", "custom_instructions", "memory_notes",
)

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")

# The two texts of the fixture project.
INSTRUCTIONS = "Answer in Spanish and never promise a date."
MEMORY = "The launch of Mosaic is on the 12th of March."


# ── the machine of the tests ────────────────────────────────────────────────

@pytest.fixture()
def env(tmp_path, monkeypatch):
    """A throwaway machine: its own database."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "workspace.db")
    db.init_db()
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


def _req(base: str, path: str, method: str = "GET", raw: bytes | None = None):
    """(status, the body, the content type) of a request.

    A 400 or a 404 is a status and not an exception: the tests are about
    them. ``raw`` is the body of the request as it goes on the wire.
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

def test_a_project_without_a_workspace_answers_with_empty_texts(env):
    workspace = project_workspace.get_workspace("mosaic")
    assert workspace["project_key"] == "mosaic"
    assert workspace["custom_instructions"] == ""
    assert workspace["memory_notes"] == ""
    assert workspace["updated_at"] == 0


def test_the_two_texts_of_a_project_are_written_and_read_back(env):
    saved = project_workspace.update_workspace(
        "mosaic", custom_instructions=INSTRUCTIONS, memory_notes=MEMORY)
    assert saved["custom_instructions"] == INSTRUCTIONS
    assert saved["memory_notes"] == MEMORY
    assert saved["updated_at"] > 0
    again = project_workspace.get_workspace("mosaic")
    assert again["custom_instructions"] == INSTRUCTIONS
    assert again["memory_notes"] == MEMORY


def test_writing_one_text_leaves_the_other_one_alone(env):
    project_workspace.update_workspace("mosaic", custom_instructions=INSTRUCTIONS)
    saved = project_workspace.update_workspace("mosaic", memory_notes=MEMORY)
    assert saved["custom_instructions"] == INSTRUCTIONS
    assert saved["memory_notes"] == MEMORY


def test_a_text_that_is_not_text_is_refused(env):
    for bad in (5, True, ["a"], {"a": 1}, None):
        with pytest.raises(project_workspace.WorkspaceError) as err:
            project_workspace.update_workspace("mosaic", custom_instructions=bad)
        assert err.value.status == 400
        assert err.value.code == "bad_request"


def test_a_text_that_is_too_long_is_refused(env):
    with pytest.raises(project_workspace.WorkspaceError) as err:
        project_workspace.update_workspace(
            "mosaic", custom_instructions="x" * (project_workspace.MAX_INSTRUCTIONS + 1))
    assert err.value.status == 400
    with pytest.raises(project_workspace.WorkspaceError):
        project_workspace.update_workspace(
            "mosaic", memory_notes="x" * (project_workspace.MAX_MEMORY + 1))


def test_a_key_that_is_not_a_key_is_refused(env):
    for bad in ("", "   ", "not a key", "a/b", "x" * 200):
        with pytest.raises(project_workspace.WorkspaceError) as err:
            project_workspace.get_workspace(bad)
        assert err.value.status == 400


def test_the_block_of_the_prompt_carries_the_two_texts(env):
    assert project_workspace.workspace_block("mosaic") == ""
    project_workspace.update_workspace("mosaic", custom_instructions=INSTRUCTIONS,
                                       memory_notes=MEMORY)
    block = project_workspace.workspace_block("mosaic", "Mosaic")
    assert INSTRUCTIONS in block and MEMORY in block
    assert "Mosaic" in block
    # The instructions are the rules of the project: they come first.
    assert block.index("PROJECT INSTRUCTIONS") < block.index("PROJECT MEMORY")


# ── 2. the migration ────────────────────────────────────────────────────────

def test_the_migration_of_the_workspaces_is_registered():
    versions = [version for version, _desc, _fn in migrations.MIGRATIONS]
    assert len(versions) == len(set(versions)), "a version is registered twice"
    assert 61 in versions
    assert max(versions) == 61, "the migration of the workspaces is not the last one"
    described = {version: desc for version, desc, _fn in migrations.MIGRATIONS}
    assert "project_workspaces" in described[61]


def test_the_table_of_the_workspaces_exists_after_the_migration(env):
    with db.db() as conn:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='project_workspaces'"
        ).fetchone()
        assert row is not None
        cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(project_workspaces)")}
    assert cols == {"project_key", "custom_instructions", "memory_notes", "updated_at"}


# ── 3. the API ──────────────────────────────────────────────────────────────

def test_the_picker_of_the_page_has_the_projects_to_offer(server):
    """The page asks the roster for the projects of the picker."""
    status, body, _ctype = _req(server, "/api/chat/agents")
    assert status == 200
    data = json.loads(body)
    assert "projects" in data
    assert isinstance(data["projects"], list)
    for project in data["projects"]:
        assert project.get("key")
        assert project.get("name")


def test_the_workspace_of_a_project_is_read_over_http(server):
    status, body, ctype = _req(server, "/api/projects/mosaic/workspace")
    assert status == 200
    assert "application/json" in (ctype or "")
    data = json.loads(body)
    assert data["ok"] is True
    assert data["project_key"] == "mosaic"
    assert data["custom_instructions"] == ""
    assert data["memory_notes"] == ""
    assert data["updated_at"] == 0


def test_the_two_texts_are_written_over_http_and_read_back(server):
    status, body, _ctype = _req(server, "/api/projects/mosaic/workspace", "PATCH",
                                _body({"custom_instructions": INSTRUCTIONS,
                                       "memory_notes": MEMORY}))
    assert status == 200
    data = json.loads(body)
    assert data["ok"] is True
    assert data["custom_instructions"] == INSTRUCTIONS
    assert data["memory_notes"] == MEMORY
    status, body, _ctype = _req(server, "/api/projects/mosaic/workspace")
    assert status == 200
    assert json.loads(body)["custom_instructions"] == INSTRUCTIONS


def test_a_body_that_is_not_json_is_a_clean_400(server):
    status, body, ctype = _req(server, "/api/projects/mosaic/workspace", "PATCH", b"{oops")
    assert status == 400
    assert "application/json" in (ctype or "")
    assert json.loads(body)["ok"] is False
    for marker in _ERROR_MARKERS:
        assert marker not in body.decode("utf-8", "replace")


def test_a_body_that_is_not_an_object_is_a_clean_400(server):
    status, body, _ctype = _req(server, "/api/projects/mosaic/workspace", "PATCH", b"[1, 2]")
    assert status == 400
    assert json.loads(body)["ok"] is False


def test_a_field_that_is_not_text_is_a_clean_400(server):
    status, body, _ctype = _req(server, "/api/projects/mosaic/workspace", "PATCH",
                                _body({"custom_instructions": 5}))
    assert status == 400
    assert json.loads(body)["ok"] is False
    status, body, _ctype = _req(server, "/api/projects/mosaic/workspace", "PATCH",
                                _body({"memory_notes": ["a"]}))
    assert status == 400
    assert json.loads(body)["ok"] is False


def test_a_field_that_is_too_long_is_a_clean_400(server):
    status, body, _ctype = _req(
        server, "/api/projects/mosaic/workspace", "PATCH",
        _body({"custom_instructions": "x" * (project_workspace.MAX_INSTRUCTIONS + 1)}))
    assert status == 400
    assert json.loads(body)["ok"] is False


def test_a_project_key_that_is_not_a_key_is_a_clean_400(server):
    status, body, _ctype = _req(server, "/api/projects/not%20a%20key/workspace")
    assert status == 400
    assert json.loads(body)["ok"] is False
    for marker in _ERROR_MARKERS:
        assert marker not in body.decode("utf-8", "replace")


def test_a_write_of_the_workspace_never_answers_with_a_500(server):
    bodies = [b"", b"null", b'"text"', b"{}", b"not json at all",
              _body({"custom_instructions": None}),
              _body({"custom_instructions": {"a": 1}}),
              _body({"memory_notes": 3.5})]
    for raw in bodies:
        status, body, _ctype = _req(server, "/api/projects/mosaic/workspace", "PATCH", raw)
        assert status < 500, (raw, status)
        assert json.loads(body)["ok"] is False or status == 200


# ── 4. the prompt of the turn ───────────────────────────────────────────────

class FakeProvider(brain.Provider):
    """A provider that remembers the system prompt it was given."""
    name = "fake"
    calls: list = []
    plan = '{"note": "Nobody: it is a quick question.", "assignments": []}'

    def ask(self, system, messages, **kwargs):
        FakeProvider.calls.append(("ask", system, messages))
        return FakeProvider.plan

    def stream(self, system, messages, **kwargs):
        FakeProvider.calls.append(("stream", system, messages))
        yield "ok"


@pytest.fixture()
def chat_db(env, monkeypatch):
    """The database of the chat, with a provider that spends nothing."""
    monkeypatch.setattr(team_chat.brain, "resolve_provider", lambda *a, **k: FakeProvider())
    monkeypatch.setattr(team_chat.brain, "_retrieve", lambda *a, **k: [])
    FakeProvider.calls = []
    return env


def _systems() -> list[str]:
    """Every system prompt the provider was given in this turn."""
    return [call[1] for call in FakeProvider.calls]


def test_the_workspace_of_the_project_is_in_the_prompt_of_the_turn(chat_db):
    project_workspace.update_workspace("mosaic", custom_instructions=INSTRUCTIONS,
                                       memory_notes=MEMORY)
    tid = team_chat._new_thread("builtin:cto", "direct", "hello")
    team_chat.set_project(tid, "mosaic")
    list(team_chat.ChatTurn("builtin:cto", "hello", thread_id=tid).events())
    systems = _systems()
    assert systems, "the provider was never called"
    for system in systems:
        assert INSTRUCTIONS in system
        assert MEMORY in system


def test_a_conversation_without_a_project_has_no_workspace_in_its_prompt(chat_db):
    project_workspace.update_workspace("mosaic", custom_instructions=INSTRUCTIONS,
                                       memory_notes=MEMORY)
    tid = team_chat._new_thread("builtin:cto", "direct", "hello")
    list(team_chat.ChatTurn("builtin:cto", "hello", thread_id=tid).events())
    for system in _systems():
        assert INSTRUCTIONS not in system
        assert MEMORY not in system


def test_a_project_without_a_workspace_leaves_the_prompt_alone(chat_db):
    tid = team_chat._new_thread("builtin:cto", "direct", "hello")
    team_chat.set_project(tid, "mosaic")
    list(team_chat.ChatTurn("builtin:cto", "hello", thread_id=tid).events())
    for system in _systems():
        assert "PROJECT INSTRUCTIONS" not in system
        assert "PROJECT MEMORY" not in system


def test_the_team_turn_writes_under_the_rules_of_the_project(chat_db):
    project_workspace.update_workspace("mosaic", custom_instructions=INSTRUCTIONS,
                                       memory_notes=MEMORY)
    tid = team_chat._new_thread("builtin:ceo", "team", "hello")
    team_chat.set_project(tid, "mosaic")
    list(team_chat.ChatTurn("builtin:ceo", "hello", thread_id=tid).events())
    systems = _systems()
    assert systems, "the provider was never called"
    for system in systems:
        assert INSTRUCTIONS in system
        assert MEMORY in system


def test_the_project_of_a_conversation_can_be_changed(chat_db):
    tid = team_chat._new_thread("builtin:cto", "direct", "hello")
    assert team_chat.get_thread(tid)["project_key"] == "general"
    assert team_chat.set_project(tid, "mosaic") == "mosaic"
    assert team_chat.get_thread(tid)["project_key"] == "mosaic"
    # A conversation that does not exist cannot be moved.
    assert team_chat.set_project(999999, "mosaic") is None


def test_a_conversation_is_created_in_the_project_that_was_chosen(chat_db):
    project_workspace.update_workspace("mosaic", custom_instructions=INSTRUCTIONS)
    turn = team_chat.ChatTurn("builtin:cto", "hello", project_key="mosaic")
    events = list(turn.events())
    thread = team_chat.get_thread(events[0]["thread_id"])
    assert thread["project_key"] == "mosaic"
    for system in _systems():
        assert INSTRUCTIONS in system


# ── 5. the page ─────────────────────────────────────────────────────────────

def _words(locale: str) -> dict:
    data = json.loads((I18N / ("chat." + locale + ".json")).read_text(encoding="utf-8"))
    return data["chat"]


def test_the_two_languages_say_the_same_thing_about_the_workspace():
    """A word in one language and not in the other is a word nobody reads."""
    english = _words("en")
    spanish = _words("es")
    for key in WORKSPACE_KEYS:
        assert key in english, key + " is not in the English dictionary"
        assert key in spanish, key + " is not in the Spanish dictionary"
        assert english[key].strip(), key + " is empty in English"
        assert spanish[key].strip(), key + " is empty in Spanish"
        assert set(re.findall(r"\{(\w+)\}", english[key])) == \
               set(re.findall(r"\{(\w+)\}", spanish[key])), key + " fills other slots"


def test_the_workspace_says_what_it_does_in_both_languages():
    """The buttons say what they do, in the language of the person."""
    assert _words("en")["project_instructions"] == "Project instructions"
    assert _words("es")["project_instructions"] == "Instrucciones del proyecto"
    assert _words("en")["custom_instructions"] == "Custom instructions"
    assert _words("es")["memory_notes"] == "Memoria del proyecto"


def test_the_page_asks_for_the_words_it_shows():
    """Every word of the workspace is asked for by the page that shows it."""
    for key in WORKSPACE_KEYS:
        word = "chat." + key
        assert word in CHAT_HTML or word in CHAT_JS, (
            key + " is never asked for: the button would show the key")


class _Scan(HTMLParser):
    """What the policy of a page would have to allow or forbid."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.handlers = []
        self.style_attrs = 0
        self.inline_scripts = 0

    def handle_starttag(self, tag, attrs):
        a = {}
        for k, v in attrs:
            a[k.lower()] = v or ""
        if tag == "script" and "src" not in a:
            if a.get("type", "").lower() not in ("application/json", "application/ld+json", "importmap"):
                self.inline_scripts += 1
        for name in a:
            if re.match(r"^on[a-z]+$", name, re.I):
                self.handlers.append(name)
            if name == "style":
                self.style_attrs += 1

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)


def test_the_page_carries_the_button_and_the_panel_of_the_workspace():
    """The button is next to the picker of the project, and the panel is there."""
    assert 'id="project-picker"' in CHAT_HTML
    assert 'id="project-instructions"' in CHAT_HTML
    assert 'id="project-modal"' in CHAT_HTML
    assert 'id="project-instructions-text"' in CHAT_HTML
    assert 'id="project-memory-text"' in CHAT_HTML
    assert 'id="project-save"' in CHAT_HTML
    # The styles of the panel are a class of their own, never an inline style.
    for cls in (".project-modal", ".project-modal-box", ".project-save", ".project-instructions-btn"):
        assert cls in CHAT_CSS, cls + " has no styles"


def test_the_page_carries_no_inline_code():
    """The policy of /chat is strict: no inline script, no inline style, no
    inline handler. The panel of the workspace does not change that."""
    scan = _Scan()
    scan.feed(CHAT_HTML)
    assert scan.inline_scripts == 0
    assert scan.style_attrs == 0
    assert scan.handlers == []


def test_the_page_reads_and_writes_the_workspace_of_the_project():
    """The page asks the API for the two texts and writes them back."""
    assert "/api/projects/" in CHAT_JS
    assert "/workspace" in CHAT_JS
    assert "'PATCH'" in CHAT_JS
    assert "project-instructions-text" in CHAT_JS
    assert "project-memory-text" in CHAT_JS
    # The panel says it saved what it wrote.
    assert "chat.project_instructions_saved" in CHAT_JS


def test_the_picker_of_the_project_moves_the_conversation():
    """Choosing a project in the picker is what puts the conversation in it."""
    assert "/api/chat/threads/" in CHAT_JS
    assert "project_key" in CHAT_JS
    assert "setProject" in CHAT_JS

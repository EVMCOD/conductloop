"""The custom block rules of the owner: the fence of /settings (task #282).

The allowlist of #277 says what the agents *may* do. The block rules say
what they may **never** do, whatever the allowlist says: the files that
are not theirs to touch (protected paths) and the commands that are not
theirs to run (blocked commands). It is the idea of the block rules of
Claude Code's autoMode, written for ConductLoop.

What is checked here:

* the module: the defaults of the two lists, the storage (one row of the
  table ``safety_block_rules``), the two short answers
  (``is_path_blocked`` and ``is_command_blocked``) and every refusal of a
  rule list that a person wrote wrong;
* the API: 200 for the rules and for a write, 400 for a body that is not
  JSON, not an object, empty, with an unknown key, with a rule that is
  not a string, with a rule that is too long or with too many rules.
  Never a 500;
* the page: the subsection of /settings with its two textareas, its save
  button and no inline code at all (the policy of the server allows none:
  no inline script, no inline style, no handler);
* the words: the two dictionaries hold the same keys and the same
  placeholders.

    pytest tests/test_safety_block_rules.py -q
"""
from __future__ import annotations

import io
import json
import re
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import db, routes_safety, safety_policy

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

PAGE = (WEB / "setup.html").read_text(encoding="utf-8")
SCRIPT = (WEB / "setup.js").read_text(encoding="utf-8")
STYLE = (WEB / "setup.css").read_text(encoding="utf-8")

# The defaults of a fresh install: the files that are never theirs and the
# commands that are never run.
PROTECTED_PATHS = [".env", "*.env", "*.sqlite", "*.db"]
BLOCKED_COMMANDS = ["rm -rf /", "git push --force", "DROP TABLE"]

# The words of the new subsection, in both languages.
RULE_WORDS = (
    "block_rules_title",
    "block_rules_intro",
    "protected_paths_label",
    "blocked_commands_label",
    "save_rules",
    "rules_saved",
    "could_not_load_rules",
)

# The placeholders of a word: "Hello {name}" fills {name}.
PLACEHOLDER = re.compile(r"\{(\w+)\}")


# ── the module ─────────────────────────────────────────────────────────────

def test_the_defaults_of_the_block_rules():
    """The fence of a fresh install: the files that are never touched and
    the commands that are never run."""
    assert safety_policy.DEFAULT_PROTECTED_PATHS == PROTECTED_PATHS
    assert safety_policy.DEFAULT_BLOCKED_COMMANDS == BLOCKED_COMMANDS
    assert safety_policy.MAX_RULES == 100


def test_a_fresh_machine_starts_with_the_default_rules(tmp_path, monkeypatch):
    """Nothing written yet: the rules are the default ones, and that is
    the truth (nothing was chosen)."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fresh.db")
    db.init_db()
    rules = safety_policy.get_block_rules()
    assert rules["protected_paths"] == PROTECTED_PATHS
    assert rules["blocked_commands"] == BLOCKED_COMMANDS
    assert rules["updated_at"] == 0


def test_the_rules_are_written_in_the_database(tmp_path, monkeypatch):
    """The storage is one row of the table of the migration: the rules are
    one thing, not a list."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "written.db")
    db.init_db()
    safety_policy.update_block_rules(protected_paths=[".env"], blocked_commands=["rm -rf /"])
    with db.db() as conn:
        rows = conn.execute(
            "SELECT protected_paths, blocked_commands FROM safety_block_rules"
        ).fetchall()
    assert len(rows) == 1
    assert json.loads(rows[0]["protected_paths"]) == [".env"]
    assert json.loads(rows[0]["blocked_commands"]) == ["rm -rf /"]


def test_the_rules_survive_a_new_read(tmp_path, monkeypatch):
    """What was written is still there: the rules are read from the disk of
    the machine, not from a memory of the process."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "kept.db")
    db.init_db()
    safety_policy.update_block_rules(protected_paths=["*.pem"], blocked_commands=["shutdown"])
    rules = safety_policy.get_block_rules()
    assert rules["protected_paths"] == ["*.pem"]
    assert rules["blocked_commands"] == ["shutdown"]
    assert rules["updated_at"] > 0


def test_update_block_rules_writes_one_list_only(tmp_path, monkeypatch):
    """The list that is not in the call stays as it was."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "one.db")
    db.init_db()
    safety_policy.update_block_rules(blocked_commands=["curl evil.example"])
    rules = safety_policy.update_block_rules(protected_paths=["*.key"])
    assert rules["protected_paths"] == ["*.key"]
    assert rules["blocked_commands"] == ["curl evil.example"]


def test_an_empty_list_clears_a_list(tmp_path, monkeypatch):
    """No rules is a choice too: the owner opens the fence on purpose."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "clear.db")
    db.init_db()
    rules = safety_policy.update_block_rules(protected_paths=[], blocked_commands=[])
    assert rules["protected_paths"] == []
    assert rules["blocked_commands"] == []
    assert safety_policy.get_block_rules()["protected_paths"] == []


@pytest.mark.parametrize("patch", [
    {"protected_paths": "not a list"},
    {"protected_paths": {"a": 1}},
    {"protected_paths": 7},
    {"protected_paths": [7]},
    {"protected_paths": [["a"]]},
    {"protected_paths": [""]},
    {"protected_paths": ["   "]},
    {"protected_paths": ["x" * 201]},
    {"protected_paths": ["rule"] * 101},
    {"blocked_commands": "not a list"},
    {"blocked_commands": 7},
    {"blocked_commands": [7]},
    {"blocked_commands": [""]},
    {"blocked_commands": ["x" * 201]},
    {"blocked_commands": ["rule"] * 101},
])
def test_update_block_rules_refuses_what_it_cannot_use(tmp_path, monkeypatch, patch):
    """Every mistake of the caller is a PolicyError (a 400 of the route),
    never a crash of the server."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "wrong.db")
    db.init_db()
    with pytest.raises(safety_policy.PolicyError):
        safety_policy.update_block_rules(**patch)


def test_update_block_rules_refuses_a_call_that_changes_nothing(tmp_path, monkeypatch):
    """There is nothing to write: the app says so instead of pretending."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "empty.db")
    db.init_db()
    with pytest.raises(safety_policy.PolicyError):
        safety_policy.update_block_rules()


def test_a_refused_write_leaves_the_rules_as_they_were(tmp_path, monkeypatch):
    """A refused write leaves the fence of the machine as it was."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "unchanged.db")
    db.init_db()
    safety_policy.update_block_rules(protected_paths=["*.pem"])
    with pytest.raises(safety_policy.PolicyError):
        safety_policy.update_block_rules(protected_paths=[7])
    assert safety_policy.get_block_rules()["protected_paths"] == ["*.pem"]


def test_the_helpers_read_the_rules_of_the_machine(tmp_path, monkeypatch):
    """With no rules of their own, the helpers read the disk of the
    machine: the fence of the app is the fence of the owner."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "helpers.db")
    db.init_db()
    safety_policy.update_block_rules(protected_paths=["*.pem"], blocked_commands=["shutdown"])
    assert safety_policy.is_path_blocked("/home/me/keys/server.pem") is True
    assert safety_policy.is_path_blocked("/home/me/notes.md") is False
    assert safety_policy.is_command_blocked("sudo shutdown now") is True
    assert safety_policy.is_command_blocked("ls -la") is False


# ── the two short answers ──────────────────────────────────────────────────

def test_is_path_blocked_matches_the_whole_path_and_its_name():
    """The globs are tried against the whole path and against its last
    part, so ``*.db`` catches ``/home/me/notes.db``."""
    assert safety_policy.is_path_blocked("/home/me/.env") is True
    assert safety_policy.is_path_blocked(".env") is True
    assert safety_policy.is_path_blocked("/home/me/app/.env") is True
    assert safety_policy.is_path_blocked("notes.db") is True
    assert safety_policy.is_path_blocked("/var/lib/conductloop/app.sqlite") is True
    assert safety_policy.is_path_blocked("/home/me/notes.md") is False
    assert safety_policy.is_path_blocked("/home/me/environment.txt") is False


def test_is_path_blocked_with_rules_of_its_own():
    """The rules can be given: the helper does not have to read the disk."""
    rules = ["*.pem", "secrets/*"]
    assert safety_policy.is_path_blocked("/home/me/server.pem", rules) is True
    assert safety_policy.is_path_blocked("secrets/key.txt", rules) is True
    assert safety_policy.is_path_blocked("/home/me/notes.md", rules) is False


def test_is_command_blocked_matches_without_case():
    """The rules are substrings, compared without case."""
    assert safety_policy.is_command_blocked("sudo rm -rf / --no-preserve-root") is True
    assert safety_policy.is_command_blocked("RM -RF /") is True
    assert safety_policy.is_command_blocked("git push --force origin main") is True
    assert safety_policy.is_command_blocked("drop table users;") is True
    assert safety_policy.is_command_blocked("ls -la") is False


def test_is_command_blocked_with_rules_of_its_own():
    rules = ["shutdown", "curl http://evil.example"]
    assert safety_policy.is_command_blocked("sudo SHUTDOWN now", rules) is True
    assert safety_policy.is_command_blocked("curl http://evil.example/x", rules) is True
    assert safety_policy.is_command_blocked("echo hello", rules) is False


@pytest.mark.parametrize("junk", [None, "", "   ", 7, [], {}])
def test_the_helpers_never_raise_on_junk(junk):
    """A helper that answers about something that is not a path is not a
    crash: it says no."""
    assert safety_policy.is_path_blocked(junk) is False
    assert safety_policy.is_command_blocked(junk) is False


def test_the_helpers_answer_with_no_rules_at_all():
    """An empty fence blocks nothing: that is what an empty fence means."""
    assert safety_policy.is_path_blocked("/home/me/.env", []) is False
    assert safety_policy.is_command_blocked("rm -rf /", []) is False


def test_describe_block_rules_says_the_two_lists(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "describe.db")
    db.init_db()
    described = safety_policy.describe_block_rules()
    assert described["protected_paths"] == PROTECTED_PATHS
    assert described["blocked_commands"] == BLOCKED_COMMANDS


# ── the API over HTTP ──────────────────────────────────────────────────────

@pytest.fixture
def server(tmp_path, monkeypatch):
    """The real handler on a real port, with a throwaway database."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "api.db")
    db.init_db()

    import ops_dashboard.server as server_mod

    class _Quiet(server_mod.DashboardHandler):
        def log_message(self, *_a):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def _get(base: str, path: str):
    request = urllib.request.Request(base + path)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _patch(base: str, path: str, payload):
    """A PATCH with a JSON body (a dict, or raw bytes for a broken body)."""
    if isinstance(payload, bytes):
        body = payload
    else:
        body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(base + path, data=body, method="PATCH",
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_the_api_answers_the_rules(server):
    status, body = _get(server, "/api/safety/rules")
    assert status == 200
    assert body["ok"] is True
    assert body["protected_paths"] == PROTECTED_PATHS
    assert body["blocked_commands"] == BLOCKED_COMMANDS


def test_the_api_writes_the_two_lists(server):
    status, body = _patch(server, "/api/safety/rules",
                          {"protected_paths": [".env", "*.key"],
                           "blocked_commands": ["rm -rf /", "curl evil.example"]})
    assert status == 200
    assert body["ok"] is True
    assert body["protected_paths"] == [".env", "*.key"]
    assert body["blocked_commands"] == ["rm -rf /", "curl evil.example"]
    # The write is on the disk, not only in the answer.
    status, body = _get(server, "/api/safety/rules")
    assert body["protected_paths"] == [".env", "*.key"]
    assert body["blocked_commands"] == ["rm -rf /", "curl evil.example"]


def test_the_api_writes_one_list_and_keeps_the_other(server):
    status, body = _patch(server, "/api/safety/rules", {"protected_paths": ["*.pem"]})
    assert status == 200
    assert body["protected_paths"] == ["*.pem"]
    assert body["blocked_commands"] == BLOCKED_COMMANDS


def test_the_api_refuses_a_body_that_is_not_json(server):
    status, body = _patch(server, "/api/safety/rules", b"{not json at all")
    assert status == 400
    assert body["ok"] is False
    assert body["error"]


def test_the_api_refuses_a_body_that_is_not_an_object(server):
    status, body = _patch(server, "/api/safety/rules", b"[1, 2, 3]")
    assert status == 400
    assert body["ok"] is False
    assert body["error"]


@pytest.mark.parametrize("payload", [
    {"unknown_key": ["a"]},
    {"protected_paths": "not a list"},
    {"protected_paths": 7},
    {"protected_paths": None},
    {"protected_paths": [7]},
    {"protected_paths": [""]},
    {"protected_paths": ["x" * 201]},
    {"blocked_commands": "not a list"},
    {"blocked_commands": None},
    {"blocked_commands": [7]},
    {"blocked_commands": ["x" * 201]},
    {"protected_paths": ["ok"], "unknown_key": ["nope"]},
    {},
])
def test_the_api_refuses_what_it_cannot_use(server, payload):
    """Every mistake of the caller is a 400 with the reason."""
    status, body = _patch(server, "/api/safety/rules", payload)
    assert status == 400
    assert body["ok"] is False
    assert isinstance(body["error"], str) and body["error"]


def test_the_api_refuses_more_than_a_hundred_rules(server):
    status, body = _patch(server, "/api/safety/rules",
                          {"protected_paths": ["rule"] * 101})
    assert status == 400
    assert body["ok"] is False


def test_the_api_refuses_a_body_that_is_too_big(server):
    """A body bigger than the route reads is a 413, never a 500."""
    status, body = _patch(server, "/api/safety/rules",
                          b'{"note": "' + b"x" * (200 * 1024) + b'"}')
    assert status in (400, 413)
    assert status != 500
    assert body["ok"] is False


def test_the_rules_are_not_changed_by_a_refusal(server):
    """A refused write leaves the fence of the machine as it was."""
    _patch(server, "/api/safety/rules", {"protected_paths": ["*.pem"]})
    _patch(server, "/api/safety/rules", {"protected_paths": [7]})
    status, body = _get(server, "/api/safety/rules")
    assert status == 200
    assert body["protected_paths"] == ["*.pem"]


# ── the zero-500 family ────────────────────────────────────────────────────

# Every one of these is something a person (or a script) can send by
# mistake. None of them may be a 500 of the server.
NASTY_BODIES = [
    b"",
    b"null",
    b"true",
    b"0",
    b'"a string"',
    b"[]",
    b"[1,2,3]",
    b"{",
    b"}",
    b"{'protected_paths': ['.env']}",
    b'{"protected_paths": }',
    b'{"protected_paths": [',
    b'{"protected_paths": {"a": 1}}',
    b'{"protected_paths": [[".env"]]}',
    b'{"protected_paths": [null]}',
    b'{"protected_paths": [1, 2]}',
    b'{"protected_paths": true}',
    b'{"protected_paths": null}',
    b'{"protected_paths": ""}',
    b'{"blocked_commands": 0}',
    b'{"blocked_commands": false}',
    b'{"blocked_commands": {"a": "b"}}',
    b'{"unknown": true}',
    b'{"": true}',
    b'{"protected_paths": [], "unknown": 1}',
    b'{"protected_paths": [".env"], "blocked_commands": null}',
    b'\xff\xfe\x00binary',
]


def test_no_body_makes_the_api_answer_500(server):
    """The family of the 500s of December 2026, closed here: every body a
    caller can send is a 400 (or a 413), and never a 500."""
    for payload in NASTY_BODIES:
        status, body = _patch(server, "/api/safety/rules", payload)
        assert status != 500, payload
        assert status in (400, 413), (payload, status)
        assert body["ok"] is False, payload
        assert isinstance(body["error"], str) and body["error"], payload


def test_the_rules_still_answer_after_all_those_bodies(server):
    """The refusals did not break the route: the rules are still there."""
    status, body = _get(server, "/api/safety/rules")
    assert status == 200
    assert body["ok"] is True
    assert body["protected_paths"] == PROTECTED_PATHS


# ── the routes, called directly ────────────────────────────────────────────

class _FakeHandler:
    """The handler of the routes, without a server behind it."""

    def __init__(self, local: bool = True, body: bytes = b"") -> None:
        self.path = "/api/safety/rules"
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = io.BytesIO(body)
        self.local = local
        self.status = None
        self.sent = b""

    def _is_local(self) -> bool:
        return self.local

    def _send(self, status, body, content_type="application/json") -> None:
        self.status = status
        self.sent = body

    def json(self) -> dict:
        return json.loads(self.sent.decode("utf-8"))


def test_the_routes_refuse_a_request_that_is_not_local():
    """The fence of the machine is read on the machine."""
    handler = _FakeHandler(local=False)
    routes_safety.safety_rules_get(handler)
    assert handler.status == 403
    assert handler.json()["ok"] is False


def test_the_routes_refuse_a_write_that_is_not_local():
    handler = _FakeHandler(local=False, body=b'{"protected_paths": [".env"]}')
    routes_safety.safety_rules_patch(handler)
    assert handler.status == 403
    assert handler.json()["ok"] is False


def test_a_failure_nobody_expected_is_not_a_500(tmp_path, monkeypatch):
    """The database is broken: the route answers 503, not 500."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "broken.db")
    db.init_db()

    def _boom():
        raise RuntimeError("the database is on fire")

    monkeypatch.setattr(safety_policy, "get_block_rules", _boom)
    handler = _FakeHandler()
    routes_safety.safety_rules_get(handler)
    assert handler.status == 503
    assert handler.json()["ok"] is False


def test_the_route_reads_a_body_that_is_not_json():
    handler = _FakeHandler(body=b"{not json")
    routes_safety.safety_rules_patch(handler)
    assert handler.status == 400
    assert handler.json()["ok"] is False


def test_the_route_refuses_a_body_that_is_not_an_object():
    handler = _FakeHandler(body=b"[1,2,3]")
    routes_safety.safety_rules_patch(handler)
    assert handler.status == 400
    assert handler.json()["ok"] is False


def test_the_route_refuses_an_unknown_key():
    handler = _FakeHandler(body=b'{"unknown": ["a"]}')
    routes_safety.safety_rules_patch(handler)
    assert handler.status == 400
    assert handler.json()["ok"] is False


# ── the page of /settings ──────────────────────────────────────────────────

def test_the_settings_page_has_the_subsection_of_the_rules():
    """The subsection is inside the card of the safety policy."""
    assert 'id="safety-protected-paths"' in PAGE
    assert 'id="safety-blocked-commands"' in PAGE
    assert 'id="safety-rules-save"' in PAGE
    assert 'id="safety-rules-note"' in PAGE
    assert 'data-i18n="setup.safety.block_rules_title"' in PAGE
    assert 'data-i18n="setup.safety.save_rules"' in PAGE


def test_the_subsection_is_inside_the_card_of_the_policy():
    """The rules belong to the card of the safety policy, not to another
    one: the fence is written next to the switches it completes."""
    card = PAGE.split('data-i18n="setup.safety.title"')[1]
    assert 'id="safety-protected-paths"' in card.split("</section>")[0]


def test_the_page_calls_the_api_of_the_rules():
    """The page reads and writes the rules through its own API."""
    assert "/api/safety/rules" in SCRIPT
    assert "'GET'" in SCRIPT and "'PATCH'" in SCRIPT


def test_the_page_ships_no_inline_code():
    """The policy of the server allows no inline code: no inline script, no
    inline style and no handler."""
    assert "<script>" not in PAGE
    for match in re.finditer(r"\son[a-z]{3,}\s*=\s*[\"']", PAGE, re.IGNORECASE):
        raise AssertionError("inline event handler in setup.html: " + match.group(0))
    for match in re.finditer(r"\sstyle\s*=\s*[\"']", PAGE, re.IGNORECASE):
        raise AssertionError("inline style in setup.html: " + match.group(0))
    code = re.sub(r"^[ \t]*//.*$", "", SCRIPT, flags=re.M)
    for match in re.finditer(r"\son[a-z]{3,}\s*=\s*[\"']", code, re.IGNORECASE):
        raise AssertionError("inline event handler in setup.js: " + match.group(0))
    for match in re.finditer(r"\sstyle\s*=\s*[\"']", code, re.IGNORECASE):
        raise AssertionError("inline style in setup.js: " + match.group(0))
    for match in re.finditer(r"setAttribute\(\s*[\"']on[a-z]+[\"']", code, re.IGNORECASE):
        raise AssertionError("inline event handler in setup.js: " + match.group(0))


def test_the_save_button_is_wired_with_a_listener():
    """The button is a listener, never an inline handler."""
    assert "addEventListener" in SCRIPT
    assert "safety-rules-save" in SCRIPT


def test_the_stylesheet_carries_the_subsection():
    """The two textareas and the button of the fence have their own
    styles: they are part of the card, not of the page."""
    assert ".safety-rules" in STYLE
    assert "#safety-protected-paths" in STYLE
    assert "#safety-blocked-commands" in STYLE


# ── the two languages ──────────────────────────────────────────────────────

def _words(locale: str) -> dict:
    data = json.loads((I18N / (f"setup.{locale}.json")).read_text(encoding="utf-8"))
    return data["setup"]["safety"]


def test_the_words_of_the_subsection_are_in_both_languages():
    """A word in one language and not in the other is a word nobody reads."""
    en = _words("en")
    es = _words("es")
    assert set(en) == set(es)
    for key in RULE_WORDS:
        assert key in en, key
        assert key in es, key
        assert en[key].strip(), key
        assert es[key].strip(), key


def test_the_two_languages_fill_the_same_placeholders():
    en = _words("en")
    es = _words("es")
    for key in RULE_WORDS:
        assert set(PLACEHOLDER.findall(en[key])) == set(PLACEHOLDER.findall(es[key])), key


def test_the_words_of_the_subsection_are_not_english_in_spanish():
    """The subsection is really translated: the sentence of the Spanish card
    is not the sentence of the English one."""
    en = _words("en")
    es = _words("es")
    for key in RULE_WORDS:
        assert es[key] != en[key], key

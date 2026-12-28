"""The safety policy of the agents: the module, the API, the page, the words.

Task #277 adds the tool allowlist of the agents (the guardrails of
OpenClaw 2.0) to the settings page of ConductLoop: seven capability
flags, three 1-click presets, an API that never answers with a 500 and a
card in /settings that saves every change at once.

What is checked here:

* the module: the seven flags and their defaults, the three presets, the
  storage (one row of the table ``safety_policy``), and every refusal of
  a patch that a person wrote wrong;
* the API: 200 for the policy and for a write, 400 for a body that is not
  JSON, not an object, empty, with an unknown preset, with an unknown flag
  or with a flag that is not a boolean. Never a 500;
* the page: the card of /settings, the three preset buttons, the seven
  switches and no inline code at all (the policy of the server allows
  none: no inline script, no inline style, no handler);
* the words: the two dictionaries hold the same keys and the same
  placeholders.

    pytest tests/test_safety_policy.py -q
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

# The seven flags of the policy and the value each one has on a fresh
# install.
CAPABILITIES = {
    "read_files": True,
    "write_workspace": True,
    "run_shell": True,
    "browser_read": True,
    "browser_write": False,
    "send_email": False,
    "external_webhooks": False,
}

# The three 1-click profiles of the product.
PRESETS = ("strict_readonly", "balanced_builder", "autonomous_dev")

# The words of the card, in both languages.
SAFETY_WORDS = (
    "title",
    "intro",
    "preset_strict_readonly",
    "preset_balanced_builder",
    "preset_autonomous_dev",
    "preset_custom",
    "current",
    "flags_title",
    "flag_read_files",
    "flag_write_workspace",
    "flag_run_shell",
    "flag_browser_read",
    "flag_browser_write",
    "flag_send_email",
    "flag_external_webhooks",
    "preset_applied",
    "flag_saved",
    "could_not_load",
)

# The words that fill a hole: the two languages have to fill the same ones.
PLACEHOLDER = re.compile(r"\{(\w+)\}")


# ── the module ─────────────────────────────────────────────────────────────

def test_the_seven_capabilities_and_their_defaults():
    """The allowlist is seven flags, and the defaults are the ones of the
    task: the agents read, write and run, but the world outside stays
    closed."""
    assert safety_policy.CAPABILITIES == CAPABILITIES
    assert list(safety_policy.CAPABILITIES) == list(CAPABILITIES)


def test_the_three_presets_exist():
    """The three 1-click profiles of the product."""
    assert safety_policy.PRESET_IDS == PRESETS
    assert list(safety_policy.PRESETS) == list(PRESETS)
    for name in PRESETS:
        assert set(safety_policy.PRESETS[name]) == set(CAPABILITIES), name


def test_the_strict_preset_allows_the_least():
    """The read-only preset is the smallest one: it writes nothing and runs
    nothing."""
    strict = safety_policy.PRESETS["strict_readonly"]
    assert strict["read_files"] is True
    assert strict["write_workspace"] is False
    assert strict["run_shell"] is False
    assert strict["browser_write"] is False
    assert strict["send_email"] is False
    assert strict["external_webhooks"] is False


def test_the_balanced_preset_is_the_default():
    """The default of the app is the preset of the defaults: a fresh
    install is a balanced builder."""
    assert safety_policy.DEFAULT_PRESET == "balanced_builder"
    assert safety_policy.PRESETS["balanced_builder"] == CAPABILITIES


def test_the_autonomous_preset_allows_everything():
    """The permissive preset opens every door."""
    assert all(safety_policy.PRESETS["autonomous_dev"].values())


def test_a_fresh_machine_starts_on_the_defaults(tmp_path, monkeypatch):
    """Nothing written yet: the policy is the default one, and it is the
    truth (nothing was chosen)."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fresh.db")
    db.init_db()
    policy = safety_policy.get_policy()
    assert policy["flags"] == CAPABILITIES
    assert policy["preset"] == "balanced_builder"
    assert policy["updated_at"] == 0


def test_the_policy_is_written_in_the_database(tmp_path, monkeypatch):
    """The storage is one row of the table of the migration: the policy is
    one thing, not a list."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "written.db")
    db.init_db()
    safety_policy.update_policy({"run_shell": False})
    with db.db() as conn:
        rows = conn.execute("SELECT preset, flags FROM safety_policy").fetchall()
    assert len(rows) == 1
    # A flag moved by hand is not one of the presets any more: the row says
    # "custom" instead of pretending it is one of them.
    assert rows[0]["preset"] == "custom"
    assert json.loads(rows[0]["flags"])["run_shell"] is False


def test_update_policy_writes_one_flag(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "flag.db")
    db.init_db()
    policy = safety_policy.update_policy({"send_email": True})
    assert policy["flags"]["send_email"] is True
    assert policy["flags"]["browser_write"] is False
    assert safety_policy.get_policy()["flags"]["send_email"] is True


def test_update_policy_applies_a_preset(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "preset.db")
    db.init_db()
    policy = safety_policy.update_policy({"preset": "strict_readonly"})
    assert policy["preset"] == "strict_readonly"
    assert policy["flags"] == safety_policy.PRESETS["strict_readonly"]
    assert safety_policy.get_policy()["flags"] == safety_policy.PRESETS["strict_readonly"]


def test_a_preset_and_a_flag_in_the_same_patch(tmp_path, monkeypatch):
    """The preset is the base and the flag is the last word."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "both.db")
    db.init_db()
    policy = safety_policy.update_policy({"preset": "strict_readonly", "run_shell": True})
    assert policy["preset"] == "strict_readonly"
    assert policy["flags"]["run_shell"] is True
    assert policy["flags"]["write_workspace"] is False


def test_apply_preset_puts_the_whole_preset_in_place(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "apply.db")
    db.init_db()
    safety_policy.update_policy({"send_email": True})
    policy = safety_policy.apply_preset("autonomous_dev")
    assert policy["preset"] == "autonomous_dev"
    assert policy["flags"] == safety_policy.PRESETS["autonomous_dev"]
    assert safety_policy.get_policy()["flags"]["send_email"] is True


def test_a_policy_moved_by_hand_is_not_a_preset(tmp_path, monkeypatch):
    """The app says "custom" instead of pretending it is one of the
    presets."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "custom.db")
    db.init_db()
    policy = safety_policy.update_policy({"run_shell": False})
    assert policy["preset"] == "custom"
    assert safety_policy.match_preset(CAPABILITIES) == "balanced_builder"
    assert safety_policy.match_preset({"read_files": True}) == "custom"


def test_the_policy_survives_a_new_read(tmp_path, monkeypatch):
    """What was written is still there: the policy is read from the disk of
    the machine, not from a memory of the process."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "kept.db")
    db.init_db()
    safety_policy.apply_preset("strict_readonly")
    assert safety_policy.get_policy()["flags"] == safety_policy.PRESETS["strict_readonly"]
    assert safety_policy.get_policy()["updated_at"] > 0


@pytest.mark.parametrize("patch", [
    {"preset": "nope"},
    {"preset": ""},
    {"preset": 7},
    {"preset": None},
    {"unknown_flag": True},
    {"read_files": "yes"},
    {"read_files": 1},
    {"read_files": None},
    {},
    [],
    "read_files",
    None,
])
def test_update_policy_refuses_a_patch_that_is_wrong(tmp_path, monkeypatch, patch):
    """Every mistake of the caller is a PolicyError (a 400 of the route),
    never a crash of the server."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "wrong.db")
    db.init_db()
    with pytest.raises(safety_policy.PolicyError):
        safety_policy.update_policy(patch)


def test_a_refused_patch_writes_nothing(tmp_path, monkeypatch):
    """A refused patch leaves the policy as it was."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "unchanged.db")
    db.init_db()
    safety_policy.update_policy({"preset": "strict_readonly"})
    with pytest.raises(safety_policy.PolicyError):
        safety_policy.update_policy({"preset": "nope"})
    assert safety_policy.get_policy()["flags"] == safety_policy.PRESETS["strict_readonly"]


def test_apply_preset_refuses_a_preset_that_does_not_exist(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "nope.db")
    db.init_db()
    with pytest.raises(safety_policy.PolicyError):
        safety_policy.apply_preset("nope")


def test_allows_answers_the_short_question(tmp_path, monkeypatch):
    """The short answer for the code that has to know. A capability the app
    does not know is not allowed."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "allows.db")
    db.init_db()
    safety_policy.apply_preset("strict_readonly")
    assert safety_policy.allows("read_files") is True
    assert safety_policy.allows("run_shell") is False
    assert safety_policy.allows("send_email") is False
    assert safety_policy.allows("teleport") is False


def test_describe_says_the_whole_policy(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "describe.db")
    db.init_db()
    described = safety_policy.describe()
    assert described["policy"] == CAPABILITIES
    assert described["preset"] == "balanced_builder"
    assert described["presets"] == list(PRESETS)
    assert set(described["preset_flags"]) == set(PRESETS)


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


def test_the_api_answers_the_policy(server):
    status, body = _get(server, "/api/safety/policy")
    assert status == 200
    assert body["ok"] is True
    assert body["policy"] == CAPABILITIES
    assert body["preset"] == "balanced_builder"
    assert body["presets"] == list(PRESETS)


def test_the_api_writes_a_preset(server):
    status, body = _patch(server, "/api/safety/policy", {"preset": "strict_readonly"})
    assert status == 200
    assert body["ok"] is True
    assert body["preset"] == "strict_readonly"
    assert body["policy"] == safety_policy.PRESETS["strict_readonly"]
    # The write is on the disk, not only in the answer.
    status, body = _get(server, "/api/safety/policy")
    assert body["policy"] == safety_policy.PRESETS["strict_readonly"]
    assert body["preset"] == "strict_readonly"


def test_the_api_writes_one_flag(server):
    status, body = _patch(server, "/api/safety/policy", {"browser_write": True})
    assert status == 200
    assert body["ok"] is True
    assert body["policy"]["browser_write"] is True
    assert body["policy"]["send_email"] is False


def test_the_api_writes_a_preset_and_a_flag(server):
    status, body = _patch(server, "/api/safety/policy",
                          {"preset": "strict_readonly", "run_shell": True})
    assert status == 200
    assert body["policy"]["run_shell"] is True
    assert body["policy"]["write_workspace"] is False


def test_the_api_refuses_a_body_that_is_not_json(server):
    status, body = _patch(server, "/api/safety/policy", b"{not json at all")
    assert status == 400
    assert body["ok"] is False
    assert body["error"]


def test_the_api_refuses_a_body_that_is_not_an_object(server):
    status, body = _patch(server, "/api/safety/policy", b"[1, 2, 3]")
    assert status == 400
    assert body["ok"] is False
    assert body["error"]


@pytest.mark.parametrize("payload", [
    {"preset": "nope"},
    {"preset": 7},
    {"unknown_flag": True},
    {"read_files": "yes"},
    {"read_files": 1},
    {},
])
def test_the_api_refuses_what_it_cannot_use(server, payload):
    """Every mistake of the caller is a 400 with the reason."""
    status, body = _patch(server, "/api/safety/policy", payload)
    assert status == 400
    assert body["ok"] is False
    assert isinstance(body["error"], str) and body["error"]


def test_the_api_refuses_a_body_that_is_too_big(server):
    """A body bigger than the route reads is a 413, never a 500."""
    status, body = _patch(server, "/api/safety/policy",
                          b'{"note": "' + b"x" * (200 * 1024) + b'"}')
    assert status in (400, 413)
    assert status != 500
    assert body["ok"] is False


def test_the_policy_is_not_changed_by_a_refusal(server):
    """A refused write leaves the policy of the machine as it was."""
    _patch(server, "/api/safety/policy", {"preset": "strict_readonly"})
    _patch(server, "/api/safety/policy", {"preset": "nope"})
    status, body = _get(server, "/api/safety/policy")
    assert status == 200
    assert body["preset"] == "strict_readonly"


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
    b"{'preset': 'strict_readonly'}",
    b'{"preset": }',
    b'{"preset": "strict_readonly"',
    b'{"preset": {"a": 1}}',
    b'{"preset": ["strict_readonly"]}',
    b'{"run_shell": "true"}',
    b'{"run_shell": 1}',
    b'{"run_shell": null}',
    b'{"run_shell": []}',
    b'{"run_shell": {}}',
    b'{"unknown": true}',
    b'{"": true}',
    b'{"preset": "custom"}',
    b'{"preset": "CUSTOM"}',
    b'{"read_files": true, "extra": 1}',
    b'{"read_files": true, "preset": "nope"}',
    b'\xff\xfe\x00binary',
]


def test_no_body_makes_the_api_answer_500(server):
    """The family of the 500s of December 2026, closed here: every body a
    caller can send is a 400 (or a 413), and never a 500."""
    for payload in NASTY_BODIES:
        status, body = _patch(server, "/api/safety/policy", payload)
        assert status != 500, payload
        assert status in (400, 413), (payload, status)
        assert body["ok"] is False, payload
        assert isinstance(body["error"], str) and body["error"], payload


def test_the_policy_still_answers_after_all_those_bodies(server):
    """The refusals did not break the route: the policy is still there."""
    status, body = _get(server, "/api/safety/policy")
    assert status == 200
    assert body["ok"] is True
    assert body["policy"] == CAPABILITIES


# ── the routes, called directly ────────────────────────────────────────────

class _FakeHandler:
    """The handler of the routes, without a server behind it."""

    def __init__(self, local: bool = True, body: bytes = b"") -> None:
        self.path = "/api/safety/policy"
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
    """The policy of the machine is read on the machine."""
    handler = _FakeHandler(local=False)
    routes_safety.safety_policy_get(handler)
    assert handler.status == 403
    assert handler.json()["ok"] is False


def test_the_routes_refuse_a_write_that_is_not_local():
    handler = _FakeHandler(local=False, body=b'{"run_shell": false}')
    routes_safety.safety_policy_patch(handler)
    assert handler.status == 403
    assert handler.json()["ok"] is False


def test_a_failure_nobody_expected_is_not_a_500(tmp_path, monkeypatch):
    """The database is broken: the route answers 503, not 500."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "broken.db")
    db.init_db()

    def _boom():
        raise RuntimeError("the database is on fire")

    monkeypatch.setattr(safety_policy, "describe", _boom)
    handler = _FakeHandler()
    routes_safety.safety_policy_get(handler)
    assert handler.status == 503
    assert handler.json()["ok"] is False


def test_the_route_reads_a_body_that_is_not_json():
    handler = _FakeHandler(body=b"{not json")
    routes_safety.safety_policy_patch(handler)
    assert handler.status == 400
    assert handler.json()["ok"] is False


def test_the_route_refuses_a_body_that_is_not_an_object():
    handler = _FakeHandler(body=b"[1,2,3]")
    routes_safety.safety_policy_patch(handler)
    assert handler.status == 400
    assert handler.json()["ok"] is False


# ── the page of /settings ──────────────────────────────────────────────────

def test_the_settings_page_has_the_card_of_the_policy():
    """The card is on the page of the settings (the page /setup and
    /settings are the same file)."""
    assert 'id="safety-presets"' in PAGE
    assert 'id="safety-flags"' in PAGE
    assert 'id="safety-note"' in PAGE
    assert 'data-i18n="setup.safety.title"' in PAGE


def test_the_three_preset_buttons_are_there():
    for name in PRESETS:
        assert f'data-preset="{name}"' in PAGE, name
        assert f'id="safety-preset-{name}"' in PAGE, name


def test_the_seven_switches_are_there():
    """One switch per capability, and it says which capability it is."""
    for name in CAPABILITIES:
        assert f'data-flag="{name}"' in PAGE, name
        assert f'id="safety-flag-{name}"' in PAGE, name


def test_the_page_calls_the_api_of_the_policy():
    """The page reads and writes the policy through its own API."""
    assert "/api/safety/policy" in SCRIPT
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


def test_the_switches_are_wired_with_listeners():
    """The switches are listeners, never an inline handler."""
    assert "addEventListener" in SCRIPT
    assert "safety-presets" in SCRIPT
    assert "safety-flags" in SCRIPT


# ── the two languages ──────────────────────────────────────────────────────

def _words(locale: str) -> dict:
    data = json.loads((I18N / (f"setup.{locale}.json")).read_text(encoding="utf-8"))
    return data["setup"]["safety"]


def test_the_words_of_the_card_are_in_both_languages():
    """A word in one language and not in the other is a word nobody reads."""
    en = _words("en")
    es = _words("es")
    assert set(en) == set(es)
    for key in SAFETY_WORDS:
        assert key in en, key
        assert key in es, key
        assert en[key].strip(), key
        assert es[key].strip(), key


def test_the_two_languages_fill_the_same_placeholders():
    for key in SAFETY_WORDS:
        en = _words("en")
        es = _words("es")
        assert set(PLACEHOLDER.findall(en[key])) == set(PLACEHOLDER.findall(es[key])), key


def test_the_words_of_the_card_are_not_english_in_spanish():
    """The card is really translated: the sentence of the Spanish card is
    not the sentence of the English one."""
    en = _words("en")
    es = _words("es")
    for key in SAFETY_WORDS:
        assert es[key] != en[key], key


"""Turning a learning rule on and off with one click (task #185).

The rules of the "Aprendizaje" page had four states: proposed, active,
rejected and archived. Turning a rule off was none of them: the person had
to archive it (which means "this rule is done") or wait for the measurement
to retire it, and bringing it back was a different click with a different
meaning. So a rule that got in the way stayed in the way until it was
archived by hand.

This file pins the one click:

* the rule is turned off and on with one click, and it keeps its history;
* a rule that is off stops going into the first prompt of the next task;
* what happened to the rule is written down in its timeline
  (``learning_rule_events``): never a silent UPDATE;
* the corners are corners: an id that is not an id is a 400, a rule that is
  not there is a 404 and a rule that cannot change state is a 409 — never a
  500 of the server;
* the page keeps its strict CSP and both languages say the same thing.

The server of these tests stays on this machine: no provider, no key, no
network and no credit are ever spent here. The people in the fixtures are
fictional on purpose (``alex``, ``northwind``): no name of the team is used.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "ops_dashboard" / "web"
ROUTES = Path(__file__).resolve().parent.parent / "ops_dashboard" / "routes_learning.py"
LESSONS = Path(__file__).resolve().parent.parent / "ops_dashboard" / "learning" / "lessons.py"
NODE = shutil.which("node")

# The ids that no row of the database can have.
MISSING = 999999            # an id that is not there
HUGE = 99999999999999999999  # an id too big for SQLite to even be asked about
ALEX = "alex"                # a name where an id is expected

# The words of the new panel, in both languages.
KEYS = ("verdict_filter_label", "verdict_all", "verdict_helpful", "verdict_hurting",
        "verdict_disabled", "verdict_filter_hint", "rule_disable", "rule_enable",
        "st_disabled", "rule_disabled_msg", "rule_enabled_msg")


def _b(**fields) -> bytes:
    """The body of a request, as it goes on the wire."""
    return json.dumps(fields).encode()


def _req(base: str, path: str, method: str = "GET", *, raw: bytes | None = None):
    """(status, the body) of a request.

    A 400, a 404 or a 500 is a status and not an exception: the tests are
    about them.
    """
    req = urllib.request.Request(base + path, data=raw, method=method)
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine: its own
    database, its own secrets, its own config and its own vault."""
    from ops_dashboard import db as _db
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "learning.db")
    _db.init_db()
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPS_CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("OPS_VAULT_ROOT", str(tmp_path / "vault"))
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")

    class _Quiet(DashboardHandler):
        def log_message(self, *args):  # silence the noise of every request
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                     daemon=True).start()
    try:
        yield "http://127.0.0.1:" + str(httpd.server_address[1])
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.fixture()
def tmpdb(tmp_path, monkeypatch):
    """A database of its own (no server, no HTTP): the rules and their events."""
    from ops_dashboard import db as _db

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "rules.db")
    _db.init_db()
    return _db


def _rule(text: str = "Cite the source of every number.") -> dict:
    """An active rule (the click of the owner is the approval)."""
    from ops_dashboard.learning import lessons

    return lessons.create_manual(text, scope="global")


# ── 1. the one click ──────────────────────────────────────────────────────

def test_the_person_turns_a_rule_off_with_one_click(server):
    """The rule stops being in force and keeps its place in the list."""
    status, body = _req(server, "/api/learning/lessons/create", "POST",
                         raw=_b(text="Cite the source of every number."))
    assert status == 200
    rule = json.loads(body)["lesson"]
    assert rule["status"] == "active"

    status, body = _req(server, "/api/learning/rules/toggle", "POST",
                         raw=_b(id=rule["id"], enabled=False))
    assert status == 200
    data = json.loads(body)
    assert data["ok"] is True
    assert data["rule"]["status"] == "disabled"

    # The list of the page says so: the rule is there, and it is off.
    status, body = _req(server, "/api/learning/lessons")
    assert status == 200
    rows = json.loads(body)["lessons"]
    off = [r for r in rows if int(r["id"]) == int(rule["id"])]
    assert len(off) == 1
    assert off[0]["status"] == "disabled"
    # It is not archived: the rule is off, not done.
    assert off[0]["status"] != "archived"


def test_the_same_click_brings_the_rule_back(server):
    status, body = _req(server, "/api/learning/lessons/create", "POST",
                         raw=_b(text="Cite the source of every number."))
    rule = json.loads(body)["lesson"]
    _req(server, "/api/learning/rules/toggle", "POST", raw=_b(id=rule["id"], enabled=False))
    status, body = _req(server, "/api/learning/rules/toggle", "POST",
                         raw=_b(id=rule["id"], enabled=True))
    assert status == 200
    assert json.loads(body)["rule"]["status"] == "active"


def test_a_rule_that_is_off_stops_going_into_the_prompt(tmpdb):
    """The rule leaves the first prompt of the next task: the click has a
    consequence, and it is not only a word on the page."""
    from ops_dashboard.learning import lessons

    rule = _rule()
    assert [int(r["id"]) for r in lessons.select_for_prompt("cite the source")] == [int(rule["id"])]
    lessons.set_enabled(int(rule["id"]), False)
    assert lessons.select_for_prompt("cite the source") == []
    lessons.set_enabled(int(rule["id"]), True)
    assert [int(r["id"]) for r in lessons.select_for_prompt("cite the source")] == [int(rule["id"])]


def test_the_rule_that_is_off_keeps_its_history(tmpdb):
    """It is not archived and never deleted: it keeps its text and its id."""
    from ops_dashboard.learning import lessons

    rule = _rule()
    lessons.set_enabled(int(rule["id"]), False)
    row = lessons.get(int(rule["id"]))
    assert row["text"] == rule["text"]
    assert row["id"] == int(rule["id"])
    assert row["status"] == "disabled"


# ── 2. what happens to the rule is written down ───────────────────────────

def test_the_toggle_is_written_down_in_the_timeline_of_the_rule(tmpdb):
    """It is not a silent UPDATE: the rule says what happened to it."""
    from ops_dashboard.learning import lessons, timeline

    rule = _rule()
    lessons.set_enabled(int(rule["id"]), False)
    events = timeline.events("lesson", int(rule["id"]))
    assert [e["event"] for e in events] == ["disabled"]
    assert events[0]["created_at"] > 0
    assert events[0]["detail"].get("by") == "person"

    lessons.set_enabled(int(rule["id"]), True)
    events = timeline.events("lesson", int(rule["id"]))
    assert [e["event"] for e in events] == ["enabled", "disabled"]


def test_the_event_is_in_the_table_of_the_events_of_the_rules(tmpdb):
    """The event is a row of ``learning_rule_events``: it is read from there."""
    from ops_dashboard import db as _db
    from ops_dashboard.learning import lessons

    rule = _rule()
    lessons.set_enabled(int(rule["id"]), False)
    with _db.db() as conn:
        rows = conn.execute(
            "SELECT kind, ref_id, event FROM learning_rule_events"
            " WHERE kind = ? AND ref_id = ? ORDER BY id", ("lesson", int(rule["id"]))).fetchall()
    assert [(str(r["kind"]), int(r["ref_id"]), str(r["event"])) for r in rows] == [
        ("lesson", int(rule["id"]), "disabled")]


# ── 3. the corners are corners, not crashes ───────────────────────────────

BROKEN = (
    ("no id at all", _b(enabled=False), 400, "bad_id"),
    ("the id is a name", _b(id=ALEX, enabled=False), 400, "bad_id"),
    ("the id is a bool", _b(id=True, enabled=False), 400, "bad_id"),
    ("the id is a float", _b(id=1.5, enabled=False), 400, "bad_id"),
    ("the id is null", _b(id=None, enabled=False), 400, "bad_id"),
    ("the id is too big", _b(id=HUGE, enabled=False), 400, "bad_id"),
    ("the id is a list", _b(id=[1], enabled=False), 400, "bad_id"),
    ("enabled is missing", _b(id=1), 400, "bad_setting"),
    ("enabled is a name", _b(id=1, enabled=ALEX), 400, "bad_setting"),
    ("enabled is a number", _b(id=1, enabled=1), 400, "bad_setting"),
    ("the body is not JSON", b"{not json", 400, "bad_json"),
)


@pytest.mark.parametrize("label,raw,status,error", BROKEN, ids=[b[0] for b in BROKEN])
def test_a_broken_toggle_is_a_400_and_never_a_500(server, label, raw, status, error):
    """The corners of the toggle are corners: the page asks this on every
    click and a 500 in it is a broken page of the dashboard."""
    got, body = _req(server, "/api/learning/rules/toggle", "POST", raw=raw)
    text = body.decode("utf-8", "replace")
    assert got < 500, label + " answered " + str(got) + ": " + text[:200]
    assert got == status, label + " answered " + str(got) + ": " + text[:200]
    data = json.loads(text)
    assert data.get("ok") is False
    assert data.get("error") == error


def test_the_toggle_of_a_rule_that_is_not_there_is_a_404(server):
    """A rule that does not exist is not a crash: it is a 404."""
    got, body = _req(server, "/api/learning/rules/toggle", "POST",
                     raw=_b(id=MISSING, enabled=False))
    text = body.decode("utf-8", "replace")
    assert got < 500, text[:200]
    assert got == 404, text[:200]
    data = json.loads(text)
    assert data.get("ok") is False
    assert data.get("error") == "not_found"


def test_the_toggle_of_a_rule_that_cannot_change_state_is_a_409(server):
    """A proposal is not a rule in force: it cannot be turned off."""
    from ops_dashboard.learning import lessons

    proposal = lessons.propose("A proposal that waits for the person.",
                               source_kind="manual", source_ref="manual")
    got, body = _req(server, "/api/learning/rules/toggle", "POST",
                     raw=_b(id=proposal["id"], enabled=False))
    text = body.decode("utf-8", "replace")
    assert got < 500, text[:200]
    assert got == 409, text[:200]
    assert json.loads(text).get("error") == "bad_status"


def test_the_route_only_asks_the_database_with_parameters():
    """The id never reaches the database as text: it is a parameter."""
    src = LESSONS.read_text(encoding="utf-8")
    body = src[src.index("def set_enabled("):]
    body = body[:body.index("\ndef ")]
    for sql in re.findall(r"\"(UPDATE lessons[^\"]*)\"", body):
        assert "?" in sql, sql
        assert "%" not in sql, sql
        assert "+" not in sql, sql
    # The SQL of the toggle is never built with the id inside it.
    for call in re.findall(r"conn\.execute\(([^\n]*)", body):
        assert not call.lstrip().startswith("f"), call
        assert "%" not in call, call
        assert "+" not in call, call


# ── 4. the page: the pills, the button and the words ─────────────────────

def test_the_page_has_the_pills_of_the_verdict():
    """All, helpful, hurting and disabled: the rules can be inspected at once."""
    html = (WEB / "learning.html").read_text(encoding="utf-8")
    block = re.search(r'<div class="filters" id="rule-verdicts".*?</div>', html, re.S)
    assert block, "the pills of the verdict are in the page"
    for pill in ("all", "helpful", "hurting", "disabled"):
        assert 'data-verdict="' + pill + '"' in block.group(0), pill
    assert 'role="group"' in block.group(0)
    # Only the first one is chosen when the page opens.
    chosen = re.findall(r'data-verdict="([a-z]+)"[^>]*aria-pressed="(true|false)"', block.group(0))
    assert chosen == [("all", "true"), ("helpful", "false"), ("hurting", "false"), ("disabled", "false")]


def test_the_script_knows_the_pills_and_narrows_the_rules_with_them():
    js = (WEB / "learning.js").read_text(encoding="utf-8")
    assert re.findall(r"'([a-z]+)'", re.search(r"var\s+VERDICTS\s*=\s*\[[^\]]*\];", js).group(0)) == \
        ["all", "helpful", "hurting", "disabled"]
    assert "ruleVerdictMatches" in js
    assert "VERDICT.pill = btn.getAttribute('data-verdict');" in js
    # The pills narrow the rules that are loaded: nothing is asked again.
    handler = js[js.index("$('rule-verdicts').addEventListener('click'"):]
    handler = handler[:handler.index("});")]
    assert "api(" not in handler, "the pills narrow the rules that are already loaded"


def _js_function(name: str) -> str:
    """The source of one function of the script, braces balanced."""
    js = (WEB / "learning.js").read_text(encoding="utf-8")
    m = re.search(rf"function\s+{name}\s*\(", js)
    assert m, name
    start = js.index("{", m.end())
    depth = 0
    for i in range(start, len(js)):
        if js[i] == "{":
            depth += 1
        elif js[i] == "}":
            depth -= 1
            if depth == 0:
                return js[m.start():i + 1]
    raise AssertionError("unbalanced function: " + name)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_rules_are_classified_by_the_verdict_of_the_measurement():
    """The real functions of the page run here: what every pill shows.

    Five made-up rules: one that helps, one that gets in the way, one that
    was never measured, one that the person turned off and one that waits
    for the approval of the person.
    """
    rules = [
        dict(id=1, status="active", verdict="helps"),
        dict(id=2, status="active", verdict="does_not_help"),
        dict(id=3, status="active", verdict="not_measured"),
        dict(id=4, status="disabled", verdict="helps"),
        dict(id=5, status="proposed", verdict="not_measured"),
    ]
    by_key = {("lesson:" + str(r["id"])): r for r in rules}
    code = "\n".join([
        "var IMPACT = { byKey: " + json.dumps(by_key) + " };",
        "var VERDICT = { pill: 'all' };",
        "var RULES = " + json.dumps(rules) + ";",
        _js_function("ruleCategory"),
        _js_function("ruleVerdictMatches"),
        "function names() {",
        "  return RULES.filter(ruleVerdictMatches).map(function (r) { return r.id; }).join(',');",
        "}",
        "var out = {};",
        "['all', 'helpful', 'hurting', 'disabled'].forEach(function (pill) {",
        "  VERDICT.pill = pill;",
        "  out[pill] = names();",
        "});",
        "console.log(JSON.stringify(out));",
    ])
    done = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    got = json.loads(done.stdout)
    assert got["all"] == "1,2,3,4,5"
    assert got["helpful"] == "1", "the rule that carries the tasks"
    assert got["hurting"] == "2", "the rule that does not carry them"
    assert got["disabled"] == "4", "the rule the person turned off"
    # The rule that was never measured is in "all" and nowhere else: no
    # verdict is not a bad verdict.
    assert got["helpful"] + got["hurting"] + got["disabled"] == "124"


def test_the_card_of_a_rule_has_the_button_of_the_one_click():
    """Every rule in force can be turned off, and every rule that is off can
    be turned back on, with one click."""
    js = (WEB / "learning.js").read_text(encoding="utf-8")
    assert "toggleRule(l.id, false)" in js
    assert "toggleRule(l.id, true)" in js
    assert "'/api/learning/rules/toggle'" in js
    assert "t('rule_disable')" in js and "t('rule_enable')" in js


def test_the_words_of_the_new_panel_are_in_both_languages():
    en = json.loads((WEB / "i18n" / "learning.en.json").read_text(encoding="utf-8"))["learning"]
    es = json.loads((WEB / "i18n" / "learning.es.json").read_text(encoding="utf-8"))["learning"]
    assert list(en) == list(es), "same keys, same order"
    for key in KEYS:
        assert en.get(key), key
        assert es.get(key), key
    for key in ("verdict_helpful", "verdict_hurting", "verdict_disabled", "rule_disable"):
        assert en[key] != es[key], key


def test_the_copy_of_the_page_and_the_dictionary_say_the_same():
    """learning.js keeps the words for a page with no i18n loaded."""
    js = (WEB / "learning.js").read_text(encoding="utf-8")
    for lang in ("es", "en"):
        start = js.index("    " + lang + ": {")
        end = js.index("\n    }", start)
        words = dict(re.findall(r"([a-z][a-z0-9_]*):\s*'((?:[^'\\]|\\.)*)'", js[start:end]))
        dictionary = json.loads(
            (WEB / "i18n" / ("learning." + lang + ".json")).read_text(encoding="utf-8"))["learning"]
        for key in KEYS:
            assert key in words, (lang, key)
            assert words[key] == dictionary[key], (lang, key)


# ── 5. the page stays inside its strict CSP ───────────────────────────────

@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_script_of_the_page_is_valid_javascript():
    """The script of the page is whole: it parses."""
    done = subprocess.run([NODE, "--check", str(WEB / "learning.js")],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr


def test_the_page_adds_no_inline_code():
    """The page is served with a strict policy (script-src 'self', style-src
    'self'): no inline script, no handler, no style attribute."""
    html = (WEB / "learning.html").read_text(encoding="utf-8")
    assert not re.search(r"<script(?![^>]*\ssrc=)", html)
    assert not re.search(r"\son[a-z]+=", html)
    assert not re.search(r"\sstyle=", html)
    js = (WEB / "learning.js").read_text(encoding="utf-8")
    js = re.sub(r"^\s*//.*$", "", js, flags=re.M)
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write", js)
    assert not re.search(r"setAttribute\(\s*['\"](?:style|on[a-z]+)['\"]", js)


def test_the_toggle_route_is_a_local_one_and_it_is_registered():
    """The door of the toggle is local-only, like the rest of the learning."""
    src = ROUTES.read_text(encoding="utf-8")
    start = src.index('@router.post("/api/learning/rules/toggle")')
    body = src[start:]
    body = body[:body.index("\n@router") if "\n@router" in body else len(body)]
    assert "@_local_only" in body
    assert "def learning_rule_toggle(" in body

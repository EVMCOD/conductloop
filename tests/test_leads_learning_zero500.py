"""The write endpoints of the leads and of the learning, with the bodies a
client can send (task #191).

No malformed payload of a client can turn into a 500 of the server: a body
that is not JSON, a body that is JSON but not an object, a number where a
text belongs, a text where a number belongs, an id that is not a number, an
id too big for the database, an id of a row that is not there — every one of
them is an answer of its own (400, 404) with a code the client can read.

The server of these tests stays on this machine: no provider, no key, no
network and no credit are ever spent here. The people in the fixtures are
fictional on purpose (``alex``, ``northwind``).
"""
from __future__ import annotations

import ast
import json
import re
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import routes_leads, routes_learning
from ops_dashboard.learning import LearningError
from ops_dashboard.learning import lessons as L
from ops_dashboard.learning import observations as OBS

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")

# The write endpoints of the leads (the local Mini-CRM).
LEAD_WRITES = (
    ("POST", "/api/leads"),
    ("POST", "/api/leads/import"),
    ("POST", "/api/leads/1/status"),
    ("PATCH", "/api/leads/1"),
    ("DELETE", "/api/leads/1"),
)

# The write endpoints of the learning: the votes, the rules, the
# observations, the settings of the page.
LEARNING_WRITES = (
    ("POST", "/api/learning/rules/toggle"),
    ("POST", "/api/learning/observations/approve"),
    ("POST", "/api/learning/observations/dismiss"),
    ("POST", "/api/learning/settings"),
    ("POST", "/api/learning/feedback"),
    ("POST", "/api/learning/feedback/delete"),
    ("POST", "/api/learning/failures/clear"),
    ("POST", "/api/learning/export"),
    ("POST", "/api/learning/impact/retire"),
    ("POST", "/api/learning/metrics/settings"),
    ("POST", "/api/learning/ranker/train"),
    ("POST", "/api/brain/citation-open"),
)

# The write endpoints that read a body: a body they cannot read is a 400
# of the route. The ones that take no body (a DELETE, a sweep of the log)
# ignore the body they are sent: they have nothing to read in it.
BODY_WRITES = (
    ("POST", "/api/leads"),
    ("POST", "/api/leads/import"),
    ("POST", "/api/leads/1/status"),
    ("PATCH", "/api/leads/1"),
    ("POST", "/api/learning/rules/toggle"),
    ("POST", "/api/learning/observations/approve"),
    ("POST", "/api/learning/observations/dismiss"),
    ("POST", "/api/learning/settings"),
    ("POST", "/api/learning/feedback"),
    ("POST", "/api/learning/feedback/delete"),
    ("POST", "/api/learning/export"),
    ("POST", "/api/learning/metrics/settings"),
    ("POST", "/api/brain/citation-open"),
)

# The paths of the groups asked with a method they do not have: the
# answer is the JSON of the group (a 404 with its code), never the plain
# text of the legacy chain.
OTHER_METHODS = (
    ("POST", "/api/leads/1"),
    ("PUT", "/api/leads/1"),
    ("GET", "/api/leads/1/status"),
    ("PATCH", "/api/leads/1/status"),
    ("DELETE", "/api/leads/1/status"),
    ("POST", "/api/learning/summary"),
    ("PUT", "/api/learning/feedback"),
    ("DELETE", "/api/learning/settings"),
)

# The bodies a client can send that are not the body of a route.
MALFORMED = (
    b"{not json",
    b"",
    b"null",
    b"[1,2]",
    b'"a string"',
    b"123",
    b'{"a": tru}',
    b'{"a": NaN}',
    b'{"a": Infinity}',
    b'{"a": -Infinity}',
    b'{"a": 1e400}',
    b"\xff\xfe not utf-8",
)

# The ids that no row of the database can ever have.
BAD_IDS = ("abc", "-1", "0", "1e5", "99999999999999999999", "1;drop", "%20", "+5", "1.0")

# The id of a row that is not there.
MISSING = 999999


# ── the server of the tests ────────────────────────────────────────────────

def _req(base: str, path: str, method: str = "POST", raw: bytes | None = b"{}"):
    """(status, the body, the content type) of a request.

    A 400, a 404 or a 500 is a status and not an exception: the tests are
    about them. ``raw`` is the body of the request as it goes on the wire.
    The path is quoted: an id of a client is not always a nice number.
    """
    url = base + urllib.parse.quote(path, safe="/")
    req = urllib.request.Request(url, data=raw, method=method)
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _json(raw: bytes) -> dict:
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _is_json_error(raw: bytes, ctype: str | None) -> bool:
    """The answer is a JSON with a code the client can read."""
    if not ctype or "json" not in ctype:
        return False
    data = _json(raw)
    return bool(data.get("error") or data.get("code"))


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine: its own
    database, its own secrets and its own config.

    The keychain of the machine that runs the test is never touched.
    """
    from ops_dashboard import db as _db
    from ops_dashboard.server import DashboardHandler

    dbp = tmp_path / "zero500.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPS_CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")
    monkeypatch.setattr(_db, "DB_PATH", dbp)
    _db.init_db()

    class _Quiet(DashboardHandler):
        def log_message(self, *args):     # the silence of every request
            pass

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _Quiet)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                     daemon=True).start()
    try:
        yield {"base": f"http://127.0.0.1:{port}", "tmp": tmp_path}
    finally:
        httpd.shutdown()
        httpd.server_close()


def _new_lead(server: dict, name: str = "Northwind") -> int:
    """A lead that is really there: the id of it."""
    status, raw, _ = _req(server["base"], "/api/leads", "POST",
                           json.dumps({"name": name}).encode())
    assert status == 201, raw[:200]
    return int(_json(raw)["lead"]["id"])


# ── the bodies that are not bodies ────────────────────────────────────────

def test_no_malformed_body_is_a_500(server):
    """Every write endpoint, with every body a client can send: the answer
    is a status of its own (a 4xx, or the 200 of a route that needs no
    body) and never a 500 of the server."""
    base = server["base"]
    for method, path in LEAD_WRITES + LEARNING_WRITES + OTHER_METHODS:
        for raw in MALFORMED:
            status, body, ctype = _req(base, path, method, raw)
            assert status < 500, (method, path, raw, status, body[:200])
            text = body.decode("utf-8", "replace")
            assert not any(m in text for m in _ERROR_MARKERS), (method, path, raw, text[:200])
            if status >= 400:
                assert _is_json_error(body, ctype), (method, path, raw, status, body[:200])


def test_the_other_methods_answer_json(server):
    """A path asked with a method it does not have answers with the JSON of
    the group (a 404 with its code), not with the plain text of the legacy
    chain: every answer of the API is JSON."""
    base = server["base"]
    for method, path in OTHER_METHODS:
        status, body, ctype = _req(base, path, method, b"{}")
        assert status == 404, (method, path, status, body[:200])
        assert _is_json_error(body, ctype), (method, path, status, body[:200])


def test_the_numbers_that_are_not_numbers_are_a_400(server):
    """``NaN`` and ``Infinity`` are not JSON numbers, and a number with too
    many digits is not a number the database can hold: the body that carries
    one is a 400 of the route (never a 500 of the server)."""
    base = server["base"]
    for raw in (b'{"id": NaN}', b'{"id": Infinity}', b'{"id": -Infinity}',
                b'{"id": 1e400}', b'{"message_id": 1e400}', b'{"rating": NaN}'):
        for method, path in BODY_WRITES:
            status, body, _ = _req(base, path, method, raw)
            assert status == 400, (method, path, raw, status, body[:200])
            assert _json(body).get("error"), (method, path, raw, body[:200])
        # The endpoints that take no body ignore it: their answer is the
        # one of the work they do, and never a 500 of the server.
        for method, path in (("DELETE", "/api/leads/1"),
                             ("POST", "/api/learning/failures/clear"),
                             ("POST", "/api/learning/impact/retire"),
                             ("POST", "/api/learning/ranker/train")):
            status, body, ctype = _req(base, path, method, raw)
            assert status < 500, (method, path, raw, status, body[:200])
            if status >= 400:
                assert _is_json_error(body, ctype), (method, path, raw, status, body[:200])


# ── the types that are not the types ──────────────────────────────────────

def test_the_wrong_types_are_a_400(server):
    """A text where a number belongs, a number where a text belongs, an
    object where anything belongs: a 400 of the route, never a 500."""
    lid = _new_lead(server)
    cases = (
        ("POST", "/api/leads", {"name": {"a": 1}}),
        ("POST", "/api/leads", {"name": ["a"]}),
        ("POST", "/api/leads", {"name": True}),
        ("POST", "/api/leads", {"name": 5, "status": {"a": 1}}),
        ("POST", "/api/leads", {"name": "x", "notes": {"a": 1}}),
        ("POST", "/api/leads", {"name": "x", "company": ["a"]}),
        ("POST", "/api/leads", {"name": "x", "status": 5}),
        ("POST", "/api/leads", {"name": "x", "status": True}),
        ("POST", "/api/leads", {"name": ""}),
        ("POST", "/api/leads/import", {"csv": 5}),
        ("POST", "/api/leads/import", {"csv": ["a"]}),
        ("PATCH", f"/api/leads/{lid}", {"status": {"a": 1}}),
        ("PATCH", f"/api/leads/{lid}", {"notes": ["a"]}),
        ("PATCH", f"/api/leads/{lid}", {"name": ""}),
        ("POST", f"/api/leads/{lid}/status", {"status": {"a": 1}}),
        ("POST", f"/api/leads/{lid}/status", {"status": 5}),
        ("POST", "/api/learning/rules/toggle", {"id": "1", "enabled": True}),
        ("POST", "/api/learning/rules/toggle", {"id": 1, "enabled": "yes"}),
        ("POST", "/api/learning/rules/toggle", {"id": 1.5, "enabled": True}),
        ("POST", "/api/learning/rules/toggle", {"id": True, "enabled": True}),
        ("POST", "/api/learning/rules/toggle", {"id": 10 ** 30, "enabled": True}),
        ("POST", "/api/learning/observations/approve", {"id": "1"}),
        ("POST", "/api/learning/observations/approve", {"id": 1, "scope": {"a": 1}}),
        ("POST", "/api/learning/observations/dismiss", {"id": "1"}),
        ("POST", "/api/learning/observations/dismiss", {"id": 1.5}),
        ("POST", "/api/learning/settings", {"failure_log_enabled": "yes"}),
        ("POST", "/api/learning/settings", {"failure_log_enabled": 1}),
        ("POST", "/api/learning/feedback", {"target_kind": "brain_message", "rating": "1"}),
        ("POST", "/api/learning/feedback", {"target_kind": "brain_message", "rating": True}),
        ("POST", "/api/learning/feedback", {"target_kind": "brain_message", "rating": 1,
                                            "message_id": {"a": 1}}),
        ("POST", "/api/learning/feedback", {"target_kind": "brain_message", "rating": 1,
                                            "conversation_id": "1"}),
        ("POST", "/api/learning/feedback", {"target_kind": "brain_message", "rating": 1,
                                            "comment": {"a": 1}}),
        ("POST", "/api/learning/feedback", {"target_kind": "brain_message", "rating": 1,
                                            "reason_code": {"a": 1}}),
        ("POST", "/api/learning/feedback", {"target_kind": "nope", "rating": 1}),
        ("POST", "/api/learning/feedback/delete", {"id": "1"}),
        ("POST", "/api/learning/feedback/delete", {"id": 1.5}),
        ("POST", "/api/learning/metrics/settings", {"ab_holdout_pct": "x"}),
        ("POST", "/api/learning/metrics/settings", {"curator_enabled": "x"}),
        ("POST", "/api/brain/citation-open", {"path": 5}),
        ("POST", "/api/brain/citation-open", {"path": "x", "source": {"a": 1}}),
        ("POST", "/api/brain/citation-open", {"path": "x", "message_id": "1"}),
        ("POST", "/api/brain/citation-open", {"path": "x", "conversation_id": 1.5}),
        ("POST", "/api/brain/citation-open", {"path": "x", "event_kind": {"a": 1}}),
    )
    base = server["base"]
    for method, path, body in cases:
        status, raw, _ = _req(base, path, method, json.dumps(body).encode())
        assert status == 400, (method, path, body, status, raw[:200])
        assert _json(raw).get("error"), (method, path, body, raw[:200])


def test_a_lead_that_is_there_still_answers(server):
    """The hardening does not close the door: a lead is captured, read,
    changed, moved along the workflow and removed, and every answer is the
    one it was before."""
    base = server["base"]
    lid = _new_lead(server)
    status, raw, _ = _req(base, f"/api/leads/{lid}", "GET")
    assert status == 200, raw[:200]
    assert _json(raw)["lead"]["name"] == "Northwind"

    status, raw, _ = _req(base, f"/api/leads/{lid}", "PATCH",
                           json.dumps({"company": "Northwind SL", "notes": "warm"}).encode())
    assert status == 200, raw[:200]
    assert _json(raw)["lead"]["company"] == "Northwind SL"

    status, raw, _ = _req(base, f"/api/leads/{lid}/status", "POST",
                           json.dumps({"status": "draft_ready"}).encode())
    assert status == 200, raw[:200]
    assert _json(raw)["lead"]["status"] == "draft_ready"

    status, raw, _ = _req(base, f"/api/leads/{lid}", "DELETE")
    assert status == 200, raw[:200]
    status, raw, _ = _req(base, f"/api/leads/{lid}", "GET")
    assert status == 404, raw[:200]
    assert _json(raw).get("error"), raw[:200]


def test_a_rule_that_is_there_still_answers(server):
    """The same for a rule of the learning: it is turned off and turned on
    again, and the answer is the rule as it is now."""
    base = server["base"]
    rule = L.create_manual("Always ask before a delete")
    status, raw, _ = _req(base, "/api/learning/rules/toggle", "POST",
                           json.dumps({"id": int(rule["id"]), "enabled": False}).encode())
    assert status == 200, raw[:200]
    assert _json(raw)["rule"]["status"] == "disabled"
    status, raw, _ = _req(base, "/api/learning/rules/toggle", "POST",
                           json.dumps({"id": int(rule["id"]), "enabled": True}).encode())
    assert status == 200, raw[:200]
    assert _json(raw)["rule"]["status"] == "active"


def test_an_observation_that_is_there_still_answers(server):
    """And for an observation of a session that ended badly: it is turned
    into a lesson and it can be thrown away."""
    base = server["base"]
    row = OBS.record("blocked", "the test of the observation failed")
    assert row, "the observation was not recorded"
    oid = int(row["id"])
    status, raw, _ = _req(base, "/api/learning/observations/approve", "POST",
                           json.dumps({"id": oid}).encode())
    assert status == 200, raw[:200]
    assert _json(raw)["lesson"]["status"] == "active"
    status, raw, _ = _req(base, "/api/learning/observations/dismiss", "POST",
                           json.dumps({"id": oid}).encode())
    assert status == 200, raw[:200]


# ── the ids that no row can ever have ─────────────────────────────────────

def test_the_ids_that_no_row_can_have_are_a_400_or_a_404(server):
    """A name is not an id, a negative id is not a row, an id too big for
    the database is not a row either: a 400 or a 404 of the route, never a
    500 of the server."""
    base = server["base"]
    for sid in BAD_IDS:
        for method, tail in (("GET", ""), ("PATCH", ""), ("DELETE", ""), ("POST", "/status")):
            path = f"/api/leads/{sid}{tail}"
            status, body, ctype = _req(base, path, method, b"{}")
            assert status in (400, 404), (method, path, status, body[:200])
            assert _is_json_error(body, ctype), (method, path, status, body[:200])


def test_the_rows_that_are_not_there_are_a_404(server):
    """The id of a lead, of a rule, of an observation or of a vote that is
    not there: a 404 of the route, never a 500."""
    base = server["base"]
    for method, tail in (("GET", ""), ("PATCH", ""), ("DELETE", ""), ("POST", "/status")):
        path = f"/api/leads/{MISSING}{tail}"
        status, body, ctype = _req(base, path, method, b"{}")
        assert status == 404, (method, path, status, body[:200])
        assert _is_json_error(body, ctype), (method, path, status, body[:200])

    for path, body in (
        ("/api/learning/rules/toggle", {"id": MISSING, "enabled": False}),
        ("/api/learning/observations/approve", {"id": MISSING}),
        ("/api/learning/observations/dismiss", {"id": MISSING}),
        ("/api/learning/feedback/delete", {"id": MISSING}),
    ):
        status, raw, ctype = _req(base, path, "POST", json.dumps(body).encode())
        assert status == 404, (path, body, status, raw[:200])
        assert _is_json_error(raw, ctype), (path, body, status, raw[:200])


# ── the helpers of the routes, on their own ────────────────────────────────

def test_the_text_of_a_field_is_checked():
    """The value of a field of a lead: a number is written as its text, a
    boolean, an object and a list are refused (a ValueError the route
    answers with a 400)."""
    assert routes_leads._field("name", "Northwind") == "Northwind"
    assert routes_leads._field("name", 5) == "5"
    assert routes_leads._field("name", None) == ""
    for value in (True, False, {"a": 1}, ["a"], float("inf"), float("nan")):
        with pytest.raises(ValueError):
            routes_leads._field("name", value)


def test_the_state_of_a_lead_is_checked():
    """The state of the workflow: one of the steps, or nothing."""
    assert routes_leads._status("new") == "new"
    assert routes_leads._status(None, default="new") == "new"
    for value in (5, True, {"a": 1}, ["new"], "not a step"):
        assert routes_leads._status(value) is None


def test_the_id_of_a_body_is_checked():
    """The id of a body of the learning: a whole number the database can
    hold, or nothing at all."""
    assert routes_learning._opt_id({}, "id") is None
    assert routes_learning._opt_id({"id": 7}, "id") == 7
    for value in ("1", 1.5, True, 10 ** 30, [1], {"a": 1}):
        with pytest.raises(LearningError):
            routes_learning._opt_id({"id": value}, "id")


def test_the_numbers_of_a_body_are_numbers():
    """``NaN`` and ``Infinity`` are not JSON numbers, and ``1e400`` is not a
    number the database can hold: the body is refused before any route
    reads it."""
    with pytest.raises(routes_learning._NotANumber):
        routes_learning._reject_constant("NaN")
    with pytest.raises(routes_learning._NotANumber):
        routes_learning._finite_float("1e400")
    assert routes_learning._finite_float("1.5") == 1.5


# ── the SQL of the body is data, not code ──────────────────────────────────

def test_the_sql_of_a_body_is_data_and_not_code(server):
    """A body that looks like SQL is stored as text: the queries of the
    store are parameterized, so the row comes back as it was written and
    the tables are still there."""
    base = server["base"]
    payload = "'; DROP TABLE leads; --"
    status, body, _ = _req(base, "/api/leads", "POST",
                           json.dumps({"name": payload, "notes": payload}).encode())
    assert status == 201, body[:200]
    status, body, _ = _req(base, "/api/leads", "GET")
    assert status == 200, body[:200]
    assert any(lead.get("name") == payload for lead in _json(body)["leads"]), body[:400]
    # The table is still there: the leads are still listed.
    assert _json(body)["leads"], body[:200]


# The words that say "this string is a query": the string starts a
# statement, or it is a part of one.
_SQL_START = re.compile(r"^\s*(SELECT|INSERT|UPDATE|DELETE|REPLACE|WITH)\b", re.IGNORECASE)
_SQL_PART = re.compile(r"(WHERE |FROM |SET |JOIN |VALUES|LIKE |ORDER BY |GROUP BY )")


def _is_a_fragment(node, allowed: set[str]) -> bool:
    """True when the thing an f-string carries is a fragment of the code and
    not a value of a request."""
    if isinstance(node, ast.Name):
        return node.id in allowed
    if isinstance(node, ast.Call):
        # ``", ".join(...)``: the placeholders of a query.
        return isinstance(node.func, ast.Attribute) and node.func.attr == "join"
    return False


def test_the_sql_of_the_touched_modules_is_parameterized():
    """No query of the modules the endpoints touch pastes the value of a
    request into the SQL: every value travels as a parameter (``?``), and
    the only things an f-string carries are the fragments of the code."""
    root = Path(__file__).resolve().parent.parent / "ops_dashboard"
    # The fragments of the code the f-strings of the modules carry: the name
    # of a column of a whitelist and the placeholders of a query. Nothing
    # else is allowed in a query.
    allowed_by_module = {
        "db_leads.py": {"col", "sets"},
        "learning/lessons.py": {"marks"},
    }
    modules = ("routes_leads.py", "routes_learning.py", "db_leads.py",
               "learning/store.py", "learning/observations.py", "learning/ranker.py",
               "learning/lessons.py")
    checked = 0
    for name in modules:
        tree = ast.parse((root / name).read_text(encoding="utf-8"))
        allowed = allowed_by_module.get(name, set())
        for node in ast.walk(tree):
            # A query that is a plain text: no ``%s`` and no ``%``.
            if (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr in ("execute", "executemany", "executescript")):
                sql = node.args[0] if node.args else None
                if isinstance(sql, ast.Constant) and isinstance(sql.value, str):
                    assert not re.search(r"%\(?[sd]\)|%\(", sql.value), (name, sql.value[:120])
                    if "?" in sql.value:
                        assert len(node.args) >= 2, (name, sql.value[:120])
            # An f-string that is a query: only fragments of the code in it.
            if not isinstance(node, ast.JoinedStr):
                continue
            literal = "".join(part.value for part in node.values
                              if isinstance(part, ast.Constant) and isinstance(part.value, str))
            if not (_SQL_START.match(literal) or _SQL_PART.search(literal)):
                continue
            checked += 1
            for value in node.values:
                if not isinstance(value, ast.FormattedValue):
                    continue
                assert _is_a_fragment(value.value, allowed), \
                    (name, ast.dump(value.value)[:120])
    assert checked, "no query of the modules was checked"

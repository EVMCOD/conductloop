"""The signed inbound webhooks: the library, the API, the HMAC and the page.

Task #283 adds the signed inbound webhooks of ConductLoop (inspired by
Hermes Agent 1.0 and OpenClaw 2.0): an external service (GitHub, Stripe,
Linear, Zapier) signs the body of a delivery with HMAC-SHA256 and the app
runs a TaskFlow.

What is checked here:

* the library: a webhook is created with a slug and a one-time secret, the
  secret is never in the list (nor in any answer of the API), and deleting
  a webhook forgets its secret too;
* the signature: the constant-time verification of the header
  ``X-Webhook-Signature-V2`` (with or without the ``sha256=`` in front,
  with one signature or with many);
* the API: 201 when a webhook is written, 200 for the list, 404 for a slug
  that is not there, 401 for a delivery without a signature (or with the
  wrong one), 400 for a body that is not JSON, and 200 with the id of the
  run for a delivery that is right. Never a 500;
* the page: the card of the webhooks, the form that writes one, the
  one-time secret, and no inline code at all (the strict policy of the
  server allows none: no inline script, no inline style, no handler);
* the words: the two dictionaries have exactly the same keys and the same
  placeholders in them.

    pytest tests/test_inbound_webhooks.py -q
"""
from __future__ import annotations

import hashlib
import hmac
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

from ops_dashboard import inbound_webhooks

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

HTML = (WEB / "workflows.html").read_text(encoding="utf-8")
SCRIPT = (WEB / "workflows.js").read_text(encoding="utf-8")
STYLE = (WEB / "workflows.css").read_text(encoding="utf-8")

# The secret of the tests: a fake one, written here in the open. It never
# opens a door of a machine that matters.
FAKE_SECRET = "webhookDummySecretForTests01"

# The header the signature comes in.
HEADER = inbound_webhooks.SIGNATURE_HEADER

# The words of the webhooks, in both languages.
WEBHOOK_WORDS = (
    "wh_title",
    "wh_sub",
    "wh_name",
    "wh_taskflow",
    "wh_create",
    "wh_secret_hint",
    "wh_copy_secret",
    "wh_copy_url",
    "wh_signature_hint",
    "wh_empty",
    "wh_delete",
    "wh_hits",
    "wh_failed_load",
    "wh_created",
    "wh_deleted",
    "wh_failed_create",
    "wh_failed_delete",
    "wh_name_required",
    "wh_taskflow_required",
    "wh_copy_failed",
    "wh_secret_copied",
    "wh_url_copied",
)


# ── the environment of the tests ────────────────────────────────────────────

@pytest.fixture(scope="module")
def env(tmp_path_factory):
    """A throwaway database and a throwaway place for the secrets."""
    data_dir = tmp_path_factory.mktemp("inbound-webhooks")
    db_path = data_dir / "webhooks.db"

    patch = pytest.MonkeyPatch()
    patch.setenv("CONDUCTLOOP_DB_PATH", str(db_path))
    patch.setenv("OPS_DATA_DIR", str(data_dir))
    patch.setenv("OPS_SECRETS_DIR", str(data_dir / "secrets"))
    patch.setenv("OPS_DISABLE_KEYCHAIN", "1")

    from ops_dashboard import db

    patch.setattr(db, "DB_PATH", db_path)
    db.init_db()
    try:
        yield data_dir
    finally:
        patch.undo()


# ── the signature ───────────────────────────────────────────────────────────

def test_the_signature_is_the_hmac_sha256_of_the_body():
    """The other side computes it the same way: the secret is the key,
    the raw body is the message, and the answer is the hex digest."""
    body = b'{"action":"opened"}'
    expected = hmac.new(FAKE_SECRET.encode(), body, hashlib.sha256).hexdigest()
    assert inbound_webhooks.sign(FAKE_SECRET, body) == expected


def test_a_signature_with_the_algorithm_in_front_is_accepted():
    body = b'{"action":"opened"}'
    signature = inbound_webhooks.sign(FAKE_SECRET, body)
    assert inbound_webhooks.verify_signature(FAKE_SECRET, body, "sha256=" + signature)


def test_a_bare_signature_is_accepted():
    body = b'{"action":"opened"}'
    signature = inbound_webhooks.sign(FAKE_SECRET, body)
    assert inbound_webhooks.verify_signature(FAKE_SECRET, body, signature)


def test_a_signature_of_another_body_is_refused():
    body = b'{"action":"opened"}'
    signature = inbound_webhooks.sign(FAKE_SECRET, b'{"action":"closed"}')
    assert not inbound_webhooks.verify_signature(FAKE_SECRET, body, signature)


def test_a_signature_of_another_secret_is_refused():
    body = b'{"action":"opened"}'
    signature = inbound_webhooks.sign("anotherDummySecretForTests02", body)
    assert not inbound_webhooks.verify_signature(FAKE_SECRET, body, signature)


def test_a_missing_signature_is_refused():
    assert not inbound_webhooks.verify_signature(FAKE_SECRET, b"{}", None)
    assert not inbound_webhooks.verify_signature(FAKE_SECRET, b"{}", "")
    assert not inbound_webhooks.verify_signature(FAKE_SECRET, b"{}", "   ")


def test_a_signature_that_is_not_a_digest_is_refused():
    body = b'{"action":"opened"}'
    assert not inbound_webhooks.verify_signature(FAKE_SECRET, body, "sha256=abc")
    assert not inbound_webhooks.verify_signature(FAKE_SECRET, body, "not-a-signature")
    assert not inbound_webhooks.verify_signature(FAKE_SECRET, body, "sha1=" + "a" * 40)


def test_a_signature_of_another_algorithm_is_refused():
    body = b'{"action":"opened"}'
    signature = inbound_webhooks.sign(FAKE_SECRET, body)
    assert not inbound_webhooks.verify_signature(FAKE_SECRET, body, "md5=" + signature)


def test_several_signatures_are_accepted_when_one_of_them_is_right():
    """Stripe sends one signature per version of its scheme: the delivery
    is right when one of them is the signature of the body."""
    body = b'{"action":"opened"}'
    signature = inbound_webhooks.sign(FAKE_SECRET, body)
    header = "sha256=" + ("0" * 64) + ", sha256=" + signature
    assert inbound_webhooks.verify_signature(FAKE_SECRET, body, header)


def test_the_comparison_is_constant_time():
    """The comparison is ``hmac.compare_digest``: the time it takes must
    not say how much of the signature was right."""
    body = b'{"action":"opened"}'
    wrong = "0" * 63 + "1"
    assert not inbound_webhooks.verify_signature(FAKE_SECRET, body, wrong)
    source = Path(inbound_webhooks.__file__).read_text(encoding="utf-8")
    assert "hmac.compare_digest" in source


def test_a_signature_that_is_not_hex_is_refused():
    body = b'{"action":"opened"}'
    assert not inbound_webhooks.verify_signature(FAKE_SECRET, body, "z" * 64)


# ── the library ─────────────────────────────────────────────────────────────

def test_a_webhook_is_created_with_a_slug_and_a_one_time_secret(env):
    hook = inbound_webhooks.create_webhook("GitHub pushes", "code_review_ship")
    assert hook["slug"]
    assert re.match(r"^[a-z0-9][a-z0-9-]{2,63}$", hook["slug"])
    assert hook["name"] == "GitHub pushes"
    assert hook["taskflow_id"] == "code_review_ship"
    assert hook["secret"]
    assert isinstance(hook["secret"], str)


def test_the_secret_of_a_webhook_is_never_in_the_list(env):
    hook = inbound_webhooks.create_webhook("Stripe charges", "lead_to_proposal")
    hooks = inbound_webhooks.list_webhooks()
    assert hooks
    for row in hooks:
        assert "secret" not in row
        assert "secret_hash" not in row
        assert "secret_ref" not in row
        assert hook["secret"] not in json.dumps(row)
    assert inbound_webhooks.get_webhook(hook["slug"])["slug"] == hook["slug"]


def test_the_database_holds_the_hash_of_the_secret_and_not_the_secret(env):
    """A copy of the database never opens a door: what is in it is the
    SHA-256 of the secret and a pointer to it."""
    from ops_dashboard import db

    hook = inbound_webhooks.create_webhook("Linear issues", "ticket_escalation")
    with db.db() as conn:
        row = conn.execute(
            "SELECT secret_hash, secret_ref FROM inbound_webhooks WHERE slug = ?",
            (hook["slug"],)).fetchone()
    assert row is not None
    assert row["secret_hash"] == hashlib.sha256(
        hook["secret"].encode("utf-8")).hexdigest()
    assert row["secret_hash"] != hook["secret"]
    assert hook["secret"] not in row["secret_hash"]
    assert row["secret_ref"]


def test_deleting_a_webhook_forgets_it_and_its_secret(env):
    hook = inbound_webhooks.create_webhook("Zapier zaps", "weekly_executive_brief")
    slug = hook["slug"]
    assert inbound_webhooks.delete_webhook(slug) is True
    assert inbound_webhooks.get_webhook(slug) is None
    assert all(row["slug"] != slug for row in inbound_webhooks.list_webhooks())
    # The secret is gone too: the door does not open any more.
    with pytest.raises(inbound_webhooks.WebhookError) as caught:
        inbound_webhooks.trigger_webhook(
            slug, b"{}", inbound_webhooks.sign(hook["secret"], b"{}"))
    assert caught.value.status == 404


def test_deleting_a_webhook_that_is_not_there_says_so(env):
    assert inbound_webhooks.delete_webhook("no-such-webhook") is False
    assert inbound_webhooks.delete_webhook("") is False


def test_a_webhook_that_is_not_well_written_is_refused(env):
    """A body that a person wrote wrong is a mistake of the caller: the
    module says so, and nothing is written."""
    for name, taskflow_id in (
        (None, "code_review_ship"),
        ("", "code_review_ship"),
        ("   ", "code_review_ship"),
        (42, "code_review_ship"),
        ("ok", None),
        ("ok", 42),
        ("ok", "no-such-taskflow"),
    ):
        with pytest.raises(inbound_webhooks.WebhookError):
            inbound_webhooks.create_webhook(name, taskflow_id)


def test_the_refusal_of_the_module_carries_the_code_and_the_status(env):
    with pytest.raises(inbound_webhooks.WebhookError) as caught:
        inbound_webhooks.create_webhook("ok", "no-such-taskflow")
    assert caught.value.code == "not_found"
    assert caught.value.status == 404
    with pytest.raises(inbound_webhooks.WebhookError) as caught:
        inbound_webhooks.create_webhook("ok", None)
    assert caught.value.status == 400


def test_a_delivery_that_is_right_runs_the_playbook_and_is_counted(env):
    hook = inbound_webhooks.create_webhook("Pushes", "morning_health_check")
    body = json.dumps(dict(note="the nightly build")).encode("utf-8")
    signature = inbound_webhooks.sign(hook["secret"], body)
    result = inbound_webhooks.trigger_webhook(hook["slug"], body, signature)
    assert result["taskflow_id"] == "morning_health_check"
    assert isinstance(result["run_id"], int) and result["run_id"] > 0
    row = inbound_webhooks.get_webhook(hook["slug"])
    assert row["hit_count"] == 1
    assert row["last_hit_at"]


def test_a_delivery_without_a_signature_runs_nothing(env):
    hook = inbound_webhooks.create_webhook("No signature", "morning_health_check")
    with pytest.raises(inbound_webhooks.WebhookError) as caught:
        inbound_webhooks.trigger_webhook(hook["slug"], b"{}", None)
    assert caught.value.status == 401
    assert caught.value.code == "invalid_signature"
    assert inbound_webhooks.get_webhook(hook["slug"])["hit_count"] == 0


def test_a_delivery_to_a_slug_that_is_not_there_is_a_404(env):
    with pytest.raises(inbound_webhooks.WebhookError) as caught:
        inbound_webhooks.trigger_webhook("no-such-webhook", b"{}", "sha256=" + "0" * 64)
    assert caught.value.status == 404


def test_a_delivery_with_a_body_that_is_not_json_is_a_400(env):
    hook = inbound_webhooks.create_webhook("Broken body", "morning_health_check")
    body = b"this is not json"
    signature = inbound_webhooks.sign(hook["secret"], body)
    with pytest.raises(inbound_webhooks.WebhookError) as caught:
        inbound_webhooks.trigger_webhook(hook["slug"], body, signature)
    assert caught.value.status == 400
    assert caught.value.code == "bad_json"


def test_the_migration_creates_the_table(env):
    """The table of the webhooks is created by the migration 66."""
    from ops_dashboard import db, migrations

    versions = {version for version, _title, _fn in migrations.MIGRATIONS}
    assert 66 in versions
    with db.db() as conn:
        columns = [row["name"] for row in conn.execute(
            "PRAGMA table_info(inbound_webhooks)").fetchall()]
    for column in ("slug", "name", "taskflow_id", "secret_hash", "secret_ref",
                   "enabled", "hit_count", "last_hit_at", "created_at"):
        assert column in columns, column


# ── the server of the tests ────────────────────────────────────────────────

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def server(env):
    """The real handler on a real port, with a throwaway database."""
    from ops_dashboard.server import DashboardHandler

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


def _get(base: str, path: str) -> tuple[int, dict]:
    """(status, the JSON of the answer)."""
    request = urllib.request.Request(base + path)
    request.add_header("Accept-Language", "en")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _post(base: str, path: str, payload=None, headers: dict | None = None) -> tuple[int, dict]:
    """A POST with a JSON body (a dict, or raw bytes for a broken body)."""
    if isinstance(payload, bytes):
        body = payload
    else:
        body = json.dumps(payload if payload is not None else dict()).encode("utf-8")
    request = urllib.request.Request(base + path, data=body, method="POST")
    request.add_header("Content-Type", "application/json")
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _delete(base: str, path: str) -> tuple[int, dict]:
    """A DELETE (the body is never there)."""
    request = urllib.request.Request(base + path, method="DELETE")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


# ── the API ─────────────────────────────────────────────────────────────────

def test_the_api_lists_the_webhooks_without_any_secret(server):
    status, body = _get(server, "/api/webhooks/inbound")
    assert status == 200
    assert body["ok"] is True
    assert isinstance(body["webhooks"], list)
    for row in body["webhooks"]:
        assert "slug" in row
        assert "name" in row
        assert "taskflow_id" in row
        assert "hit_count" in row
        assert "secret" not in row
        assert "secret_hash" not in row
        assert "secret_ref" not in row


def test_the_api_writes_a_webhook_and_gives_the_secret_once(server):
    status, body = _post(server, "/api/webhooks/inbound", dict(
        name="GitHub pushes", taskflow_id="code_review_ship"))
    assert status == 201
    assert body["ok"] is True
    assert body["slug"]
    assert body["url"].endswith("/api/webhooks/inbound/" + body["slug"])
    assert body["secret"]
    # The secret is shown once: the list does not have it any more.
    _status, listed = _get(server, "/api/webhooks/inbound")
    for row in listed["webhooks"]:
        assert row["slug"] != body["slug"] or body["secret"] not in json.dumps(row)
    assert body["secret"] not in json.dumps(listed)


def test_the_api_refuses_a_webhook_without_a_name(server):
    status, body = _post(server, "/api/webhooks/inbound", dict(taskflow_id="code_review_ship"))
    assert status == 400
    assert body["ok"] is False
    assert body["error"]


def test_the_api_refuses_a_webhook_of_a_playbook_that_is_not_there(server):
    status, body = _post(server, "/api/webhooks/inbound", dict(
        name="Nothing", taskflow_id="no-such-taskflow"))
    assert status == 404
    assert body["ok"] is False
    assert body["error"] == "not_found"


@pytest.mark.parametrize("payload", [
    dict(name="ok", taskflow_id=42),
    dict(name="ok", taskflow_id=None),
    dict(name=42, taskflow_id="code_review_ship"),
    dict(name=None, taskflow_id="code_review_ship"),
    dict(name="x" * 500, taskflow_id="code_review_ship"),
])
def test_the_api_never_answers_500_to_a_body_that_is_wrong(server, payload):
    """A body that a person wrote wrong is a mistake of the caller: the
    answer is a 400 (or a 404), never a 500 of the server."""
    status, body = _post(server, "/api/webhooks/inbound", payload)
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
])
def test_the_api_never_answers_500_to_a_body_that_is_not_json(server, payload):
    status, body = _post(server, "/api/webhooks/inbound", payload)
    assert status in (400, 404), payload
    assert status != 500
    assert body["ok"] is False
    assert body["error"]


def test_the_api_forgets_a_webhook(server):
    _status, created = _post(server, "/api/webhooks/inbound", dict(
        name="To forget", taskflow_id="ticket_escalation"))
    slug = created["slug"]
    status, body = _delete(server, "/api/webhooks/inbound/" + slug)
    assert status == 200
    assert body["ok"] is True
    # The second time there is nothing to forget.
    status, body = _delete(server, "/api/webhooks/inbound/" + slug)
    assert status == 404
    assert body["ok"] is False
    assert body["error"] == "not_found"


def test_the_api_says_404_when_the_webhook_is_not_there(server):
    status, body = _delete(server, "/api/webhooks/inbound/no-such-webhook")
    assert status == 404
    assert body["ok"] is False


# ── the delivery ────────────────────────────────────────────────────────────

def _sig(value: str) -> dict:
    """The headers of a delivery: the signature and nothing else."""
    return dict([(HEADER, value)])


def _webhook_with_a_known_secret(name: str, taskflow_id: str) -> dict:
    """A webhook whose secret the test knows: the fake one."""
    return inbound_webhooks.create_webhook(name, taskflow_id, secret=FAKE_SECRET)


def test_a_delivery_without_a_signature_is_a_401(server):
    hook = _webhook_with_a_known_secret("Unsigned", "code_review_ship")
    status, body = _post(server, "/api/webhooks/inbound/" + hook["slug"],
                         dict(action="opened"))
    assert status == 401
    assert body["ok"] is False
    assert body["error"] == "invalid_signature"


def test_a_delivery_with_the_wrong_signature_is_a_401(server):
    hook = _webhook_with_a_known_secret("Wrong signature", "code_review_ship")
    body = json.dumps(dict(action="opened")).encode("utf-8")
    wrong = hmac.new(b"anotherDummySecretForTests02", body, hashlib.sha256).hexdigest()
    status, answer = _post(server, "/api/webhooks/inbound/" + hook["slug"], body,
                            headers=_sig("sha256=" + wrong))
    assert status == 401
    assert answer["ok"] is False
    assert answer["error"] == "invalid_signature"


def test_a_delivery_with_the_right_signature_runs_the_taskflow(server):
    hook = _webhook_with_a_known_secret("Signed", "code_review_ship")
    body = json.dumps(dict(action="opened")).encode("utf-8")
    signature = inbound_webhooks.sign(FAKE_SECRET, body)
    status, answer = _post(server, "/api/webhooks/inbound/" + hook["slug"], body,
                            headers=_sig("sha256=" + signature))
    assert status == 200
    assert answer["ok"] is True
    assert isinstance(answer["run_id"], int) and answer["run_id"] > 0
    assert answer["taskflow_id"] == "code_review_ship"
    # The run is really there: the page of the runs shows it.
    _status, runs = _get(server, "/api/taskflows/runs?limit=5")
    assert runs["runs"][0]["run_id"] == answer["run_id"]
    assert runs["runs"][0]["template_id"] == "code_review_ship"
    # And the delivery was counted.
    _status, listed = _get(server, "/api/webhooks/inbound")
    row = [r for r in listed["webhooks"] if r["slug"] == hook["slug"]][0]
    assert row["hit_count"] == 1
    assert row["last_hit_at"]


def test_the_signature_may_come_without_the_algorithm_in_front(server):
    hook = _webhook_with_a_known_secret("Bare signature", "code_review_ship")
    body = json.dumps(dict(action="opened")).encode("utf-8")
    signature = inbound_webhooks.sign(FAKE_SECRET, body)
    status, answer = _post(server, "/api/webhooks/inbound/" + hook["slug"], body,
                            headers=_sig(signature))
    assert status == 200
    assert answer["ok"] is True


def test_the_api_refuses_a_delivery_to_a_slug_that_is_not_there(server):
    body = json.dumps(dict(action="opened")).encode("utf-8")
    signature = inbound_webhooks.sign(FAKE_SECRET, body)
    status, answer = _post(server, "/api/webhooks/inbound/no-such-webhook", body,
                            headers=_sig("sha256=" + signature))
    assert status == 404
    assert answer["ok"] is False
    assert answer["error"] == "not_found"


def test_the_api_refuses_a_delivery_with_a_body_that_is_not_json(server):
    hook = _webhook_with_a_known_secret("Broken body", "code_review_ship")
    body = b"this is not json"
    signature = inbound_webhooks.sign(FAKE_SECRET, body)
    status, answer = _post(server, "/api/webhooks/inbound/" + hook["slug"], body,
                            headers=_sig("sha256=" + signature))
    assert status == 400
    assert answer["ok"] is False
    assert answer["error"] == "bad_json"


@pytest.mark.parametrize("payload", [
    b"not json at all",
    b"",
    b"null",
])
def test_a_delivery_never_answers_500(server, payload):
    """A delivery is written by somebody else: every way of writing it
    wrong is a clean answer, never a 500 of the server."""
    hook = _webhook_with_a_known_secret("Never 500", "code_review_ship")
    status, answer = _post(server, "/api/webhooks/inbound/" + hook["slug"], payload)
    assert status != 500
    assert status in (400, 401, 404)
    assert answer["ok"] is False
    assert answer["error"]


def test_the_routes_are_registered():
    from ops_dashboard.routing import router

    registered = set(router.registered())
    assert ("GET", "/api/webhooks/inbound") in registered
    assert ("POST", "/api/webhooks/inbound") in registered
    assert ("DELETE", "/api/webhooks/inbound/<slug>") in registered
    assert ("POST", "/api/webhooks/inbound/<slug>") in registered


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


def test_the_page_has_the_card_of_the_webhooks():
    """The card is in the page: the form that writes a webhook, the list
    of them and the box of the one-time secret."""
    for marker in ('id="wf-webhooks"', 'id="wf-webhook-form"',
                   'id="wf-webhook-list"', 'id="wf-webhook-secret"',
                   'id="wf-webhook-name"', 'id="wf-webhook-taskflow"',
                   'id="wf-webhook-copy-secret"', 'id="wf-webhook-copy-url"'):
        assert marker in HTML, marker
    # The lines of the list are written by the script: the values of a
    # webhook are not in the page.
    assert "data-wh-delete" in SCRIPT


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


def test_the_script_asks_the_local_server_for_the_webhooks():
    """The page talks to the endpoints of the webhooks: the list, the new
    one and the one that is forgotten."""
    assert "/api/webhooks/inbound" in SCRIPT
    assert "loadWebhooks" in SCRIPT
    assert "createWebhook" in SCRIPT
    assert "deleteWebhook" in SCRIPT


def test_the_script_escapes_what_it_writes():
    """The names and the addresses of the webhooks end up in innerHTML:
    they are escaped, or a name with a tag in it runs in the webview."""
    assert "const esc =" in SCRIPT
    assert "esc(String(h.name || h.slug || ''))" in SCRIPT
    assert "esc(String(h.url || ''))" in SCRIPT


def test_the_styles_of_the_webhooks_are_in_the_stylesheet():
    """The strict policy allows no inline style, so the look of the
    section lives in workflows.css."""
    assert ".wf-webhook" in STYLE
    assert "wf-webhook-secret" in STYLE
    assert "wf-webhook-delete" in STYLE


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
    assert "wf-webhooks" in body


# ── the two languages ──────────────────────────────────────────────────────

def _words(locale: str) -> dict:
    data = json.loads((I18N / ("workflows." + locale + ".json")).read_text(encoding="utf-8"))
    return data["workflows"]


def test_the_words_of_the_webhooks_are_in_both_languages():
    """A word in one language and not in the other is a word nobody reads:
    the panel shows the key itself."""
    en = _words("en")
    es = _words("es")
    for key in WEBHOOK_WORDS:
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
    for key in WEBHOOK_WORDS:
        assert set(slots.findall(en[key])) == set(slots.findall(es[key])), key


def test_the_words_of_the_webhooks_are_translated():
    """The card of the webhooks speaks the language of the person."""
    en = _words("en")
    es = _words("es")
    assert en["wh_title"] != es["wh_title"]
    assert en["wh_create"] != es["wh_create"]
    assert en["wh_secret_hint"] != es["wh_secret_hint"]
    assert en["wh_empty"] != es["wh_empty"]


def test_the_words_of_the_webhooks_are_the_ones_the_page_uses():
    """Every word the page asks the translator for is in the dictionary."""
    for key in WEBHOOK_WORDS:
        assert "workflows." + key in HTML or "workflows." + key in SCRIPT, key


def test_the_api_refuses_a_broken_body_even_without_a_signature(server):
    """The body of a delivery is read before the signature is checked: a
    delivery that says nothing the app can read is a 400, not a 401."""
    hook = _webhook_with_a_known_secret("Broken body", "code_review_ship")
    status, answer = _post(server, "/api/webhooks/inbound/" + hook["slug"],
                           b"not json at all")
    assert status == 400
    assert answer["ok"] is False
    assert answer["error"] == "bad_json"

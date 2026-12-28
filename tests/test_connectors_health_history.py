"""The health of the connectors: the history of the syncs and the tokens
that no longer work (task #276).

A connector that stops working is silent: the vault has no new documents
and nothing says why. So every sync of a token connector leaves a row in
``connector_sync_history`` (how it ended, how many documents it ingested,
how long it took), and ``GET /api/connectors/health`` turns those rows into
the summary of the page and the banner of the expired tokens.

What matters here:

* the table exists, with its index, after the migration;
* a sync that worked, a sync whose token expired (401/403) and a sync that
  broke leave the right row;
* **no secret is ever written in the history** — not the token, not the
  header, not the credential;
* the endpoint answers 200 with the summary, the connectors and the alerts,
  and a limit that makes no sense is a clean 400 — never a 500;
* the page draws the banner and the state of the last sync on the cards,
  under the same strict policy as before (no inline code of any kind).

The provider is faked at the transport level, so nothing leaves the machine.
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

from ops_dashboard import connector_health
from ops_dashboard import db as dbmod

pytest.importorskip("cryptography")

from token_fake import FAKE_TOKEN, fake_recorded, make_fake, token_env  # noqa: E402

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard.connectors_token import base  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"
HTML = WEB / "connectors.html"
JS = WEB / "connectors.js"
TOKEN_JS = WEB / "connectors-token.js"
CSS = WEB / "connectors.css"

# The words of the banner and of the line of a card, in both languages.
HEALTH_WORDS = (
    "health_alerts_title",
    "health_alert_token_expired",
    "health_alert_last_sync",
    "last_sync_line",
    "last_sync_docs",
    "last_sync_never",
    "sync_status_ok",
    "sync_status_auth_error",
    "sync_status_error",
)


# ── the fixtures ────────────────────────────────────────────────────────────

@pytest.fixture
def env(tmp_path, monkeypatch):
    """A fresh database, with the migration applied."""
    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "health.db")
    dbmod.init_db()
    yield


@pytest.fixture
def sync_env(tmp_path):
    """The kit of the token connectors, with a faked provider."""
    rec = fake_recorded()
    with token_env(tmp_path, rec) as e:
        yield e
        base.unregister_connector("fakenotes")


@pytest.fixture
def server(tmp_path, monkeypatch):
    """The app's own server, on 127.0.0.1. No network."""
    from ops_dashboard import connector_tokens as tokens

    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "api.db")
    dbmod.init_db()
    prev_b = tokens.use_backend(tokens.MemoryBackend())

    from ops_dashboard.server import DashboardHandler

    class _Quiet(DashboardHandler):
        def log_message(self, *_a):
            pass

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    srv = ThreadingHTTPServer(("127.0.0.1", port), _Quiet)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.shutdown()
        srv.server_close()
        tokens.use_backend(prev_b)


def _get(url: str):
    """(status, body as JSON). A 400 is an answer, not a failure."""
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw or "{}")
        except ValueError:
            return e.code, {"raw": raw}


# ── the table ───────────────────────────────────────────────────────────────

def test_the_migration_creates_the_table_of_the_history(env):
    """The table is there, with its columns and its index."""
    with dbmod.db() as conn:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(connector_sync_history)")]
        assert cols == ["id", "slug", "status", "docs_count", "duration_ms",
                        "error_code", "error_message", "synced_at"]
        indexes = [r["name"] for r in conn.execute("PRAGMA index_list(connector_sync_history)")]
        assert "idx_connector_sync_history_slug_time" in indexes, indexes
        info = conn.execute("PRAGMA index_info(idx_connector_sync_history_slug_time)").fetchall()
        assert [r["name"] for r in info] == ["slug", "synced_at"]


def test_the_migration_is_the_next_one(env):
    """The migration is the last of the series, and it runs once."""
    from ops_dashboard import migrations

    with dbmod.db() as conn:
        assert migrations.current_version(conn) == max(v for v, _d, _f in migrations.MIGRATIONS)
        applied = conn.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE version = 63").fetchone()[0]
        assert applied == 1


# ── the rows ────────────────────────────────────────────────────────────────

def test_a_sync_that_worked_leaves_a_row(env):
    connector_health.record("github", "ok", docs_count=12, duration_ms=340)
    rows = connector_health.latest()
    assert len(rows) == 1
    row = rows[0]
    assert row["slug"] == "github"
    assert row["status"] == "ok"
    assert row["docs_count"] == 12
    assert row["duration_ms"] == 340
    assert row["synced_at"] > 0
    assert row["error_code"] is None and row["error_message"] is None


def test_a_row_never_carries_a_secret(env):
    """The history is a table of the database: a token must not end up in it."""
    connector_health.record(
        "github", "auth_error", error_code="unauthorized",
        error_message="the token ghp_abcdefghijklmnopqrstuvwxyz012345 was refused")
    row = connector_health.latest()[0]
    assert "ghp_abcdefghijklmnopqrstuvwxyz012345" not in json.dumps(row)
    assert row["error_code"] == "unauthorized"
    assert row["status"] == "auth_error"


def test_the_reason_of_a_failure_is_cut_short(env):
    """A row of the history is not a place for a novel."""
    connector_health.record("github", "error", error_code="http_error",
                            error_message="x" * 5000)
    row = connector_health.latest()[0]
    assert len(row["error_message"]) <= connector_health.MAX_MESSAGE


def test_the_last_sync_of_a_connector_is_the_newest_one(env):
    connector_health.record("github", "ok", docs_count=1, synced_at=100)
    connector_health.record("github", "auth_error", error_code="unauthorized", synced_at=200)
    connector_health.record("github", "ok", docs_count=5, synced_at=300)
    rows = connector_health.latest()
    assert len(rows) == 1
    assert rows[0]["status"] == "ok"
    assert rows[0]["docs_count"] == 5
    assert rows[0]["last_ok_at"] == 300


def test_the_history_of_one_connector_keeps_every_sync(env):
    for i in range(3):
        connector_health.record("github", "ok", docs_count=i, synced_at=100 + i)
    connector_health.record("linear", "ok", synced_at=150)
    rows = connector_health.history("github")
    assert [r["docs_count"] for r in rows] == [2, 1, 0]
    assert connector_health.history("linear")[0]["docs_count"] == 0
    assert connector_health.history("nothing") == []


# ── the summary and the alerts ──────────────────────────────────────────────

def test_the_health_says_how_many_connectors_are_tracked(env):
    connector_health.record("github", "ok", docs_count=3)
    connector_health.record("linear", "auth_error", error_code="unauthorized")
    connector_health.record("todoist", "error", error_code="http_error")
    answer = connector_health.health()
    assert answer["summary"] == {"total_tracked": 3, "healthy": 1,
                                  "auth_errors": 1, "errors": 1}
    assert len(answer["connectors"]) == 3


def test_the_alerts_are_the_connectors_with_an_expired_token(env):
    """The banner is for the tokens that no longer work: the person is the
    only one who can fix that."""
    connector_health.record("github", "ok", docs_count=3)
    connector_health.record("linear", "auth_error", error_code="unauthorized",
                            error_message="HTTP 401")
    answer = connector_health.health()
    assert [a["slug"] for a in answer["alerts"]] == ["linear"]
    assert answer["alerts"][0]["code"] == "auth_error"


def test_a_401_or_a_403_is_the_failure_of_an_expired_token():
    """The codes of the providers say it in their own words."""
    assert connector_health.is_auth_error("unauthorized") is True
    assert connector_health.is_auth_error("unauthorized", 401) is True
    assert connector_health.is_auth_error("whatever", 403) is True
    assert connector_health.is_auth_error("rate_limited", 429) is False
    assert connector_health.is_auth_error("http_error", 502) is False


def test_the_limit_of_the_health_is_never_the_whole_table(env):
    for i in range(5):
        connector_health.record(f"c{i}", "ok", synced_at=100 + i)
    assert len(connector_health.health(limit=2)["connectors"]) == 2
    assert len(connector_health.health(limit=0)["connectors"]) == 1      # clamped, never empty
    assert len(connector_health.health(limit="nonsense")["connectors"]) == 5


# ── the sync leaves its row ─────────────────────────────────────────────────

def test_a_sync_that_worked_is_recorded(sync_env):
    make_fake("keychain")
    base.connect("fakenotes", token=FAKE_TOKEN)
    base.run_sync("fakenotes")
    row = connector_health.latest()[0]
    assert row["slug"] == "fakenotes"
    assert row["status"] == "ok"
    assert row["docs_count"] == 2, "the row does not say how many documents came in"
    assert row["duration_ms"] >= 0
    assert row["synced_at"] > 0


def test_a_sync_with_an_expired_token_is_recorded_as_an_auth_error(sync_env):
    """The provider answers 401: the token expired or was revoked."""
    sync_env["rec"].entries.insert(0, {
        "method": "GET", "url": "https://api.notes.fake.test/notes",
        "status": 401, "json": {"error": "token expired"}})
    make_fake("keychain")
    base.connect("fakenotes", token=FAKE_TOKEN)
    with pytest.raises(actions.ActionError):
        base.run_sync("fakenotes")
    row = connector_health.latest()[0]
    assert row["status"] == "auth_error"
    assert row["error_code"] == "unauthorized"
    assert row["docs_count"] == 0
    assert [a["slug"] for a in connector_health.health()["alerts"]] == ["fakenotes"]


def test_a_sync_that_broke_is_recorded_as_an_error(sync_env):
    """Anything that is not a 401/403 is an error, not an expired token."""
    make_fake("keychain")
    base.connect("fakenotes", token=FAKE_TOKEN)
    nc = base.get("fakenotes")

    def boom(_client, _config):
        raise RuntimeError("the provider exploded")

    nc.sync = boom
    with pytest.raises(actions.ActionError):
        base.run_sync("fakenotes")
    row = connector_health.latest()[0]
    assert row["status"] == "error"
    assert row["error_code"] == "RuntimeError"
    assert connector_health.health()["alerts"] == []


def test_a_sync_that_never_ran_leaves_no_row(sync_env):
    """A connector that is not connected does not sync: there is nothing to
    record."""
    make_fake("keychain")
    with pytest.raises(actions.ActionError):
        base.run_sync("fakenotes")
    assert connector_health.latest() == []


def test_the_token_never_ends_up_in_the_history(sync_env):
    """The whole point: the history says how the sync ended, not what it
    was sent."""
    make_fake("keychain")
    base.connect("fakenotes", token=FAKE_TOKEN)
    base.run_sync("fakenotes")
    with dbmod.db() as conn:
        raw = conn.execute("SELECT * FROM connector_sync_history").fetchall()
    assert raw, "the sync left no row"
    for row in raw:
        for value in tuple(row):
            if isinstance(value, str):
                assert FAKE_TOKEN not in value


# ── the endpoint ────────────────────────────────────────────────────────────

def test_the_health_endpoint_answers(server):
    connector_health.record("github", "ok", docs_count=7)
    status, data = _get(server + "/api/connectors/health")
    assert status == 200
    assert data["ok"] is True
    assert data["summary"]["total_tracked"] == 1
    assert data["summary"]["healthy"] == 1
    assert data["connectors"][0]["slug"] == "github"
    assert data["connectors"][0]["docs_count"] == 7
    assert data["alerts"] == []


def test_the_endpoint_says_which_tokens_expired(server):
    connector_health.record("linear", "auth_error", error_code="unauthorized",
                            error_message="HTTP 401")
    status, data = _get(server + "/api/connectors/health")
    assert status == 200
    assert [a["slug"] for a in data["alerts"]] == ["linear"]
    assert data["summary"]["auth_errors"] == 1


def test_the_endpoint_answers_the_same_when_there_is_nothing(server):
    status, data = _get(server + "/api/connectors/health")
    assert status == 200
    assert data["summary"] == {"total_tracked": 0, "healthy": 0,
                               "auth_errors": 0, "errors": 0}
    assert data["connectors"] == [] and data["alerts"] == []


@pytest.mark.parametrize("limit", ["abc", "0", "-1", "-100", "1.5", "1e3", "0x10"])
def test_a_limit_that_makes_no_sense_is_a_clean_400(server, limit):
    """A limit the caller wrote wrong is a 400 of its own, never a 500."""
    status, data = _get(server + "/api/connectors/health?limit=" + urllib.request.quote(limit))
    assert status == 400, data
    assert data["ok"] is False
    assert data["error"] == "bad_limit"


def test_a_limit_that_is_huge_is_clamped_and_not_an_error(server):
    status, _data = _get(server + "/api/connectors/health?limit=99999999999999999999")
    assert status == 200


def test_a_limit_that_is_empty_is_the_default(server):
    for query in ("?limit=", "?limit=%20"):
        status, _data = _get(server + "/api/connectors/health" + query)
        assert status == 200, query


def test_the_endpoint_never_answers_a_500(server):
    """The sweep of the ways a caller can write the query string."""
    for query in ("", "?limit=1", "?limit=0", "?limit=-1", "?limit=abc",
                  "?limit=1e400", "?limit=999999999999999999999999",
                  "?limit=%20", "?limit=1&limit=2", "?limit=1.0",
                  "?other=1", "?limit=1&other=x"):
        status, _data = _get(server + "/api/connectors/health" + query)
        assert status in (200, 400), (query, status)


# ── the page ────────────────────────────────────────────────────────────────

def test_the_page_has_the_banner_of_the_expired_tokens():
    """The banner is in the markup, hidden until there is something to say."""
    html = HTML.read_text(encoding="utf-8")
    assert 'id="health-alerts"' in html
    assert 'data-testid="health-alerts"' in html
    assert "hidden" in html.split('id="health-alerts"')[1].split(">")[0]


def test_the_page_asks_the_health_endpoint():
    src = JS.read_text(encoding="utf-8")
    assert "/api/connectors/health" in src, "the page never asks for the health"
    assert "renderHealthAlerts" in src, "there is no renderer for the banner"


def test_the_banner_lists_the_connectors_with_an_expired_token():
    src = JS.read_text(encoding="utf-8")
    block = src.split("function renderHealthAlerts")[1].split("\n  }")[0]
    assert "health.alerts" in block, "the banner does not read the alerts"
    assert "$('health-alerts')" in block, "the banner is not the one of the page"
    assert "health_alert_token_expired" in block, "the banner does not say which token"
    assert "hidden = true" in block, "the banner stays there when there is nothing to say"


def test_the_card_of_a_connector_says_how_its_last_sync_ended():
    src = JS.read_text(encoding="utf-8")
    assert "syncHealth" in src, "the page does not keep the last sync of each connector"
    assert "lastSyncText" in src, "there is no line for the last sync"
    status = src.split("function syncStatusWord")[1].split("\n  }")[0]
    assert "sync_status_ok" in status
    assert "sync_status_auth_error" in status
    assert "sync_status_error" in status
    block = src.split("function lastSyncText")[1].split("\n  }")[0]
    assert "last_sync_docs" in block, "the line does not say how many documents came in"
    assert "last_sync_line" in block


def test_the_token_cards_say_the_state_of_their_last_sync():
    src = TOKEN_JS.read_text(encoding="utf-8")
    assert "syncHealth" in src, "the token cards do not read the last sync"
    assert "sync-last-status" in src, "the token card has no line of its own"


def test_the_banner_is_styled():
    css = CSS.read_text(encoding="utf-8")
    assert ".banner.alert" in css, "the banner has no style of its own"
    assert ".alert-title" in css
    assert ".sync-line" in css, "the line of a card is not styled"


# ── the strict policy ───────────────────────────────────────────────────────

def test_the_page_carries_no_inline_code():
    """No inline script block, no inline event handler, in the markup."""
    class _Scan(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.inline_scripts = 0
            self.handlers: list[str] = []

        def handle_starttag(self, tag, attrs):
            a = dict((k.lower(), v or "") for k, v in attrs)
            if tag == "script" and "src" not in a:
                kinds = ("application/json", "application/ld+json", "importmap")
                if a.get("type", "").lower() not in kinds:
                    self.inline_scripts += 1
            for name in a:
                if re.match(r"^on[a-z]+$", name, re.IGNORECASE):
                    self.handlers.append(name)

        def handle_startendtag(self, tag, attrs):
            self.handle_starttag(tag, attrs)

    scan = _Scan()
    scan.feed(HTML.read_text(encoding="utf-8"))
    assert scan.inline_scripts == 0, "the page carries an inline script block"
    assert not scan.handlers, "the page carries inline handlers: " + str(scan.handlers)


def test_the_page_carries_no_inline_style():
    """No inline style either: the policy of the page does not allow one."""
    html = HTML.read_text(encoding="utf-8")
    assert not re.search(r"\sstyle\s*=\s*[\"']", html), "the page carries an inline style"


def test_the_scripts_build_no_inline_handler():
    broken = []
    for script in (JS, TOKEN_JS):
        code = re.sub(r"^[ \t]*//.*$", "", script.read_text(encoding="utf-8"), flags=re.M)
        for match in re.finditer(r"\son([a-z]{3,})\s*=\s*[\"']", code, re.IGNORECASE):
            broken.append(script.name + ": on" + match.group(1) + "=")
        for match in re.finditer(r"setAttribute\(\s*[\"']on[a-z]+[\"']", code, re.IGNORECASE):
            broken.append(script.name + ": " + match.group(0))
    assert not broken, broken


def test_the_policy_of_the_page_is_the_strict_one():
    from ops_dashboard.routes_connectors import PAGE_CSP

    assert "script-src 'self'" in PAGE_CSP
    assert "'unsafe-inline'" not in PAGE_CSP
    assert "'unsafe-eval'" not in PAGE_CSP
    assert "object-src 'none'" in PAGE_CSP
    assert "base-uri 'none'" in PAGE_CSP


# ── the two languages ───────────────────────────────────────────────────────

def _words(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for key, value in data.items():
        if isinstance(value, dict):
            for sub, text in value.items():
                out[key + "." + sub] = text
        else:
            out[key] = value
    return out


def test_the_two_languages_define_the_same_words():
    en = _words(I18N / "connectors.en.json")
    es = _words(I18N / "connectors.es.json")
    assert sorted(set(en) - set(es)) == []
    assert sorted(set(es) - set(en)) == []


def test_the_two_languages_fill_the_same_placeholders():
    en = _words(I18N / "connectors.en.json")
    es = _words(I18N / "connectors.es.json")
    slot = re.compile(r"\{(\w+)\}")
    for key in sorted(set(en) & set(es)):
        assert set(slot.findall(en[key])) == set(slot.findall(es[key])), key


def test_the_words_of_the_health_are_written_in_both_languages():
    en = _words(I18N / "connectors.en.json")
    es = _words(I18N / "connectors.es.json")
    for key in HEALTH_WORDS:
        full = "connectors." + key
        assert full in en, "missing in English: " + key
        assert full in es, "missing in Spanish: " + key
        assert en[full].strip(), "empty in English: " + key
        assert es[full].strip(), "empty in Spanish: " + key


def test_the_page_carries_the_same_words_as_a_fallback():
    """The page keeps a copy of its words for when the dictionary has not
    arrived: the copy has to speak both languages too."""
    src = JS.read_text(encoding="utf-8")
    for key in HEALTH_WORDS:
        assert src.count(key + ":") == 2, key + " is not written in both languages"


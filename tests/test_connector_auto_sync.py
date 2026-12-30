"""The auto-sync of the connectors (task #291).

A connector that is connected and never synced is a connector whose vault
is stale, and nothing says so. So the person chooses a cadence in
``/connectors`` (``off``, ``every_15m``, ``hourly``, ``daily``) and the
tick of the scheduler syncs the connected read-only token connectors when
the cadence says so.

What matters here:

* the schedule survives (one row, one migration, idempotent);
* ``off`` is the default, and nothing syncs while it is off;
* the cadence waits its time, and two ticks never sync twice;
* a connector that fails never stops the others;
* the tick of the scheduler asks for the automatic sync, and a failure of
  it never stops the tick;
* the endpoints answer 200 and 400 in clean JSON -- never a 500;
* the page offers the select, in the two languages, under the strict
  policy of the server (no inline code of any kind).

The provider is faked at the transport level, so nothing leaves the
machine.
"""
from __future__ import annotations

import json
import re
import socket
import threading
import urllib.error
import urllib.request
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import connector_schedule
from ops_dashboard import db as dbmod

pytest.importorskip("cryptography")

from token_fake import FAKE_TOKEN, fake_recorded, make_fake, token_env  # noqa: E402

from ops_dashboard.connectors_token import base  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"
HTML = WEB / "connectors.html"
JS = WEB / "connectors.js"
CSS = WEB / "connectors.css"

# The cadences the page offers, in the order the API answers them.
CADENCES = ["off", "every_15m", "hourly", "daily"]

# The words of the auto-sync, in both languages.
AUTO_SYNC_WORDS = (
    "auto_sync_label",
    "auto_sync_off",
    "auto_sync_every_15m",
    "auto_sync_hourly",
    "auto_sync_daily",
    "auto_sync_saved",
    "auto_sync_failed",
)


# ── the fixtures ────────────────────────────────────────────────────────────

@pytest.fixture
def env(tmp_path, monkeypatch):
    """A fresh database, with the migrations applied."""
    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "auto.db")
    dbmod.init_db()
    yield


@pytest.fixture
def kit(tmp_path):
    """The kit of the token connectors, with a faked provider.

    Two connectors are connected: one works and one fails, so the tests
    can see that a failure never stops the rest.
    """
    rec = fake_recorded()
    with token_env(tmp_path, rec) as e:
        make_fake("keychain", "afailing")
        make_fake("keychain", "bworking")
        base.connect("afailing", token=FAKE_TOKEN)
        base.connect("bworking", token=FAKE_TOKEN)
        try:
            yield e
        finally:
            base.unregister_connector("afailing")
            base.unregister_connector("bworking")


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


def _patch(url: str, body: bytes, content_type: str = "application/json"):
    """(status, body as JSON) of a PATCH."""
    request = urllib.request.Request(url, data=body, method="PATCH",
                                     headers={"Content-Type": content_type})
    try:
        with urllib.request.urlopen(request, timeout=10) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw or "{}")
        except ValueError:
            return e.code, {"raw": raw}


# ── the migration ───────────────────────────────────────────────────────────

def test_the_migration_creates_the_table_of_the_schedule(env):
    """The table is there, with its columns, and its single row."""
    with dbmod.db() as conn:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(connector_auto_sync)")]
        assert cols == ["id", "cadence", "last_auto_sync_at",
                        "last_auto_sync_count", "updated_at"]
        row = conn.execute(
            "SELECT cadence, last_auto_sync_at, last_auto_sync_count "
            "FROM connector_auto_sync WHERE id = 1").fetchone()
        assert row is not None, "the schedule has no row"
        assert row["cadence"] == "off"
        assert row["last_auto_sync_at"] == 0
        assert row["last_auto_sync_count"] == 0


def test_the_migration_is_the_next_one(env):
    """The migration is the last of the series, and it runs once."""
    from ops_dashboard import migrations

    with dbmod.db() as conn:
        assert migrations.current_version(conn) == max(v for v, _d, _f in migrations.MIGRATIONS)
        applied = conn.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE version = 70").fetchone()[0]
        assert applied == 1


def test_the_migration_can_run_twice(env):
    """It is idempotent: a database that runs it again does not change."""
    from ops_dashboard import migrations

    fn = {v: f for v, _d, f in migrations.MIGRATIONS}[70]
    with dbmod.db() as conn:
        fn(conn)
        fn(conn)
        rows = conn.execute("SELECT COUNT(*) FROM connector_auto_sync").fetchone()[0]
        assert rows == 1


# ── the schedule ────────────────────────────────────────────────────────────

def test_a_fresh_installation_syncs_nothing(env):
    """The default is off: nothing syncs by itself until the person says so."""
    config = connector_schedule.get_auto_sync_config()
    assert config["cadence"] == "off"
    assert config["last_auto_sync_at"] == 0
    assert config["last_auto_sync_count"] == 0


@pytest.mark.parametrize("cadence", ["every_15m", "hourly", "daily"])
def test_the_cadence_the_person_chosen_is_kept(env, cadence):
    config = connector_schedule.update_auto_sync_config(cadence)
    assert config["cadence"] == cadence
    assert connector_schedule.get_auto_sync_config()["cadence"] == cadence


def test_a_cadence_nobody_wrote_is_refused(env):
    """A cadence that is not one of the four is refused, and the old one stays."""
    with pytest.raises(connector_schedule.CadenceError):
        connector_schedule.update_auto_sync_config("every_second")
    assert connector_schedule.get_auto_sync_config()["cadence"] == "off"


def test_the_schedule_survives_a_new_connection(env):
    """The schedule is in the database, not in the memory of the process."""
    connector_schedule.update_auto_sync_config("daily")
    config = connector_schedule.get_auto_sync_config()
    assert config["cadence"] == "daily"


# ── when is it due ──────────────────────────────────────────────────────────

def test_a_schedule_that_is_off_is_never_due(env):
    connector_schedule.update_auto_sync_config("off")
    assert connector_schedule.is_auto_sync_due(1000) is False


@pytest.mark.parametrize("cadence,seconds", [("every_15m", 900),
                                            ("hourly", 3600),
                                            ("daily", 86400)])
def test_the_cadence_waits_its_time(env, cadence, seconds):
    """The automatic sync happens when the cadence has waited long enough."""
    connector_schedule.update_auto_sync_config(cadence)
    now = 1_700_000_000
    connector_schedule.run_due_auto_sync(now, sync_fn=lambda _cid: None)
    assert connector_schedule.get_auto_sync_config()["last_auto_sync_at"] == now
    assert connector_schedule.is_auto_sync_due(now + seconds - 1) is False
    assert connector_schedule.is_auto_sync_due(now + seconds) is True


def test_a_schedule_that_never_ran_is_due_at_once(env):
    """The person turned it on: the connectors are fresh right away, not in
    an hour."""
    connector_schedule.update_auto_sync_config("hourly")
    assert connector_schedule.is_auto_sync_due(1_700_000_000) is True


# ── the automatic sync ──────────────────────────────────────────────────────

def test_a_schedule_that_is_off_syncs_nothing(env):
    called: list[str] = []
    out = connector_schedule.run_due_auto_sync(1000, sync_fn=called.append)
    assert out["ran"] is False
    assert out["synced"] == []
    assert called == []


def test_the_connected_connectors_are_synced(kit):
    """Only the connected ones, and only the read-only ones."""
    connector_schedule.update_auto_sync_config("hourly")
    called: list[str] = []
    out = connector_schedule.run_due_auto_sync(1000, sync_fn=called.append)
    assert out["ran"] is True
    assert called == ["afailing", "bworking"]
    assert out["synced"] == ["afailing", "bworking"]
    assert out["failed"] == []


def test_a_connector_that_fails_does_not_stop_the_others(kit):
    """One provider that is down leaves the rest of the work done."""
    connector_schedule.update_auto_sync_config("hourly")

    def sync(connector_id: str) -> None:
        if connector_id == "afailing":
            raise RuntimeError("the provider is down")

    out = connector_schedule.run_due_auto_sync(1000, sync_fn=sync)
    assert out["ran"] is True
    assert out["synced"] == ["bworking"]
    assert out["failed"] == [{"connector": "afailing", "error": "RuntimeError"}]


def test_a_connector_that_may_write_is_not_synced(kit):
    """The automatic sync is a read: a connector with write permission is
    left alone."""
    from ops_dashboard import connector_store as store

    store.upsert_account("bworking", permission="write")
    connector_schedule.update_auto_sync_config("hourly")
    called: list[str] = []
    connector_schedule.run_due_auto_sync(1000, sync_fn=called.append)
    assert called == ["afailing"]


def test_a_connector_that_is_not_connected_is_not_synced(kit):
    from ops_dashboard import connector_store as store

    store.upsert_account("bworking", status="disconnected")
    connector_schedule.update_auto_sync_config("hourly")
    called: list[str] = []
    connector_schedule.run_due_auto_sync(1000, sync_fn=called.append)
    assert called == ["afailing"]


def test_two_ticks_never_sync_twice(kit):
    """The tick of the app and the daemon of launchd can wake at the same
    second: only one of them syncs."""
    connector_schedule.update_auto_sync_config("hourly")
    called: list[str] = []
    first = connector_schedule.run_due_auto_sync(1000, sync_fn=called.append)
    second = connector_schedule.run_due_auto_sync(1000, sync_fn=called.append)
    assert first["ran"] is True
    assert second["ran"] is False
    assert len(called) == 2, "the connectors were synced twice"
    config = connector_schedule.get_auto_sync_config()
    assert config["last_auto_sync_count"] == 1


def test_the_number_of_automatic_syncs_is_counted(kit):
    connector_schedule.update_auto_sync_config("hourly")
    connector_schedule.run_due_auto_sync(1000, sync_fn=lambda _cid: None)
    connector_schedule.run_due_auto_sync(4600, sync_fn=lambda _cid: None)
    config = connector_schedule.get_auto_sync_config()
    assert config["last_auto_sync_count"] == 2
    assert config["last_auto_sync_at"] == 4600


def test_the_automatic_sync_leaves_no_trace_of_a_failure(kit):
    """The failure of a connector is the name of the failure, never its
    text: a provider could echo a secret back."""
    connector_schedule.update_auto_sync_config("hourly")

    def sync(_connector_id: str) -> None:
        raise RuntimeError("the token ghp_abcdefghijklmnopqrstuvwxyz012345 was refused")

    out = connector_schedule.run_due_auto_sync(1000, sync_fn=sync)
    assert "ghp_abcdefghijklmnopqrstuvwxyz012345" not in json.dumps(out)
    assert out["failed"][0]["error"] == "RuntimeError"


# ── the tick of the scheduler ───────────────────────────────────────────────

def _quiet_tick(monkeypatch):
    """The tick of the scheduler, without the chores of the app."""
    from ops_dashboard import scheduler

    monkeypatch.setattr(scheduler, "run_system_jobs", lambda now=None, ticker=None: [])
    monkeypatch.setattr(scheduler, "catch_up_system_jobs", lambda now=None, ticker=None: [])
    return scheduler


def test_the_tick_syncs_the_connectors_when_the_cadence_says_so(kit, monkeypatch):
    scheduler = _quiet_tick(monkeypatch)
    calls: list[int] = []

    def spy(now_ts=None, sync_fn=None):
        calls.append(now_ts)
        return {"ok": True, "ran": True, "synced": ["bworking"], "failed": []}

    monkeypatch.setattr(connector_schedule, "run_due_auto_sync", spy)
    results = scheduler.tick(datetime(2026, 1, 5, 8, 31))
    assert calls, "the tick did not ask for the automatic sync"
    assert any("connector_auto_sync" in r for r in results)


def test_the_tick_syncs_nothing_while_the_schedule_is_off(kit, monkeypatch):
    """The real schedule, off: the tick asks and the answer is nothing."""
    scheduler = _quiet_tick(monkeypatch)
    results = scheduler.tick(datetime(2026, 1, 5, 8, 31))
    assert not [r for r in results if "connector_auto_sync" in r]


def test_a_failure_of_the_auto_sync_does_not_stop_the_tick(kit, monkeypatch):
    """The auto-sync is a chore of the app: a fault in it is a fault of the
    chore, not of the whole tick."""
    scheduler = _quiet_tick(monkeypatch)

    def boom(now_ts=None, sync_fn=None):
        raise RuntimeError("the schedule is broken")

    monkeypatch.setattr(connector_schedule, "run_due_auto_sync", boom)
    results = scheduler.tick(datetime(2026, 1, 5, 8, 31))
    assert isinstance(results, list)


# ── the endpoints ───────────────────────────────────────────────────────────

def test_the_endpoint_answers_the_schedule(server):
    status, data = _get(server + "/api/connectors/schedule")
    assert status == 200
    assert data["ok"] is True
    assert data["cadence"] == "off"
    assert data["cadences"] == CADENCES
    assert data["last_auto_sync_at"] == 0
    assert data["last_auto_sync_count"] == 0


def test_the_cadence_is_saved(server):
    status, data = _patch(server + "/api/connectors/schedule",
                          json.dumps({"cadence": "hourly"}).encode())
    assert status == 200, data
    assert data["ok"] is True
    assert data["cadence"] == "hourly"
    status, data = _get(server + "/api/connectors/schedule")
    assert data["cadence"] == "hourly"


def test_the_schedule_can_be_turned_off_again(server):
    _patch(server + "/api/connectors/schedule", json.dumps({"cadence": "daily"}).encode())
    status, data = _patch(server + "/api/connectors/schedule",
                          json.dumps({"cadence": "off"}).encode())
    assert status == 200
    assert data["cadence"] == "off"


@pytest.mark.parametrize("body,code", [
    (b"{not json at all", "bad_json"),
    (b"", "missing_cadence"),
    (b"{}", "missing_cadence"),
    (b'{"cadence": "every_second"}', "bad_cadence"),
    (b'{"cadence": ""}', "missing_cadence"),
    (b'{"cadence": 5}', "bad_cadence"),
    (b'{"cadence": null}', "missing_cadence"),
    (b'{"cadence": ["hourly"]}', "bad_cadence"),
    (b'{"cadence": "hourly", "extra": 1}', "unknown_field"),
    (b'{"cadence": "hourly", "cadences": []}', "unknown_field"),
])
def test_a_body_that_makes_no_sense_is_a_clean_400(server, body, code):
    """The caller wrote it wrong: the server says so in a clean answer.
    Never a 500."""
    status, data = _patch(server + "/api/connectors/schedule", body)
    assert status == 400, (body, status, data)
    assert data["ok"] is False
    assert data["error"] == code


def test_a_body_that_is_not_an_object_is_a_clean_400(server):
    """A list, a string, a number: the server refuses it before the route."""
    for body in (b"[1,2]", b'"hourly"', b"12", b"null"):
        status, data = _patch(server + "/api/connectors/schedule", body)
        assert status == 400, (body, status, data)
        assert data["ok"] is False


def test_the_endpoint_never_answers_a_500(server):
    """The sweep of the ways a caller can write the body."""
    bodies = [
        b"", b"{}", b"[]", b"null", b"12", b'"hourly"', b"{not json",
        b'{"cadence": "hourly"}', b'{"cadence": "every_15m"}',
        b'{"cadence": "daily"}', b'{"cadence": "off"}',
        b'{"cadence": "hourly", "x": 1}', b'{"cadence": {"a": 1}}',
        b'{"cadence": true}', b'{"cadence": 0}',
    ]
    for body in bodies:
        status, data = _patch(server + "/api/connectors/schedule", body)
        assert status in (200, 400), (body, status, data)
        assert data.get("ok") is not None or "error" in data


def test_the_schedule_is_read_again_after_a_change(server):
    """What the person chose is what the page reads back."""
    for cadence in CADENCES:
        status, data = _patch(server + "/api/connectors/schedule",
                              json.dumps({"cadence": cadence}).encode())
        assert status == 200
        status, data = _get(server + "/api/connectors/schedule")
        assert data["cadence"] == cadence


# ── the page ────────────────────────────────────────────────────────────────

def test_the_page_has_the_select_of_the_auto_sync():
    """The select is in the strip of the health, next to the button."""
    html = HTML.read_text(encoding="utf-8")
    assert 'id="auto-sync-cadence"' in html
    assert 'data-testid="auto-sync-cadence"' in html
    for cadence in CADENCES:
        assert 'value="' + cadence + '"' in html, cadence
    strip = html.split('<section class="health-strip"')[1].split("</section>")[0]
    assert "auto-sync-cadence" in strip, "the select is not in the strip of the health"


def test_the_page_asks_the_schedule_endpoint():
    """The page reads the schedule and writes it."""
    src = JS.read_text(encoding="utf-8")
    assert "/api/connectors/schedule" in src
    assert "saveAutoSync" in src
    assert "renderAutoSync" in src
    assert "PATCH" in src, "the schedule is never written"
    assert "auto_sync_saved" in src, "there is no confirmation of the change"
    assert "auto_sync_failed" in src, "a failure is never said out loud"


def test_the_page_carries_no_inline_code():
    """The strict policy of the server allows no inline anything."""
    html = HTML.read_text(encoding="utf-8")
    assert "<script>" not in html, "an inline script"
    assert not re.search(r"<script\b[^>]*>[^<]", html), "an inline script"
    assert not re.search(r"\sstyle\s*=", html), "an inline style"
    assert not re.search(r"\son[a-z]+\s*=", html), "an inline handler"
    src = JS.read_text(encoding="utf-8")
    assert not re.search(r"""\.style\s*=""", src), "the script writes a style"
    assert not re.search(r"""setAttribute\(\s*["'](?:style|on)""", src, re.I)


def test_the_stylesheet_of_the_auto_sync_uses_the_tokens_of_the_design_system():
    """The colours come from the design system: no palette of its own."""
    css = CSS.read_text(encoding="utf-8")
    assert "#auto-sync-cadence" in css
    rules = re.findall(r"([^{}]*#auto-sync-cadence[^{}]*)\{([^{}]*)\}", css)
    assert rules, "the select has no rule of its own"
    for _selector, body in rules:
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b", body), body
        assert not re.search(r"\b(?:rgba?|hsla?)\s*\(", body, re.I), body
        for token in re.findall(r"var\(\s*(--[a-z0-9-]+)", body):
            assert token.startswith("--cl-"), token


def test_the_narrow_rules_of_the_auto_sync_are_in_the_narrow_block():
    """The narrow rules live in the stylesheet, in the (max-width: 768px)
    block of the page."""
    css = CSS.read_text(encoding="utf-8")
    blocks = re.findall(r"@media([^{]*)\{", css)
    narrow = [b for b in blocks if "max-width" in b and "768px" in b]
    assert narrow, "the stylesheet has no narrow block"
    start = css.index("@media")
    body = css[css.index("{", start) + 1:]
    assert "#auto-sync-cadence" in body, "the narrow rules are not in the narrow block"


def test_the_words_of_the_auto_sync_are_in_both_languages():
    """Every word of the feature is written in the two languages."""
    en = json.loads((I18N / "connectors.en.json").read_text(encoding="utf-8"))["connectors"]
    es = json.loads((I18N / "connectors.es.json").read_text(encoding="utf-8"))["connectors"]
    for key in AUTO_SYNC_WORDS:
        assert key in en, "the English dictionary has no " + key
        assert key in es, "the Spanish dictionary has no " + key
        assert en[key].strip(), key
        assert es[key].strip(), key
        assert set(re.findall(r"\{(\w+)\}", en[key])) == set(re.findall(r"\{(\w+)\}", es[key])), key


def test_the_page_asks_for_words_that_exist():
    """The select asks the translator for words that are written."""
    html = HTML.read_text(encoding="utf-8")
    en = json.loads((I18N / "connectors.en.json").read_text(encoding="utf-8"))["connectors"]
    es = json.loads((I18N / "connectors.es.json").read_text(encoding="utf-8"))["connectors"]
    for key in re.findall(r"""data-i18n="(connectors\.auto_sync[^"]*)""", html):
        name = key.split(".", 1)[1]
        assert name in en, key
        assert name in es, key

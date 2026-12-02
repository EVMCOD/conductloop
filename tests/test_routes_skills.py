"""The skills group, out of the monolith (task #40).

Two groups of paths live in ``ops_dashboard/routes_skills.py``, on the shared
route registry:

* ``/api/skills*`` — the index API the dashboard drives: the list of the
  indexed skills and the lookup by key. It answered from server.py's if/elif
  chain until task #40;
* ``/api/learning/skills*`` — the skills of the "Aprendizaje" page (local-only,
  like the rest of /api/learning).

This file pins what the extraction must not change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies (the rows of the
  index, the summary of the index, the filters of the query string, the key of
  the lookup, and the indented JSON of the old chain);
* the same security: the index API keeps the gate of the server (it is NOT
  local-only), and the Aprendizaje page keeps its local-only guard.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

# The routes of the module, as they are registered on the shared registry.
SKILL_ROUTES = (
    # the index API, out of server.py's if/elif chain
    ("GET", "/api/skills"),
    ("GET", "/api/skills/by/<rest...>"),
    # the skills of the "Aprendizaje" page
    ("GET", "/api/learning/skills"),
    ("POST", "/api/learning/skills/reindex"),
    ("POST", "/api/learning/skills/settings"),
    ("POST", "/api/learning/skills/enable"),
    ("POST", "/api/learning/skills/export"),
    ("POST", "/api/learning/skills/trust"),
    ("GET", "/api/learning/skills/project"),
    ("POST", "/api/learning/skills/import"),
)


class FakeHandler:
    """The part of ``DashboardHandler`` that the skills routes use.

    The routes are called through the shared registry, so the paths and their
    patterns are tested too; this object only stands in for the request.
    """

    def __init__(self, method: str = "GET", path: str = "/api/skills", *,
                 body: bytes = b"", headers: dict | None = None, local: bool = True):
        self.command = method
        self.path = path
        self.headers = {"Host": "127.0.0.1:7777", "Content-Type": "application/json"}
        self.headers.update(headers or {})
        if body:
            self.headers["Content-Length"] = str(len(body))
        self.rfile = io.BytesIO(body)
        self._local = local
        self.sent: tuple | None = None

    def _is_local(self) -> bool:
        return self._local

    def _send(self, status: int, body: bytes, content_type: str = "text/html",
              headers: dict | None = None) -> None:
        self.sent = (status, body, content_type, headers)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw or b"{}")
        except Exception:
            return {}


def _call(method: str, path: str, *, body: bytes = b"", headers: dict | None = None,
          local: bool = True) -> tuple:
    """Send a request to the registry and return what was answered."""
    from ops_dashboard.routing import router

    handler = FakeHandler(method, path, body=body, headers=headers, local=local)
    # The server dispatches on the path without the query; the route reads the
    # query out of ``handler.path``.
    assert router.dispatch(handler, method, path.split("?", 1)[0]), (method, path)
    assert handler.sent is not None, (method, path)
    return handler.sent


def _get(path: str, **kw) -> tuple:
    return _call("GET", path, **kw)


def _json(sent: tuple) -> dict:
    return json.loads(sent[1] or b"{}")


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from ops_dashboard import db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "skills.db")
    _db.init_db()
    return _db


def _seed(db, rows) -> None:
    """Put rows in the ``skills`` table, the way the indexer does."""
    with db.db() as conn:
        for key, name, description, category, subcategory in rows:
            conn.execute(
                "INSERT OR REPLACE INTO skills (key, name, description, category, subcategory,"
                " origin, path, mtime, content_len, indexed_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (key, name, description, category, subcategory, "vault",
                 "/vault/skills/" + key + "/SKILL.md", 0, 0, 0),
            )


ALEX = ("alex-notes", "Alex Notes", "Write and organise the notes of alex", "backend", "Python")
NORTHWIND = ("northwind-report", "Northwind Report", "The weekly report of northwind", "ai", "AI / LLM")


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_skill_routes_are_registered():
    """The group left the if/elif chain: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in SKILL_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_skills_group_back():
    """The point of the move: server.py does not answer the skills group any more."""
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    for gone in ('path == "/api/skills"', 'path.startswith("/api/skills/by/")'):
        assert gone not in src, gone


# ── the index API (/api/skills) ───────────────────────────────────────────

def test_the_indexed_skills_are_listed(db):
    _seed(db, [ALEX, NORTHWIND])
    sent = _get("/api/skills")
    assert sent[0] == 200
    body = _json(sent)
    assert [r["key"] for r in body["rows"]] == ["northwind-report", "alex-notes"]
    assert body["summary"]["total"] == 2


def test_the_summary_counts_the_categories(db):
    _seed(db, [ALEX, NORTHWIND])
    summary = _json(_get("/api/skills"))["summary"]
    assert summary["total"] == 2
    assert {c["category"]: c["c"] for c in summary["by_category"]} == {"ai": 1, "backend": 1}
    assert {c["subcategory"]: c["c"] for c in summary["by_subcategory"]} == {"AI / LLM": 1, "Python": 1}


def test_the_list_is_filtered_by_category(db):
    _seed(db, [ALEX, NORTHWIND])
    body = _json(_get("/api/skills?category=backend"))
    assert [r["key"] for r in body["rows"]] == ["alex-notes"]
    # The summary is the summary of the whole index, not of the filter.
    assert body["summary"]["total"] == 2


def test_the_list_is_filtered_by_subcategory(db):
    _seed(db, [ALEX, NORTHWIND])
    body = _json(_get("/api/skills?subcategory=Python"))
    assert [r["key"] for r in body["rows"]] == ["alex-notes"]


def test_the_list_is_filtered_by_the_query(db):
    """``q`` searches the name, the description and the key."""
    _seed(db, [ALEX, NORTHWIND])
    body = _json(_get("/api/skills?q=northwind"))
    assert [r["key"] for r in body["rows"]] == ["northwind-report"]
    body = _json(_get("/api/skills?q=notes"))
    assert [r["key"] for r in body["rows"]] == ["alex-notes"]


def test_a_filter_that_matches_nothing_gives_an_empty_list(db):
    _seed(db, [ALEX, NORTHWIND])
    body = _json(_get("/api/skills?category=mobile"))
    assert body["rows"] == []
    assert body["summary"]["total"] == 2


def test_an_empty_filter_is_no_filter(db):
    """``?category=`` is no filter at all: the old chain ignored the empty value."""
    _seed(db, [ALEX, NORTHWIND])
    body = _json(_get("/api/skills?category="))
    assert len(body["rows"]) == 2


def test_a_query_cannot_break_the_sql(db):
    """The values of the query go to the SQL as parameters, not as SQL."""
    _seed(db, [ALEX, NORTHWIND])
    sent = _get("/api/skills?q=alex%27%20OR%201%3D1--")
    assert sent[0] == 200
    assert _json(sent)["rows"] == []


# ── the lookup by key (/api/skills/by/<key>) ──────────────────────────────

def test_the_skills_of_a_key_are_listed(db):
    _seed(db, [ALEX, NORTHWIND])
    sent = _get("/api/skills/by/alex")
    assert sent[0] == 200
    body = _json(sent)
    assert body["key"] == "alex"
    assert [r["key"] for r in body["rows"]] == ["alex-notes"]


def test_the_key_of_the_lookup_is_the_tail_of_the_path(db):
    """The old chain took everything after "/api/skills/by/", slashes included."""
    _seed(db, [ALEX, NORTHWIND])
    body = _json(_get("/api/skills/by/alex/notes"))
    assert body["key"] == "alex/notes"
    assert body["rows"] == []


def test_a_key_that_matches_nothing_gives_an_empty_list(db):
    _seed(db, [ALEX, NORTHWIND])
    body = _json(_get("/api/skills/by/zzz"))
    assert body == {"rows": [], "key": "zzz"}


# ── the answers of the old chain ──────────────────────────────────────────

def test_the_answer_is_the_indented_json_of_the_old_chain(db):
    """The old chain answered with the indented JSON and the plain type."""
    _seed(db, [ALEX])
    sent = _get("/api/skills")
    assert sent[2] == "application/json"
    body = sent[1].decode("utf-8")
    assert body.startswith("{\n  ") and "\n  " in body


# ── the security of the two groups ─────────────────────────────────────────

def test_the_index_api_keeps_the_gate_of_the_server(db):
    """Unlike the Aprendizaje page, the index API is not local-only: it keeps
    the gate of the server (a session, the CSRF, the origin guard)."""
    _seed(db, [ALEX])
    sent = _get("/api/skills", local=False)
    assert sent[0] == 200
    assert [r["key"] for r in _json(sent)["rows"]] == ["alex-notes"]


def test_the_learning_group_is_still_local_only(db):
    """The other group of the module keeps its own guard."""
    sent = _get("/api/learning/skills", local=False)
    assert sent[0] == 403
    assert _json(sent)["error"] == "local_only"

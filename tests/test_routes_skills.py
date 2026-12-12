"""The skills routes over the wire (task #129).

Two groups of paths live in ``ops_dashboard/routes_skills.py``: ``/api/skills*``
(the index API the dashboard drives — not local-only, it keeps the gate of the
server) and ``/api/learning/skills*`` (the skills of the "Aprendizaje" page —
local only, like the rest of ``/api/learning``).

Every route of the group is asked here over HTTP — the real handler on an
ephemeral port — with the bodies a request can carry: the good ones, the empty
ones, the broken ones and the unknown keys. Every answer must be a status of
its own (200, 400, 404), never a 500 with the traceback of the server.
The people in the fixtures are fictional on purpose (``alex``, ``northwind``).
"""

from __future__ import annotations

import json
import socket
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from fake_home import fake_home

# The routes of the module, as they are registered on the shared registry.
SKILL_ROUTES = (
    ("GET", "/api/skills"), ("GET", "/api/skills/by/<rest...>"),
    ("GET", "/api/learning/skills"), ("POST", "/api/learning/skills/reindex"),
    ("POST", "/api/learning/skills/settings"), ("POST", "/api/learning/skills/enable"),
    ("POST", "/api/learning/skills/export"), ("POST", "/api/learning/skills/trust"),
    ("GET", "/api/learning/skills/project"), ("POST", "/api/learning/skills/import"),
)

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error", "jinja2.exceptions")

# The skills of the fixtures: fictional people, one skill each.
ALEX = "alex-api-client"
NORTHWIND = "northwind-docker-deploy"


def _req(base: str, path: str, method: str = "GET", *, raw: bytes | None = None):
    """(status, the body, the content type) of a request.

    A 400, a 404 or a 500 is a status and not an exception: the tests are
    about them. ``raw`` is the body of the request as it goes on the wire.
    """
    req = urllib.request.Request(f"{base}{path}", data=raw, method=method)
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _body(payload: dict) -> bytes:
    """The body of a request, as it goes on the wire."""
    return json.dumps(payload).encode()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """A throwaway machine: its own database, vault, skills and home folder."""
    from ops_dashboard import db as _db

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "skills.db")
    _db.init_db()
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPS_SKILLS_DIR", str(tmp_path / "vault" / "skills"))
    fake_home(monkeypatch, tmp_path / "home")
    (tmp_path / "home").mkdir()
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
    threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02), daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    httpd.shutdown()


def _skill(folder: Path, name: str, description: str = "The notes of alex") -> Path:
    """Write a skill folder (a SKILL.md and nothing else) and return it."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\nThe body of {name}.\n", encoding="utf-8")
    return folder


def _indexed(server: str, env: Path, *names: str) -> None:
    """Put skills in the vault of the machine and index them."""
    for name in names:
        _skill(env / "vault" / "skills" / name, name, f"The skill of {name}")
    st, body, _ = _req(server, "/api/learning/skills/reindex", method="POST", raw=b"{}")
    assert st == 200, body[:200]


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_skill_routes_are_registered():
    """The group left the if/elif chain: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in SKILL_ROUTES:
        assert (method, path) in registered, (method, path)
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(encoding="utf-8")
    for gone in ('path == "/api/skills"', 'path.startswith("/api/skills/by/")'):
        assert gone not in src, gone


# ── the index API (/api/skills) ───────────────────────────────────────────

def test_the_index_api_lists_and_finds_the_skills(server, env):
    """GET /api/skills — the rows of the index, the filters and the lookup."""
    _indexed(server, env, ALEX, NORTHWIND)
    st, body, ctype = _req(server, "/api/skills")
    assert st == 200 and ctype == "application/json"
    data = json.loads(body)
    assert {r["key"] for r in data["rows"]} == {ALEX, NORTHWIND}
    assert data["summary"]["total"] == 2
    # The answer is the indented JSON of the old chain.
    assert body.decode("utf-8").startswith("{\n  ")
    # ``category`` and ``q`` filter the rows; a filter that matches nothing is
    # an empty list, not an error.
    st, body, _ = _req(server, "/api/skills?category=backend")
    assert st == 200 and [r["key"] for r in json.loads(body)["rows"]] == [ALEX]
    st, body, _ = _req(server, "/api/skills?q=northwind")
    assert st == 200 and [r["key"] for r in json.loads(body)["rows"]] == [NORTHWIND]
    st, body, _ = _req(server, "/api/skills?category=mobile")
    assert st == 200 and json.loads(body)["rows"] == []
    # A query is a parameter of the SQL, never SQL.
    st, body, _ = _req(server, "/api/skills?q=alex%27%20OR%201%3D1--")
    assert st == 200 and json.loads(body)["rows"] == []
    # The lookup by key: the tail of the path is the key, and a key that is
    # not a skill is an empty list, not an error.
    st, body, _ = _req(server, "/api/skills/by/alex")
    assert st == 200
    data = json.loads(body)
    assert data["key"] == "alex" and [r["key"] for r in data["rows"]] == [ALEX]
    st, body, _ = _req(server, "/api/skills/by/zzz")
    assert st == 200 and json.loads(body) == {"rows": [], "key": "zzz"}


# ── the skills of the "Aprendizaje" page (local only) ─────────────────────

def test_the_learning_group_is_local_only():
    """The guard of the group: from another machine it is a 403 ``local_only``."""
    from ops_dashboard import routes_skills

    class _Fake:
        def _is_local(self) -> bool:
            return False

        def _send(self, status, body, content_type="text/html", headers=None):
            self.sent = (status, body, content_type)

    handler = _Fake()
    routes_skills.skills_list(handler)
    status, body, _ = handler.sent
    assert status == 403 and json.loads(body)["error"] == "local_only"


def test_the_state_of_the_skills_and_the_reindex(server, env):
    """GET /api/learning/skills and POST .../reindex — the state of the group."""
    st, body, ctype = _req(server, "/api/learning/skills")
    assert st == 200 and ctype == "application/json; charset=utf-8"
    data = json.loads(body)
    assert data["ok"] is True and data["skills"] == [] and data["trusted_repos"] == []
    assert set(data["dirs"]) == {"vault", "agents_dir", "claude_dir"}
    # The external dirs are an opt-in: the setting is a boolean or nothing.
    st, body, _ = _req(server, "/api/learning/skills/settings", method="POST",
                       raw=_body({"external_dirs": True}))
    assert st == 200, body[:200]
    assert json.loads(body)["external_dirs_enabled"] is True

    _skill(env / "vault" / "skills" / ALEX, ALEX)
    st, body, _ = _req(server, "/api/learning/skills/reindex", method="POST", raw=b"{}")
    assert st == 200, body[:200]
    data = json.loads(body)
    assert data["counters"]["indexed"] == 1
    assert [s["key"] for s in data["skills"]] == [ALEX]


def test_a_skill_is_enabled_and_exported(server, env):
    """POST .../enable and POST .../export — a skill of the index, on and out."""
    _indexed(server, env, ALEX)
    st, body, _ = _req(server, "/api/learning/skills/enable", method="POST",
                       raw=_body({"key": ALEX, "enabled": False}))
    assert st == 200, body[:200]
    assert json.loads(body) == {"ok": True, "key": ALEX, "enabled": False}
    st, body, _ = _req(server, "/api/learning/skills/export", method="POST", raw=_body({"key": ALEX}))
    assert st == 200, body[:200]
    path = json.loads(body)["path"]
    assert path.endswith(ALEX) and (Path(path) / "SKILL.md").is_file()


def test_a_repo_is_trusted_and_its_skills_are_listed(server, env):
    """POST .../trust and GET .../project — a repo and the skills of it."""
    repo = env / "repo"
    (repo / ".git").mkdir(parents=True)
    _skill(repo / ".agents" / "skills" / ALEX, ALEX)
    st, body, _ = _req(server, "/api/learning/skills/trust", method="POST",
                       raw=_body({"repo_path": str(repo), "trusted": True}))
    assert st == 200, body[:200]
    data = json.loads(body)
    assert data["trusted"] is True
    assert data["trusted_repos"][0]["repo_path"] == str(repo.resolve())
    # The skills of the repo are the ones of its own folder, now that it is
    # trusted.
    st, body, _ = _req(server, "/api/learning/skills/project?repo=" + str(repo))
    assert st == 200, body[:200]
    data = json.loads(body)
    assert data["trusted"] is True
    assert [s["key"] for s in data["skills"]] == [ALEX]


def test_a_skill_folder_is_imported(server, env):
    """POST /api/learning/skills/import — a folder of the machine is copied in."""
    incoming = _skill(env / "incoming" / ALEX, ALEX)
    st, body, _ = _req(server, "/api/learning/skills/import", method="POST",
                       raw=_body({"path": str(incoming)}))
    assert st == 200, body[:200]
    data = json.loads(body)
    assert data["key"] == ALEX and data["ok"] is True
    assert [s["key"] for s in data["skills"]] == [ALEX]


# ── the sweep: every route of the group, with every method ────────────────

# Every route of the group, with every method and with the bodies a request
# can carry: the good ones, the empty ones, the broken ones and the unknown
# keys. The answer of each of them is a status and never a traceback.
SWEEP = (
    ("skills", "GET", "/api/skills", None, 200, None),
    ("skills by key", "GET", "/api/skills/by/alex", None, 200, None),
    ("the state of the skills", "GET", "/api/learning/skills", None, 200, None),
    ("the project of a repo", "GET", "/api/learning/skills/project?repo=/nonexistent-folder-xyz",
     None, 200, None),
    ("the project without a repo", "GET", "/api/learning/skills/project", None, 400, "bad_repo"),
    ("the project of a path that cannot be expanded", "GET",
     "/api/learning/skills/project?repo=~nosuchuser", None, 400, "bad_repo"),
    ("the reindex", "POST", "/api/learning/skills/reindex", b"{}", 200, None),
    ("the reindex empty", "POST", "/api/learning/skills/reindex", b"", 200, None),
    ("the reindex broken", "POST", "/api/learning/skills/reindex", b"{not json", 400, "bad_json"),
    ("the settings", "POST", "/api/learning/skills/settings", _body({"external_dirs": False}), 200, None),
    ("the settings without a flag", "POST", "/api/learning/skills/settings", b"{}", 400, "bad_setting"),
    ("the enable", "POST", "/api/learning/skills/enable", b"{}", 400, "bad_request"),
    ("the enable broken", "POST", "/api/learning/skills/enable", b"{not json", 400, "bad_json"),
    ("the enable of an unknown skill", "POST", "/api/learning/skills/enable",
     _body({"key": "northwind", "enabled": True}), 404, "not_found"),
    ("the export", "POST", "/api/learning/skills/export", b"{}", 400, "bad_request"),
    ("the export of an unknown skill", "POST", "/api/learning/skills/export",
     _body({"key": "northwind"}), 404, "not_found"),
    ("the trust", "POST", "/api/learning/skills/trust", b"{}", 400, "bad_request"),
    ("the trust of a folder that is not a repo", "POST", "/api/learning/skills/trust",
     _body({"repo_path": "/nonexistent-folder-xyz", "trusted": True}), 400, "bad_repo"),
    ("the trust of a path that cannot be expanded", "POST", "/api/learning/skills/trust",
     _body({"repo_path": "~nosuchuser", "trusted": True}), 400, "bad_repo"),
    ("the import", "POST", "/api/learning/skills/import", b"{}", 400, "bad_path"),
    # The folder has to be an absolute path of THIS platform: "/nonexistent"
    # is not an absolute path on Windows, and the route answers 400 (the path
    # is not one it can read) instead of 404 (there is no folder there).
    ("the import of a folder that is not there", "POST", "/api/learning/skills/import",
     _body({"path": str(Path(tempfile.gettempdir()) / "nonexistent-folder-xyz")}), 404, "not_found"),
    ("the import of a path that cannot be expanded", "POST", "/api/learning/skills/import",
     _body({"path": "~nosuchuser"}), 400, "bad_path"),
    ("the skills put", "PUT", "/api/skills", b"{}", 404, None),
    ("the skills delete", "DELETE", "/api/skills", None, 404, None),
    ("the enable delete", "DELETE", "/api/learning/skills/enable", None, 404, None),
    ("the enable read", "GET", "/api/learning/skills/enable", None, 404, None),
    ("a path under the group", "GET", "/api/learning/skills/extra", None, 404, None),
)


@pytest.mark.parametrize("label,method,path,raw,status,error", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_route_of_the_group_answers_with_a_server_error(server, env, label, method, path, raw,
                                                            status, error):
    """Every route of the group answers with a status and never with the
    traceback of the server: a 500 in the group is a broken page of the
    skills, and the panel asks for these answers on every visit."""
    st, body, ctype = _req(server, path, method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st == status, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert st < 500
    assert not any(m in text for m in _ERROR_MARKERS), f"{method} {path} ({label}) leaked a traceback"
    assert ctype is not None, f"{method} {path} ({label}) answered without a content type"
    if "json" in ctype:
        data = json.loads(text)
        assert data is not None, f"{method} {path} ({label}) answered {text[:300]}"
        if error is not None:
            assert data["error"] == error, f"{method} {path} ({label}) answered {text[:300]}"

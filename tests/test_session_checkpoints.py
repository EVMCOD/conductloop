"""The .patch export and the checkpoints of a session (task #298)."""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import threading
import urllib.error
import urllib.request
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import routes_sessions
from ops_dashboard.sessions import checkpoints, worktrees

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
JS = (WEB / "sessions.js").read_text(encoding="utf-8")
HTML = (WEB / "sessions.html").read_text(encoding="utf-8")

GIT_ENV = dict([("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t@t"),
                ("GIT_COMMITTER_NAME", "t"), ("GIT_COMMITTER_EMAIL", "t@t"),
                ("GIT_CONFIG_NOSYSTEM", "1")])

CHECKPOINT_WORDS = ("patch_download", "checkpoints", "checkpoint_save",
                    "checkpoint_saved", "checkpoint_label", "checkpoint_name",
                    "checkpoint_default", "checkpoint_files", "checkpoint_rewind",
                    "checkpoint_restored", "no_checkpoints", "confirm_rewind",
                    "err_session_running", "err_head_changed", "err_no_worktree",
                    "err_not_a_worktree", "err_session_closed", "err_restore_failed",
                    "err_not_saved", "err_local_only")


def git(cwd, *args, stdin: str | None = None) -> str:
    """A git of the tests: no hooks, no global configuration, no network."""
    env = dict(os.environ)
    env.update(GIT_ENV)
    env["HOME"] = str(cwd)
    return subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True,
                          text=True, env=env, input=stdin).stdout


# ── the fixtures: a real repository, a real worktree, the real server ──────

@pytest.fixture()
def repo(tmp_path):
    """A real git repository with one file committed on ``main``."""
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    (path / "app.py").write_text("VALUE = 1\n")
    git(path, "add", ".")
    git(path, "commit", "-q", "-m", "init")
    return path


@pytest.fixture()
def world(tmp_path, repo, monkeypatch):
    """A machine of the tests: its own database and its own worktrees."""
    dbp = tmp_path / "checkpoints.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    monkeypatch.setenv(worktrees.WORKTREES_ENV, str(tmp_path / "wt"))
    from ops_dashboard import db
    monkeypatch.setattr(db, "DB_PATH", dbp)
    db.init_db()
    return dict(repo=repo, tmp=tmp_path, store=routes_sessions.supervisor().store)


@pytest.fixture()
def api(world):
    """The REAL local server, on the machine of the ``world`` fixture."""
    from ops_dashboard.server import DashboardHandler

    class Quiet(DashboardHandler):
        def log_message(self, *a):
            pass

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = ThreadingHTTPServer(("127.0.0.1", port), Quiet)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    def call(method, path, body=None, headers=None, raw_body=None):
        if raw_body is not None:
            data = raw_body if isinstance(raw_body, bytes) else raw_body.encode()
        else:
            data = json.dumps(body).encode() if body is not None else None
        request_headers = dict([("Content-Type", "application/json")])
        request_headers.update(headers or {})
        req = urllib.request.Request(base + path, data=data, method=method,
                                     headers=request_headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                raw, status, head = r.read(), r.status, r.headers
        except urllib.error.HTTPError as e:
            raw, status, head = e.read(), e.code, e.headers
        try:
            return status, json.loads(raw), head
        except ValueError:
            return status, dict(raw=raw.decode("utf-8", "replace")), head

    yield dict(call=call, **world)
    routes_sessions.configure()
    server.shutdown()


def _session(world, *, name="s", repo=None):
    """A session of the store, with its own worktree on its own branch."""
    repo = repo or world["repo"]
    store = world["store"]
    store.mark_repo(str(repo))
    sid = store.create_session(name=name, role="backend", provider="mock", model="m",
                                repo_path=str(repo), base_ref="main", budget_cost_cents=100)
    info = worktrees.create(str(repo), "main", session_id=sid, role="backend",
                             root=world["tmp"] / "wt")
    store.set_session_worktree(sid, info.path, info.branch)
    return sid, info


def _session_dict(world, sid) -> dict:
    """The session as the routes see it."""
    return world["store"].get_session(sid)


class _Handler:
    """The little a route needs: the headers and the answer.

    It is what the offline evals use too: a route called in this very
    process, on this very machine.
    """

    def __init__(self, local: bool = True) -> None:
        self.headers = {}
        self.path = ""
        self.status = 0
        self.body = b""
        self._local = local

    def _send(self, status: int, body: bytes, content_type: str = "application/json") -> None:
        self.status, self.body = status, body

    def _is_local(self) -> bool:
        return self._local


# ── the unit: the .patch of a session ──────────────────────────────────────

def test_the_patch_of_a_session_is_a_unified_diff(world):
    """The patch of the work of a session is the diff everybody knows."""
    sid, info = _session(world)
    (Path(info.path) / "app.py").write_text("VALUE = 2\n")
    out = checkpoints.build_session_patch(_session_dict(world, sid))
    assert out["filename"] == f"cl-session-{sid}.patch"
    assert out["truncated"] is False
    assert out["base_ref"] == "main"
    assert out["branch"] == info.branch
    assert "diff --git a/app.py b/app.py" in out["patch"]
    assert "-VALUE = 1" in out["patch"]
    assert "+VALUE = 2" in out["patch"]


def test_a_session_without_a_worktree_has_an_empty_patch(world):
    """No worktree, no patch — and no exception either."""
    out = checkpoints.build_session_patch(
        dict(id=42, branch="cl/backend/42", base_ref="main", worktree_path="",
             repo_path=str(world["repo"]), status="created"))
    assert out["patch"] == ""
    assert out["truncated"] is False
    assert out["filename"] == "cl-session-42.patch"


def test_a_worktree_that_is_gone_has_an_empty_patch(world):
    out = checkpoints.build_session_patch(
        dict(id=43, branch="cl/backend/43", base_ref="main",
             worktree_path=str(world["tmp"] / "gone"),
             repo_path=str(world["repo"]), status="closed"))
    assert out["patch"] == ""
    assert out["truncated"] is False


def test_a_patch_that_does_not_fit_is_cut_and_says_so(world):
    sid, info = _session(world)
    (Path(info.path) / "big.py").write_text("".join(f"line {i}\n" for i in range(4000)))
    out = checkpoints.build_session_patch(_session_dict(world, sid), max_bytes=2048)
    assert out["truncated"] is True
    assert len(out["patch"].encode("utf-8")) <= 2048


def test_the_secrets_of_the_patch_are_redacted(world):
    """A key that is in the work of the session does not leave the app."""
    sid, info = _session(world)
    (Path(info.path) / "app.py").write_text("KEY = 'sk-ant-abcdefghijklmnopqrstuvwxyz012345'\n")
    out = checkpoints.build_session_patch(_session_dict(world, sid))
    assert "sk-ant-abcdefghijklmnopqrstuvwxyz012345" not in out["patch"]
    assert "[redacted-secret]" in out["patch"]


def test_the_untracked_files_are_in_the_patch(world):
    """A file the session wrote and did not commit yet is part of its work."""
    sid, info = _session(world)
    (Path(info.path) / "notes.md").write_text("hello\n")
    out = checkpoints.build_session_patch(_session_dict(world, sid))
    assert "new file mode" in out["patch"]
    assert "b/notes.md" in out["patch"]
    assert "+hello" in out["patch"]


def test_the_patch_is_read_by_git(world, tmp_path):
    """The patch is a standard one: ``git apply`` reads it."""
    sid, info = _session(world)
    (Path(info.path) / "app.py").write_text("VALUE = 2\n")
    (Path(info.path) / "notes.md").write_text("hello\n")
    out = checkpoints.build_session_patch(_session_dict(world, sid))
    target = tmp_path / "clean"
    git(world["repo"], "worktree", "add", "--detach", "-q", str(target), "main")
    git(target, "apply", "--check", "-", stdin=out["patch"])
    git(target, "apply", "-", stdin=out["patch"])
    assert (target / "app.py").read_text() == "VALUE = 2\n"
    assert (target / "notes.md").read_text() == "hello\n"


def test_the_base_of_the_session_that_is_gone_is_read_against_head(world):
    sid, info = _session(world)
    (Path(info.path) / "app.py").write_text("VALUE = 3\n")
    session = _session_dict(world, sid)
    session["base_ref"] = "a-branch-that-is-gone"
    out = checkpoints.build_session_patch(session)
    assert out["base_ref"] == "HEAD"
    assert "+VALUE = 3" in out["patch"]


# ── the unit: the checkpoints of a session ─────────────────────────────────

def test_a_checkpoint_is_saved_and_listed(world):
    sid, info = _session(world)
    (Path(info.path) / "app.py").write_text("VALUE = 2\n")
    cp = checkpoints.create_checkpoint(_session_dict(world, sid), label="before the change")
    assert cp["session_id"] == sid
    assert cp["label"] == "before the change"
    assert cp["files_count"] == 1
    assert cp["head_sha"]
    assert cp["id"] > 0
    items = checkpoints.list_checkpoints(sid)
    assert len(items) == 1
    assert items[0]["id"] == cp["id"]
    # The list holds the metadata only: the patch of a checkpoint is big.
    assert "patch_text" not in items[0]
    assert "untracked_json" not in items[0]


def test_the_checkpoints_are_listed_the_newest_first(world):
    sid, info = _session(world)
    first = checkpoints.create_checkpoint(_session_dict(world, sid), label="one")
    second = checkpoints.create_checkpoint(_session_dict(world, sid), label="two")
    items = checkpoints.list_checkpoints(sid)
    assert [item["id"] for item in items] == [second["id"], first["id"]]
    assert [item["label"] for item in items] == ["two", "one"]


def test_a_checkpoint_of_a_session_without_a_worktree_is_refused(world):
    with pytest.raises(checkpoints.CheckpointError) as e:
        checkpoints.create_checkpoint(
            dict(id=7, status="created", base_ref="main", branch="cl/backend/7",
                 worktree_path="", repo_path=str(world["repo"])))
    assert e.value.code == "no_worktree"
    assert e.value.status == 404


def test_a_checkpoint_of_a_closed_session_is_refused(world):
    sid, info = _session(world)
    session = _session_dict(world, sid)
    session["status"] = "closed"
    with pytest.raises(checkpoints.CheckpointError) as e:
        checkpoints.create_checkpoint(session)
    assert e.value.code == "session_closed"
    assert e.value.status == 409
    assert checkpoints.list_checkpoints(sid) == []


def test_a_checkpoint_of_a_worktree_that_is_not_ours_is_refused(world):
    """The main checkout of the person is never one of ours: it is never
    read and never written."""
    sid, _info = _session(world)
    session = _session_dict(world, sid)
    session["worktree_path"] = str(world["repo"])       # the main checkout
    with pytest.raises(checkpoints.CheckpointError) as e:
        checkpoints.create_checkpoint(session)
    assert e.value.code == "not_a_worktree"
    assert e.value.status == 409


# ── the unit: the rewind (the round trip) ─────────────────────────────────

def test_the_rewind_puts_the_work_back(world):
    """The work of the session goes back to the moment of the checkpoint."""
    sid, info = _session(world)
    app = Path(info.path) / "app.py"
    app.write_text("VALUE = 2\n")
    (Path(info.path) / "notes.md").write_text("first\n")
    cp = checkpoints.create_checkpoint(_session_dict(world, sid), label="mark")
    # The session keeps working: it changes the file and adds another one.
    app.write_text("VALUE = 3\n")
    (Path(info.path) / "later.md").write_text("later\n")
    out = checkpoints.restore_checkpoint(_session_dict(world, sid), cp["id"])
    assert out["restored"]["checkpoint_id"] == cp["id"]
    assert app.read_text() == "VALUE = 2\n"
    assert (Path(info.path) / "notes.md").read_text() == "first\n"
    # The file that came after the checkpoint is not lost either: it is in
    # the backup checkpoint.
    assert (Path(info.path) / "later.md").exists()


def test_the_rewind_keeps_the_work_of_the_moment_as_a_backup(world):
    """Nothing is ever lost: the state that is rewound is kept first."""
    sid, info = _session(world)
    app = Path(info.path) / "app.py"
    app.write_text("VALUE = 2\n")
    cp = checkpoints.create_checkpoint(_session_dict(world, sid), label="mark")
    app.write_text("VALUE = 3\n")
    out = checkpoints.restore_checkpoint(_session_dict(world, sid), cp["id"])
    backup = out["backup_checkpoint"]
    assert backup["label"] == checkpoints.BACKUP_LABEL
    assert backup["id"] != cp["id"]
    items = checkpoints.list_checkpoints(sid)
    assert items[0]["id"] == backup["id"]
    # The backup holds the work that was rewound: it can be restored again.
    back = checkpoints.restore_checkpoint(_session_dict(world, sid), backup["id"])
    assert back["restored"]["checkpoint_id"] == backup["id"]
    assert app.read_text() == "VALUE = 3\n"


def test_the_rewind_refuses_a_session_that_is_working(world):
    sid, info = _session(world)
    cp = checkpoints.create_checkpoint(_session_dict(world, sid))
    with pytest.raises(checkpoints.CheckpointError) as e:
        checkpoints.restore_checkpoint(_session_dict(world, sid), cp["id"], is_running=True)
    assert e.value.code == "session_running"
    assert e.value.status == 409


def test_the_rewind_refuses_a_checkpoint_of_another_session(world):
    sid, info = _session(world)
    other, _other_info = _session(world, name="other")
    cp = checkpoints.create_checkpoint(_session_dict(world, sid))
    with pytest.raises(checkpoints.CheckpointError) as e:
        checkpoints.restore_checkpoint(_session_dict(world, other), cp["id"])
    assert e.value.code == "not_found"
    assert e.value.status == 404


def test_the_rewind_refuses_when_the_head_of_the_worktree_moved(world):
    """A commit that happened after the checkpoint: the work is not reset
    by accident, the restore refuses itself."""
    sid, info = _session(world)
    app = Path(info.path) / "app.py"
    app.write_text("VALUE = 2\n")
    cp = checkpoints.create_checkpoint(_session_dict(world, sid))
    app.write_text("VALUE = 3\n")
    git(info.path, "add", ".")
    git(info.path, "commit", "-q", "-m", "later")
    with pytest.raises(checkpoints.CheckpointError) as e:
        checkpoints.restore_checkpoint(_session_dict(world, sid), cp["id"])
    assert e.value.code == "head_changed"
    assert e.value.status == 409
    # Nothing was written: the work of the session is as it was.
    assert app.read_text() == "VALUE = 3\n"


# ── the unit: the guard of the paths ──────────────────────────────────────

@pytest.mark.parametrize("bad", ["../escape.txt", "/etc/passwd", "a/../../escape.txt",
                                 "./escape.txt", "", "..", "a/../b"])
def test_a_path_that_leaves_the_worktree_is_refused(tmp_path, bad):
    assert checkpoints._safe_relative(tmp_path, bad) is None


def test_a_path_inside_the_worktree_is_accepted(tmp_path):
    assert checkpoints._safe_relative(tmp_path, "a/b.txt") == tmp_path / "a" / "b.txt"


def test_the_rewind_never_writes_outside_the_worktree(world):
    """A checkpoint that carries a path that escapes the worktree writes
    nothing outside it."""
    sid, info = _session(world)
    cp = checkpoints.create_checkpoint(_session_dict(world, sid))
    outside = world["tmp"] / "escaped.txt"
    escaped = json.dumps(dict([("../escaped.txt", "pwned"),
                                ("../../escaped.txt", "pwned")]))
    with checkpoints._tx() as conn:
        conn.execute("UPDATE session_checkpoints SET untracked_json = ? WHERE id = ?",
                     (escaped, cp["id"]))
    checkpoints.restore_checkpoint(_session_dict(world, sid), cp["id"])
    assert not outside.exists()
    assert not (world["tmp"].parent / "escaped.txt").exists()


# ── the API, against the real server ───────────────────────────────────────

def test_the_patch_of_a_session_is_served(api):
    call = api["call"]
    sid, info = _session(api)
    (Path(info.path) / "app.py").write_text("VALUE = 2\n")
    st, d, _head = call("GET", f"/api/sessions/{sid}/patch")
    assert st == 200, d
    assert d["ok"] is True
    assert d["filename"] == f"cl-session-{sid}.patch"
    assert d["truncated"] is False
    assert "+VALUE = 2" in d["patch"]


def test_the_patch_can_be_downloaded_as_a_file(api):
    call = api["call"]
    sid, info = _session(api)
    (Path(info.path) / "app.py").write_text("VALUE = 2\n")
    st, d, head = call("GET", f"/api/sessions/{sid}/patch?raw=1")
    assert st == 200
    assert head["Content-Type"].startswith("text/x-diff")
    assert head["Content-Disposition"] == f'attachment; filename="cl-session-{sid}.patch"'
    assert "+VALUE = 2" in d["raw"]


def test_the_patch_of_a_session_without_a_worktree_is_an_empty_answer(api):
    call = api["call"]
    store = api["store"]
    store.mark_repo(str(api["repo"]))
    sid = store.create_session(name="s", role="backend", provider="mock", model="m",
                                repo_path=str(api["repo"]), base_ref="main",
                                budget_cost_cents=100)
    st, d, _head = call("GET", f"/api/sessions/{sid}/patch")
    assert st == 200, d
    assert d["ok"] is True
    assert d["patch"] == "" and d["truncated"] is False


def test_the_checkpoints_of_a_session_are_served(api):
    call = api["call"]
    sid, info = _session(api)
    (Path(info.path) / "app.py").write_text("VALUE = 2\n")
    st, d, _head = call("POST", f"/api/sessions/{sid}/checkpoints", dict(label="mark"))
    assert st == 201, d
    assert d["ok"] is True
    assert d["checkpoint"]["label"] == "mark"
    st, d, _head = call("GET", f"/api/sessions/{sid}/checkpoints")
    assert st == 200, d
    assert d["ok"] is True
    assert len(d["items"]) == 1
    assert d["items"][0]["label"] == "mark"
    assert "patch_text" not in d["items"][0]


def test_a_checkpoint_is_saved_over_the_api_without_a_label(api):
    call = api["call"]
    sid, _info = _session(api)
    st, d, _head = call("POST", f"/api/sessions/{sid}/checkpoints")
    assert st == 201, d
    assert d["checkpoint"]["label"] == ""


def test_the_rewind_over_the_api(api):
    call = api["call"]
    sid, info = _session(api)
    app = Path(info.path) / "app.py"
    app.write_text("VALUE = 2\n")
    st, d, _head = call("POST", f"/api/sessions/{sid}/checkpoints", dict(label="mark"))
    assert st == 201, d
    cid = d["checkpoint"]["id"]
    app.write_text("VALUE = 3\n")
    st, d, _head = call("POST", f"/api/sessions/{sid}/checkpoints/{cid}/restore")
    assert st == 200, d
    assert d["ok"] is True
    assert d["restored"]["checkpoint_id"] == cid
    assert d["backup_checkpoint"]["label"] == checkpoints.BACKUP_LABEL
    assert app.read_text() == "VALUE = 2\n"


def test_a_session_that_is_not_there_is_a_clean_404(api):
    call = api["call"]
    for path in ("/api/sessions/424242/patch", "/api/sessions/424242/checkpoints"):
        st, d, _head = call("GET", path)
        assert st == 404, path
        assert d["ok"] is False and d["error"] == "not_found", path
    st, d, _head = call("POST", "/api/sessions/424242/checkpoints")
    assert st == 404
    assert d["ok"] is False and d["error"] == "not_found", d


def test_a_checkpoint_that_is_not_there_is_a_clean_404(api):
    call = api["call"]
    sid, _info = _session(api)
    for cid in ("424242", "not-a-number", "99999999999999999999", "-1"):
        st, d, _head = call("POST", f"/api/sessions/{sid}/checkpoints/{cid}/restore")
        assert st == 404, cid
        assert d["ok"] is False and d["error"] == "not_found", cid


def test_a_label_that_is_not_a_string_is_a_clean_400(api):
    call = api["call"]
    sid, _info = _session(api)
    for body in (dict(label=5), dict(label=["a"]), dict(label="x" * 500), dict(label=dict(a=1))):
        st, d, _head = call("POST", f"/api/sessions/{sid}/checkpoints", body)
        assert st == 400, body
        assert d["ok"] is False and d["error"] == "validation_error", body


def test_a_body_that_is_not_json_is_a_clean_400(api):
    call = api["call"]
    sid, _info = _session(api)
    st, d, _head = call("POST", f"/api/sessions/{sid}/checkpoints", raw_body="not json")
    assert st == 400, d
    assert d["ok"] is False and d["error"] in ("invalid_json", "validation_error"), d
    st, d, _head = call("POST", f"/api/sessions/{sid}/checkpoints", raw_body="[1, 2]")
    assert st == 400, d
    # A body that is JSON but not an object is refused by the wire format
    # of the server, before the route even reads it.
    assert d["ok"] is False, d
    assert d["error"] in ("invalid_json", "validation_error",
                           "body must be a JSON object"), d


def test_no_answer_of_the_endpoints_is_ever_a_500(api):
    """The Zero-500 of the endpoints: whatever the client sends, the answer
    is a clean one (a 4xx of the route, never a 500 of the server)."""
    call = api["call"]
    sid, _info = _session(api)
    gets = (f"/api/sessions/{sid}/patch",
            f"/api/sessions/{sid}/patch?raw=1",
            f"/api/sessions/{sid}/patch?raw=abc",
            f"/api/sessions/{sid}/patch?raw=",
            f"/api/sessions/{sid}/checkpoints",
            "/api/sessions/1/patch",
            "/api/sessions/-1/patch",
            "/api/sessions/0/patch",
            "/api/sessions//patch",
            "/api/sessions/%20/patch",
            "/api/sessions/abc/patch",
            "/api/sessions/99999999999999999999/patch",
            "/api/sessions/1/checkpoints")
    for path in gets:
        st, d, _head = call("GET", path)
        assert st < 500, (path, st, d)
    posts = (f"/api/sessions/{sid}/checkpoints",
             f"/api/sessions/{sid}/checkpoints?x=1",
             "/api/sessions/1/checkpoints",
             "/api/sessions/abc/checkpoints",
             f"/api/sessions/{sid}/checkpoints/abc/restore",
             f"/api/sessions/{sid}/checkpoints/99999999999999999999/restore",
             f"/api/sessions/{sid}/checkpoints//restore",
             "/api/sessions/1/checkpoints/1/restore")
    for path in posts:
        st, d, _head = call("POST", path, dict())
        assert st < 500, (path, st, d)
        st, d, _head = call("POST", path, raw_body="{")
        assert st < 500, (path, st, d)


def test_the_endpoints_are_not_read_from_another_machine(api):
    """The work of the owner, on the disk of this machine: from another
    machine the answer is a 403, not the work."""
    sid, _info = _session(api)
    for call_route, kwargs in (
            (routes_sessions.session_patch, dict(sid=str(sid))),
            (routes_sessions.session_checkpoints, dict(sid=str(sid))),
            (routes_sessions.create_session_checkpoint, dict(sid=str(sid))),
            (routes_sessions.restore_session_checkpoint, dict(sid=str(sid), cid="1"))):
        handler = _Handler(local=False)
        call_route(handler, **kwargs)
        assert handler.status == 403, call_route
        body = json.loads(handler.body.decode("utf-8"))
        assert body["ok"] is False and body["error"] == "local_only", call_route


def test_the_endpoints_of_this_machine_are_served(api):
    """The same routes, called on this machine (the way the offline evals
    call them), answer the work."""
    sid, info = _session(api)
    (Path(info.path) / "app.py").write_text("VALUE = 2\n")
    handler = _Handler(local=True)
    routes_sessions.session_patch(handler, sid=str(sid))
    assert handler.status == 200
    body = json.loads(handler.body.decode("utf-8"))
    assert body["ok"] is True and "+VALUE = 2" in body["patch"]


# ── the page: the button, the list and the words ──────────────────────────

class _Scan(HTMLParser):
    """The elements of the page, with their attributes."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.elements = []
        self.inline_scripts = 0
        self.style_attrs = 0
        self.handlers = []

    def handle_starttag(self, tag, attrs):
        a = dict([(k.lower(), v or "") for k, v in attrs])
        self.elements.append((tag, a))
        if tag == "script" and "src" not in a:
            self.inline_scripts += 1
        for name in a:
            if name.startswith("on"):
                self.handlers.append(name)
            elif name == "style":
                self.style_attrs += 1

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)


def _page() -> _Scan:
    scan = _Scan()
    scan.feed(HTML)
    return scan


def _inline_blocks() -> tuple:
    """The two copies of the dictionary of the page (the English one and
    the Spanish one)."""
    start_en = JS.index("    en: ")
    start_es = JS.index("    es: ")
    return JS[start_en:start_es], JS[start_es:]


def _keys(block: str) -> set:
    """The keys of a copy of the dictionary of the page."""
    out = set()
    for line in block.splitlines():
        match = re.match(r"\s*([a-z_]+):\s*'", line)
        if match:
            out.add(match.group(1))
    return out


def test_the_sheet_of_the_diff_has_the_patch_and_the_checkpoints():
    """The sheet of the diff has the button of the .patch, the row of the
    checkpoint and the list of the checkpoints."""
    scan = _page()
    ids = set([a.get("id") for _tag, a in scan.elements if a.get("id")])
    assert "diff-modal-patch" in ids
    assert "diff-modal-checkpoint-save" in ids
    assert "diff-modal-checkpoint-label" in ids
    assert "diff-modal-checkpoints" in ids
    # The script talks to the four endpoints of the task.
    assert "'/api/sessions/' + encodeURIComponent(sid)" in JS
    assert "'/patch?raw=1'" in JS
    assert "'/checkpoints'" in JS
    assert "'/restore'" in JS


def test_the_way_back_is_one_click_and_asks_first():
    """The rewind asks before it writes, and it keeps a backup."""
    assert "confirmBox(t('confirm_rewind'" in JS
    assert "rewindCheckpoint" in JS
    assert "loadCheckpoints" in JS
    assert "paintCheckpoints" in JS


def test_the_page_of_the_sessions_ships_no_inline_code():
    """The strict policy of the server (script-src 'self', style-src 'self')
    allows none of it."""
    scan = _page()
    assert scan.inline_scripts == 0
    assert scan.style_attrs == 0
    assert scan.handlers == []
    assert not re.search(r"""\sstyle\s*=\s*["']""", JS)
    assert not re.search(r"""setAttribute\(\s*["'](?:style|on)""", JS, re.I)
    assert not re.search(r"""\bon[a-z]{3,}\s*=\s*["']""", JS)
    # The download of the .patch does not write a link into the page either.
    assert not re.search(r"\.href\s*=", JS)
    assert not re.search(r"\.innerHTML\b", JS)


def test_the_words_of_the_checkpoints_are_in_both_languages():
    en = json.loads((WEB / "i18n" / "sessions.en.json").read_text(encoding="utf-8"))["sessions"]
    es = json.loads((WEB / "i18n" / "sessions.es.json").read_text(encoding="utf-8"))["sessions"]
    assert list(en) == list(es), "same keys, same order"
    for key in CHECKPOINT_WORDS:
        assert key in en, key
        assert key in es, key
        assert en[key].strip(), key
        assert es[key].strip(), key
    # The copy the script keeps for a page with no dictionary has them too.
    block_en, block_es = _inline_blocks()
    for block in (block_en, block_es):
        keys = _keys(block)
        for key in CHECKPOINT_WORDS:
            assert key in keys, key


def test_the_stylesheet_of_the_checkpoints_uses_the_tokens_of_the_design():
    """The styles of the new part of the sheet live in the stylesheet of
    the page, and they use the tokens of the design system."""
    css = (WEB / "sessions.css").read_text(encoding="utf-8")
    assert ".checkpoint-row" in css
    assert ".checkpoints" in css
    for line in css.splitlines():
        for name in re.findall(r"var\(\s*(--[a-zA-Z0-9-]+)", line):
            assert name.startswith("--cl-"), name

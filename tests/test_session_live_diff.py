"""The live diff of a session (task #281).

The owner wants to see what a session is doing to the code *now*: the files
it touched and the lines it added and removed, without leaving the page.

What is checked here:

* the unit: the size of the answer (``max_bytes``) is validated and
  clamped, and the diff of a worktree is read with git — against a real
  repository, made here, with a real worktree;
* the API: ``GET /api/sessions/<id>/diff`` against the REAL local server,
  with a real session, a real repository and a real worktree;
* the Zero-500: no answer of the endpoint is ever a 500, whatever the
  client sends;
* the page: the button of the card, the sheet of the diff and the words of
  the sheet — with no inline code (the strict policy of the server).

    pytest tests/test_session_live_diff.py -v
"""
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
from ops_dashboard.sessions import livediff, worktrees

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
JS = (WEB / "sessions.js").read_text(encoding="utf-8")
HTML = (WEB / "sessions.html").read_text(encoding="utf-8")

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           "GIT_CONFIG_NOSYSTEM": "1"}

# The words of the sheet of the diff (task #281): they have to be in both
# languages, and in the copy the script keeps for a page with no dictionary.
DIFF_WORDS = ("view_diff", "diff_title", "diff_refresh", "diff_close", "diff_files",
              "diff_no_files", "diff_no_worktree", "diff_loading", "diff_meta")


def git(cwd, *args) -> str:
    """A git of the tests: no hooks, no global configuration, no network."""
    env = {**os.environ, **GIT_ENV, "HOME": str(cwd)}
    return subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True,
                          text=True, env=env).stdout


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
def api(tmp_path, repo, monkeypatch):
    """The REAL local server, with its own database and its own worktrees."""
    dbp = tmp_path / "live.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    monkeypatch.setenv(worktrees.WORKTREES_ENV, str(tmp_path / "wt"))
    from ops_dashboard import db
    monkeypatch.setattr(db, "DB_PATH", dbp)
    db.init_db()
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

    def call(method, path, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json",
                                              **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                raw, status = r.read(), r.status
        except urllib.error.HTTPError as e:
            raw, status = e.read(), e.code
        try:
            return status, json.loads(raw)
        except ValueError:
            return status, {"raw": raw.decode("utf-8", "replace")}

    yield {"call": call, "repo": repo, "tmp": tmp_path, "store": routes_sessions.supervisor().store}
    routes_sessions.configure()
    server.shutdown()


def _session(api, repo, *, name="s"):
    """A session of the store, with its own worktree on its own branch."""
    store = api["store"]
    store.mark_repo(str(repo))
    sid = store.create_session(name=name, role="backend", provider="mock", model="m",
                                repo_path=str(repo), base_ref="main", budget_cost_cents=100)
    info = worktrees.create(str(repo), "main", session_id=sid, role="backend",
                             root=api["tmp"] / "wt")
    store.set_session_worktree(sid, info.path, info.branch)
    return sid, info


class _Handler:
    """The little a route needs: the headers and the answer.

    It is what the offline evals use too: a route called in this very
    process, on this very machine.
    """

    def __init__(self, local: bool = True) -> None:
        self.headers: dict[str, str] = {}
        self.path = ""
        self.status = 0
        self.body = b""
        self._local = local

    def _send(self, status: int, body: bytes, content_type: str = "application/json") -> None:
        self.status, self.body = status, body

    def _is_local(self) -> bool:
        return self._local


# ── the unit: the size of the answer ──────────────────────────────────────

def test_the_size_of_the_answer_is_the_default_one():
    assert livediff.parse_max_bytes(None) == livediff.DEFAULT_MAX_BYTES
    assert livediff.parse_max_bytes("") == livediff.DEFAULT_MAX_BYTES
    assert livediff.parse_max_bytes("  ") == livediff.DEFAULT_MAX_BYTES
    assert livediff.DEFAULT_MAX_BYTES == 32768


def test_a_size_outside_the_limits_is_brought_back_inside_them():
    assert livediff.parse_max_bytes("1") == livediff.MIN_MAX_BYTES
    assert livediff.parse_max_bytes("512") == livediff.MIN_MAX_BYTES
    assert livediff.parse_max_bytes("4096") == 4096
    assert livediff.parse_max_bytes("999999999") == livediff.MAX_MAX_BYTES
    assert livediff.MIN_MAX_BYTES == 1024 and livediff.MAX_MAX_BYTES == 200_000


@pytest.mark.parametrize("bad", ["abc", "-1", "0", "1.5", "1e3", "+5", "0x10", " 12 34",
                                 "١٢", "9" * 5000, "None", "null"])
def test_a_size_that_is_not_a_positive_number_is_refused(bad):
    with pytest.raises(livediff.MaxBytesError):
        livediff.parse_max_bytes(bad)


def test_a_size_that_is_a_boolean_is_refused():
    with pytest.raises(livediff.MaxBytesError):
        livediff.parse_max_bytes(True)


# ── the unit: the diff of a worktree, read with git ───────────────────────

def test_the_diff_of_a_worktree_is_read_with_git(repo, tmp_path):
    info = worktrees.create(str(repo), "main", session_id=7, role="backend",
                             root=tmp_path / "wt")
    (Path(info.path) / "feature.py").write_text("def f():\n    return 42\n")
    git(info.path, "add", ".")
    git(info.path, "commit", "-q", "-m", "feature")
    out = livediff.live_diff({"id": 7, "branch": info.branch, "base_ref": "main",
                               "worktree_path": str(info.path), "repo_path": str(repo),
                               "status": "running"})
    assert out["ok"] is True
    assert out["session_id"] == 7
    assert out["branch"] == info.branch
    assert out["has_worktree"] is True
    assert out["truncated"] is False
    assert out["files"] == ["feature.py"]
    assert "+    return 42" in out["diff"]
    assert "feature.py" in out["stat"]
    assert out["file_stats"][0]["path"] == "feature.py"
    assert out["file_stats"][0]["additions"] == 2


def test_the_work_of_the_session_that_is_not_committed_is_in_the_diff(repo, tmp_path):
    info = worktrees.create(str(repo), "main", session_id=8, role="backend",
                             root=tmp_path / "wt")
    (Path(info.path) / "app.py").write_text("VALUE = 2\n")
    out = livediff.live_diff({"id": 8, "branch": info.branch, "base_ref": "main",
                               "worktree_path": str(info.path), "repo_path": str(repo),
                               "status": "running"})
    assert out["has_worktree"] is True
    assert out["files"] == ["app.py"]
    assert "-VALUE = 1" in out["diff"] and "+VALUE = 2" in out["diff"]


def test_a_session_without_a_worktree_has_an_empty_diff(repo):
    out = livediff.live_diff({"id": 9, "branch": "cl/backend/9", "base_ref": "main",
                               "worktree_path": "", "repo_path": str(repo),
                               "status": "created"})
    assert out["ok"] is True
    assert out["has_worktree"] is False
    assert out["files"] == [] and out["diff"] == "" and out["truncated"] is False
    assert out["session_id"] == 9 and out["branch"] == "cl/backend/9"


def test_a_worktree_that_is_gone_has_an_empty_diff(repo, tmp_path):
    out = livediff.live_diff({"id": 10, "branch": "cl/backend/10", "base_ref": "main",
                               "worktree_path": str(tmp_path / "gone"), "repo_path": str(repo),
                               "status": "closed"})
    assert out["has_worktree"] is False
    assert out["files"] == [] and out["diff"] == ""


def test_a_repository_that_is_not_a_repository_has_an_empty_diff(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "a.txt").write_text("hello\n")
    out = livediff.live_diff({"id": 11, "branch": "cl/backend/11", "base_ref": "main",
                               "worktree_path": str(plain), "repo_path": str(plain),
                               "status": "running"})
    assert out["has_worktree"] is True      # the directory is there
    assert out["files"] == [] and out["diff"] == ""   # but it is not a repository


def test_a_diff_that_does_not_fit_is_cut_and_says_so(repo, tmp_path):
    info = worktrees.create(str(repo), "main", session_id=12, role="backend",
                             root=tmp_path / "wt")
    (Path(info.path) / "big.py").write_text("".join(f"line {i}\n" for i in range(4000)))
    git(info.path, "add", ".")
    git(info.path, "commit", "-q", "-m", "big")
    out = livediff.live_diff({"id": 12, "branch": info.branch, "base_ref": "main",
                               "worktree_path": str(info.path), "repo_path": str(repo),
                               "status": "running"}, max_bytes=livediff.MIN_MAX_BYTES)
    assert out["truncated"] is True
    assert len(out["diff"].encode("utf-8")) <= livediff.MIN_MAX_BYTES
    assert out["diff"].endswith("\n")        # cut at a line, not in the middle of one


def test_a_base_that_is_gone_is_read_against_head(repo, tmp_path):
    info = worktrees.create(str(repo), "main", session_id=13, role="backend",
                             root=tmp_path / "wt")
    (Path(info.path) / "app.py").write_text("VALUE = 3\n")
    out = livediff.live_diff({"id": 13, "branch": info.branch, "base_ref": "a-branch-that-is-gone",
                               "worktree_path": str(info.path), "repo_path": str(repo),
                               "status": "running"})
    assert out["ok"] is True
    assert out["files"] == ["app.py"]
    assert "+VALUE = 3" in out["diff"]


# ── the API, against the real server ───────────────────────────────────────

def test_the_diff_of_a_session_is_served(api, repo):
    call = api["call"]
    sid, info = _session(api, repo)
    (Path(info.path) / "feature.py").write_text("def f():\n    return 42\n")
    git(info.path, "add", ".")
    git(info.path, "commit", "-q", "-m", "feature")
    st, d = call("GET", f"/api/sessions/{sid}/diff")
    assert st == 200, d
    assert d["ok"] is True
    assert d["session_id"] == sid
    assert d["branch"] == info.branch
    assert d["has_worktree"] is True
    assert d["truncated"] is False
    assert d["files"] == ["feature.py"]
    assert "+    return 42" in d["diff"]
    assert "feature.py" in d["stat"]


def test_the_diff_of_a_session_without_a_worktree_is_an_empty_answer(api, repo):
    call = api["call"]
    store = api["store"]
    store.mark_repo(str(repo))
    sid = store.create_session(name="s", role="backend", provider="mock", model="m",
                                repo_path=str(repo), base_ref="main", budget_cost_cents=100)
    st, d = call("GET", f"/api/sessions/{sid}/diff")
    assert st == 200, d
    assert d["ok"] is True
    assert d["session_id"] == sid
    assert d["has_worktree"] is False
    assert d["files"] == [] and d["diff"] == "" and d["truncated"] is False


def test_a_session_that_is_not_there_is_a_clean_404(api):
    call = api["call"]
    for path in ("/api/sessions/424242/diff", "/api/sessions/not-a-number/diff",
                 "/api/sessions/99999999999999999999/diff"):
        st, d = call("GET", path)
        assert st == 404, path
        assert d["ok"] is False and d["error"] == "not_found", path


def test_a_size_that_is_not_a_number_is_a_clean_400(api, repo):
    call = api["call"]
    sid, _info = _session(api, repo)
    for bad in ("abc", "-1", "0", "1.5", "1e3", "9" * 5000):
        st, d = call("GET", f"/api/sessions/{sid}/diff?max_bytes={bad}")
        assert st == 400, bad
        assert d["ok"] is False and d["error"] == "validation_error", bad


def test_a_size_outside_the_limits_is_brought_back_inside_them_over_the_api(api, repo):
    call = api["call"]
    sid, _info = _session(api, repo)
    st, d = call("GET", f"/api/sessions/{sid}/diff?max_bytes=1")
    assert st == 200 and d["ok"] is True
    st, d = call("GET", f"/api/sessions/{sid}/diff?max_bytes=999999999")
    assert st == 200 and d["ok"] is True
    st, d = call("GET", f"/api/sessions/{sid}/diff?max_bytes=99999999999999999999")
    assert st == 200 and d["ok"] is True


def test_no_answer_of_the_endpoint_is_ever_a_500(api, repo):
    """The Zero-500 of the endpoint: whatever the client sends, the answer
    is a clean one (a 4xx of the route, never a 500 of the server)."""
    call = api["call"]
    sid, _info = _session(api, repo)
    for path in (f"/api/sessions/{sid}/diff",
                 f"/api/sessions/{sid}/diff?max_bytes=",
                 f"/api/sessions/{sid}/diff?max_bytes=%20",
                 f"/api/sessions/{sid}/diff?max_bytes=+5",
                 f"/api/sessions/{sid}/diff?max_bytes=1e3",
                 f"/api/sessions/{sid}/diff?max_bytes=99999999999999999999",
                 f"/api/sessions/{sid}/diff?max_bytes=0",
                 "/api/sessions/1/diff",
                 "/api/sessions/-1/diff",
                 "/api/sessions/0/diff",
                 "/api/sessions//diff",
                 "/api/sessions/%20/diff"):
        st, d = call("GET", path)
        assert st < 500, (path, st, d)


def test_the_diff_is_not_read_from_another_machine(api, repo):
    """The diff is the work of the owner, on the disk of this machine: from
    another machine the answer is a 403, not the diff."""
    sid, _info = _session(api, repo)
    handler = _Handler(local=False)
    routes_sessions.session_diff(handler, sid=str(sid))
    assert handler.status == 403
    body = json.loads(handler.body.decode("utf-8"))
    assert body["ok"] is False and body["error"] == "local_only"


def test_the_diff_of_this_machine_is_served(api, repo):
    """The same route, called on this machine (the way the offline evals
    call it), answers the diff."""
    sid, info = _session(api, repo)
    (Path(info.path) / "feature.py").write_text("def f():\n    return 42\n")
    git(info.path, "add", ".")
    git(info.path, "commit", "-q", "-m", "feature")
    handler = _Handler(local=True)
    routes_sessions.session_diff(handler, sid=str(sid))
    assert handler.status == 200
    body = json.loads(handler.body.decode("utf-8"))
    assert body["ok"] is True and body["files"] == ["feature.py"]


# ── the page: the button, the sheet and the words ──────────────────────────

class _Scan(HTMLParser):
    """The elements of the page, with their attributes."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.elements: list[tuple[str, dict[str, str]]] = []
        self.inline_scripts = 0
        self.style_attrs = 0
        self.handlers: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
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


def test_the_card_of_a_session_has_a_button_to_see_its_diff():
    """The button of the card opens the sheet of the diff."""
    assert "t('view_diff')" in JS
    assert "openDiffModal" in JS
    assert "/diff" in JS
    assert "'/api/sessions/' + encodeURIComponent(sid) + '/diff'" in JS


def test_the_sheet_of_the_diff_is_a_dialog_that_starts_closed():
    """The sheet says what it is (a modal dialog with a name) and it starts
    closed: nothing is announced before it opens."""
    scan = _page()
    dialogs = [(tag, a) for tag, a in scan.elements if a.get("role") == "dialog"]
    assert dialogs, "the page has no dialog at all"
    ids = {a.get("id") for _tag, a in scan.elements if a.get("id")}
    for _tag, a in dialogs:
        assert a.get("aria-modal") == "true"
        assert a.get("aria-labelledby") or a.get("aria-label")
        for token in (a.get("aria-labelledby") or "").split():
            assert token in ids, token
    sheet = [a for _tag, a in scan.elements if a.get("id") == "diff-modal"]
    assert sheet, "the sheet of the diff is not in the page"
    assert "hidden" in sheet[0], "the sheet of the diff starts open"


def test_the_sheet_of_the_diff_has_a_refresh_and_a_way_out():
    scan = _page()
    ids = {a.get("id") for _tag, a in scan.elements if a.get("id")}
    assert "diff-modal-refresh" in ids
    assert "diff-modal-close" in ids
    assert "diff-modal-files" in ids
    assert "diff-modal-body" in ids
    assert "diff-modal-refresh" in JS and "diff-modal-close" in JS


def test_the_escape_key_closes_the_sheet_of_the_diff():
    """Escape is the way out for the people who type."""
    assert "closeDiffModal" in JS
    assert re.search(r"addEventListener\(\s*'keydown'", JS)
    assert "Escape" in JS
    block = JS[JS.index("'keydown'"):]
    assert "closeDiffModal" in block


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


def test_the_words_of_the_sheet_are_in_both_languages():
    en = json.loads((WEB / "i18n" / "sessions.en.json").read_text(encoding="utf-8"))["sessions"]
    es = json.loads((WEB / "i18n" / "sessions.es.json").read_text(encoding="utf-8"))["sessions"]
    assert list(en) == list(es), "same keys, same order"
    for key in DIFF_WORDS:
        assert key in en, key
        assert key in es, key
        assert en[key].strip(), key
        assert es[key].strip(), key
    # The copy the script keeps for a page with no dictionary has them too.
    inline = re.search(r"\n    en: \{(.*?)\n    \},\n    es: \{", JS, re.S)
    inline_es = re.search(r"\n    es: \{(.*?)\n    \}\n  \};", JS, re.S)
    assert inline and inline_es
    for block in (inline.group(1), inline_es.group(1)):
        keys = set(re.findall(r"(?:^|[\s,{])([a-z_]+):\s*'", block))
        for key in DIFF_WORDS:
            assert key in keys, key


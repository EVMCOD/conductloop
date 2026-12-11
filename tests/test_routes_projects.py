"""The projects group, out of the monolith (task #21).

``/api/projects``, ``/api/project`` and ``/api/project_report`` moved from
server.py's if/elif onto the shared route registry
(``ops_dashboard/routes_projects.py``). This file pins what the move must not
change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies (the JSON is
  still the indented one, the errors are still the same bytes);
* the same security: a GET from outside the machine needs a session, exactly
  as before the move.

On top of that it locks in the zero-500 stability of the group: every route,
with every method and with the bodies a request can carry (the good ones,
the empty ones, the broken ones and the ones of a project that is not there),
answers with a status and never with the traceback of the server. The edge
cases of the lookup are pinned as well (the name of a project is found by
its key, by its alias, in any case and with the spaces around it; a name that
is not a project is a 404), and the shapes the rollup has to survive (a
project with a child, a document without a title, a URL that never answered,
a registry whose lists were left empty) are answered too.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

PROJECT_ROUTES = (
    ("GET", "/api/projects"),
    ("GET", "/api/project"),
    ("GET", "/api/project_report"),
)

# The writes of the group: it reads the registry of the projects and writes
# nothing, so they are registered to answer a clean 404 (in JSON) instead of
# falling through to the chain of the monolith.
WRITE_ROUTES = tuple(
    (method, path)
    for method in ("POST", "PUT", "PATCH", "DELETE")
    for path in ("/api/projects", "/api/project", "/api/project_report")
)

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = (
    "Traceback (most recent call last)",
    "internal server error",
    "TemplateNotFound",
    "jinja2.exceptions",
)


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from ops_dashboard import db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "projects.db")
    _db.init_db()
    return _db


@pytest.fixture()
def registry(tmp_path, monkeypatch):
    """Two fictional projects. The registry of the app ships empty, and the
    lookup of a repository by name must not reach the real home directory."""
    from ops_dashboard import projects
    from ops_dashboard.indexers import repos

    repo = tmp_path / "northwind"
    repo.mkdir()
    monkeypatch.setattr(repos, "HOME", tmp_path)
    monkeypatch.setattr(repos, "WORKSPACE", tmp_path / "workspace")
    monkeypatch.setattr(projects, "PROJECTS", [
        projects.Project(key="northwind", name="Northwind", aliases=["northwind"],
                         repo_paths=[str(repo)], url_names=["northwind"]),
        projects.Project(key="alex", name="Alex", aliases=["alex"]),
    ])
    return projects.PROJECTS


@pytest.fixture()
def registry_with_data(registry, db, tmp_path):
    """The same registry, with the shapes the rollup has to survive.

    A parent project with a child, a document without a title (the file name
    is the title then) and a URL whose last answer was not a 2xx.
    """
    from ops_dashboard import projects
    from ops_dashboard.indexers import live_urls

    repo = tmp_path / "northwind"
    registry.append(projects.Project(
        key="northwind-mobile", name="Northwind mobile",
        aliases=["mobile"], parent="northwind"))
    live_urls.ensure_schema()
    with db.db() as conn:
        conn.execute(
            "INSERT INTO documents (source, path, title, content, mtime, indexed_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("repo", str(repo / "notes.md"), None,
             "the notes of Northwind", 1700000000, 1700000000))
        conn.execute(
            "INSERT INTO live_urls (name, url, project, kind, checked_at, "
            "status_code, ok, latency_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("northwind", "https://northwind.example", "northwind", "web",
             1700000000, None, 0, 42))
    return projects.PROJECTS


@pytest.fixture()
def broken_registry(registry, monkeypatch):
    """A registry whose lists were left empty.

    ``null`` where a list of aliases belongs is a thing a person writes by
    accident: the file is valid JSON and the app only has to survive it.
    """
    from ops_dashboard import projects

    monkeypatch.setattr(projects, "PROJECTS", [
        projects.Project(key="northwind", name="Northwind", aliases=None,
                         repo_paths=None, url_names=None),
    ])
    return projects.PROJECTS


@pytest.fixture()
def server(db, registry, tmp_path, monkeypatch):
    """The real handler on a real port; ``peer`` fakes where the request came
    from (another machine on the LAN).

    The registry of the app is the one of the ``registry`` fixture; a test
    that asks for another one (``registry_with_data``, ``broken_registry``)
    replaces it, and the server reads the registry when it answers.
    """
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path))
    servers: list[ThreadingHTTPServer] = []

    def start(peer: str | None = None) -> str:
        class Handler(DashboardHandler):
            def setup(self):
                super().setup()
                if peer:
                    self.client_address = (peer, 51000)

            def log_message(self, *args):
                pass

        port = _free_port()
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        servers.append(httpd)
        # A short poll interval: the server of a test is stopped at the end
        # of it, and the wait of the stop is the wait of the poll.
        threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02},
                         daemon=True).start()
        return f"http://127.0.0.1:{port}"

    yield start
    for httpd in servers:
        httpd.shutdown()


def _get(base: str, path: str):
    req = urllib.request.Request(f"{base}{path}", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _request(base: str, method: str, path: str, payload=None, *,
             raw: bytes | None = None) -> tuple[int, object, str]:
    """(status, the headers, the body as text) of a request.

    A 400 or a 500 is a status and not an exception: the tests are about
    them.
    """
    data = raw
    if data is None and payload is not None:
        data = json.dumps(payload).encode("utf-8")
    headers = {"Accept-Language": "en"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{base}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.headers, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read().decode("utf-8", "replace")


def _looks_like_a_server_error(text: str) -> bool:
    """True when the body of the answer carries the traceback of the server."""
    return any(marker in text for marker in _ERROR_MARKERS)


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_project_routes_are_registered():
    """The group left server.py: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in PROJECT_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_projects_group_back():
    """The point of the move: server.py does not answer the projects any more."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    assert 'path == "/api/projects"' not in src
    assert 'path == "/api/project"' not in src
    assert 'path == "/api/project_report"' not in src
    assert "projects.all_projects_summary()" not in src


# ── the same answers as before ────────────────────────────────────────────

def test_the_list_of_projects(server, registry):
    st, body, ctype = _get(server(), "/api/projects")
    assert st == 200
    assert ctype == "application/json"
    rows = json.loads(body)
    assert [r["key"] for r in rows] == ["northwind", "alex"]
    # The serialization is the one of before the move: indented, not compact.
    assert body == json.dumps(rows, ensure_ascii=False, default=str, indent=2).encode()


def test_the_rollup_of_one_project(server, registry):
    st, body, ctype = _get(server(), "/api/project?name=northwind")
    assert st == 200
    assert ctype == "application/json"
    roll = json.loads(body)
    assert roll["project"]["key"] == "northwind"
    assert roll["project"]["name"] == "Northwind"
    # The repository of the project is on disk, so the rollup knows about it.
    assert [r["name"] for r in roll["repos"]] == ["northwind"]
    assert body == json.dumps(roll, ensure_ascii=False, default=str, indent=2).encode()


def test_the_rollup_without_a_name_is_refused(server, registry):
    st, body, ctype = _get(server(), "/api/project")
    assert st == 400
    assert ctype == "application/json"
    assert body == b'{"error":"missing name"}'


def test_the_rollup_of_a_project_that_does_not_exist_is_not_found(server, registry):
    st, body, _ = _get(server(), "/api/project?name=nothing-here")
    assert st == 404
    assert body == b'{"error":"not found"}'


def test_the_report_of_a_project_is_markdown(server, registry):
    st, body, ctype = _get(server(), "/api/project_report?key=northwind")
    assert st == 200
    assert ctype == "text/markdown; charset=utf-8"
    text = body.decode("utf-8")
    assert text.startswith("# Northwind — Status report")
    assert "## URLs" in text and "## Repositories" in text
    assert "northwind" in text


def test_the_report_without_a_key_is_refused(server, registry):
    st, body, _ = _get(server(), "/api/project_report")
    assert st == 400
    assert body == b'{"error":"key required"}'


def test_the_report_of_a_project_that_does_not_exist_is_not_found(server, registry):
    st, body, _ = _get(server(), "/api/project_report?key=nothing-here")
    assert st == 404
    assert body == b'{"error":"not found"}'


# ── the same security: a GET needs a session from outside ─────────────────

def test_the_project_routes_are_not_public(server, registry):
    """Before the move these were ordinary GETs: from another machine they
    need a session, and they still do."""
    base = server(peer="192.168.50.7")
    for path in ("/api/projects", "/api/project?name=northwind",
                 "/api/project_report?key=northwind"):
        st, _, _ = _get(base, path)
        assert st == 401, (path, st)
    # From the machine itself there is nothing to ask for.
    for path in ("/api/projects", "/api/project?name=northwind",
                 "/api/project_report?key=northwind"):
        st, _, _ = _get(server(), path)
        assert st == 200, (path, st)


# ── the writes of the group: it reads the registry and writes nothing ─────

def test_the_write_routes_of_the_group_are_registered():
    """The writes are on the registry too: they answer a clean 404.

    A route that is not registered falls through to the chain of the
    monolith, and the answer there is a plain text: the caller of an API
    deserves JSON on every path.
    """
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = set(router.registered())
    for method, path in WRITE_ROUTES:
        assert (method, path) in registered, (method, path)


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("path", ["/api/projects", "/api/project", "/api/project_report"])
def test_the_group_does_not_write(server, registry, method, path):
    """A write on the paths of the group is a clean 404, in JSON.

    The registry of the projects is a file on disk: the group reads it and
    writes nothing. The answer says so, and it never carries the traceback
    of the server.
    """
    st, headers, text = _request(server(), method, path, dict(name="northwind"))
    assert st == 404, f"{method} {path} answered {st}: {text[:200]}"
    assert "json" in headers.get("Content-Type", "").lower(), headers.get("Content-Type")
    assert json.loads(text) == dict(error="not found")
    assert not _looks_like_a_server_error(text)


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_a_write_with_a_broken_body_is_refused_the_same_way(server, registry, method):
    """A body that is not JSON does not make the group answer differently."""
    base = server()
    for raw in (b"{not json", b"", b"{}"):
        st, headers, text = _request(base, method, "/api/projects", raw=raw)
        assert st == 404, (method, raw, st)
        assert "json" in headers.get("Content-Type", "").lower()
        assert json.loads(text) == dict(error="not found")


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_a_write_with_a_body_that_is_not_an_object_is_refused_by_the_guard(server, registry, method):
    """A body that is not an object is refused by the guard of the request
    layer, before the answer of the path is even looked for."""
    base = server()
    for raw in (b"[1, 2]", b"null", b'"northwind"', b"5"):
        st, headers, text = _request(base, method, "/api/projects", raw=raw)
        assert st == 400, (method, raw, st)
        assert "json" in headers.get("Content-Type", "").lower()
        assert json.loads(text)["error"] == "body must be a JSON object"


def test_a_write_does_not_change_the_registry(server, registry):
    """Nothing is written: the projects are the ones of before."""
    base = server()
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        _request(base, method, "/api/project", dict(name="northwind"))
    st, body, _ = _get(base, "/api/project?name=northwind")
    assert st == 200
    assert json.loads(body)["project"]["key"] == "northwind"
    assert [p.key for p in registry] == ["northwind", "alex"]


def test_the_writes_of_the_group_need_the_machine(server, registry):
    """A write from another machine is refused before the group sees it.

    The group writes nothing, but the gate of the writes is the gate of
    every write of the app: a session, or the machine itself.
    """
    base = server(peer="192.168.50.7")
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        st, _, text = _request(base, method, "/api/projects", dict(name="northwind"))
        assert st == 401, (method, st)


# ── the edge cases of the lookup ──────────────────────────────────────────

def test_the_rollup_of_an_empty_name_is_refused(server, registry):
    """A name that is there but empty is no name at all."""
    for path in ("/api/project?name=", "/api/project?name"):
        st, body, _ = _get(server(), path)
        assert st == 400, path
        assert body == b'{"error":"missing name"}'


def test_the_report_of_an_empty_key_is_refused(server, registry):
    for path in ("/api/project_report?key=", "/api/project_report?key"):
        st, body, _ = _get(server(), path)
        assert st == 400, path
        assert body == b'{"error":"key required"}'


def test_the_rollup_finds_the_project_in_any_case(server, registry):
    """The name of a project is not case sensitive."""
    st, body, _ = _get(server(), "/api/project?name=Northwind")
    assert st == 200
    assert json.loads(body)["project"]["key"] == "northwind"


def test_the_rollup_ignores_the_spaces_around_the_name(server, registry):
    st, body, _ = _get(server(), "/api/project?name=%20northwind%20")
    assert st == 200
    assert json.loads(body)["project"]["key"] == "northwind"


def test_the_rollup_finds_the_project_by_a_part_of_its_alias(server, registry):
    """The lookup is a soft one: a part of an alias is enough."""
    st, body, _ = _get(server(), "/api/project?name=north")
    assert st == 200
    assert json.loads(body)["project"]["key"] == "northwind"


def test_the_rollup_takes_the_first_name_of_the_query(server, registry):
    """A query that repeats the name answers with the first one."""
    st, body, _ = _get(server(), "/api/project?name=alex&name=northwind")
    assert st == 200
    assert json.loads(body)["project"]["key"] == "alex"


@pytest.mark.parametrize("name", [
    "north%20wind",        # a name that is not a name
    "%00",                 # a null byte
    "%FF%FE",              # bytes that are not text
    "..%2F..%2Fetc%2Fpasswd",
    "x" * 2000,            # a name longer than any alias
])
def test_the_rollup_of_a_name_that_is_not_a_project_is_not_found(server, registry, name):
    """A name that is not a project is a 404, not a broken server."""
    st, body, _ = _get(server(), f"/api/project?name={name}")
    assert st == 404, name
    assert body == b'{"error":"not found"}'


@pytest.mark.parametrize("key", ["north%20wind", "%00", "x" * 2000])
def test_the_report_of_a_key_that_is_not_a_project_is_not_found(server, registry, key):
    st, body, _ = _get(server(), f"/api/project_report?key={key}")
    assert st == 404, key
    assert body == b'{"error":"not found"}'


def test_the_rollup_of_a_project_that_is_not_in_the_registry_is_not_found(server, registry):
    """The key of a project that was removed is a 404."""
    st, body, _ = _get(server(), "/api/project?name=removed")
    assert st == 404
    assert body == b'{"error":"not found"}'


# ── the shapes the rollup has to survive ──────────────────────────────────

def test_the_report_of_a_parent_project_lists_its_children(server, registry_with_data):
    """A project with sub-products says so, and names them."""
    st, body, _ = _get(server(), "/api/project_report?key=northwind")
    assert st == 200
    text = body.decode("utf-8")
    assert "**Parent project**" in text
    assert "- `northwind-mobile`" in text


def test_the_report_of_a_project_without_urls_or_repos_says_so(server, registry_with_data):
    """A project with nothing around it still gets a report."""
    st, body, _ = _get(server(), "/api/project_report?key=alex")
    assert st == 200
    text = body.decode("utf-8")
    assert "_no URLs configured_" in text
    assert "_no repos on disk_" in text
    assert "## Mentioned in 0 docs" in text


def test_the_report_counts_the_urls_that_are_up(server, registry_with_data):
    """The report counts the URLs that answer, and names the ones that do not."""
    st, body, _ = _get(server(), "/api/project_report?key=northwind")
    assert st == 200
    text = body.decode("utf-8")
    assert "**0/1 up**" in text
    assert "🔴" in text
    # The URL never answered: the report says so instead of printing a hole.
    assert "no answer" in text


def test_the_report_names_the_file_of_a_document_without_a_title(server, registry_with_data):
    """A document without a title is named after its file."""
    st, body, _ = _get(server(), "/api/project_report?key=northwind")
    assert st == 200
    text = body.decode("utf-8")
    assert "## Mentioned in 1 docs" in text
    assert "- [notes.md](" in text


def test_the_rollup_carries_the_documents_and_the_urls(server, registry_with_data):
    """The rollup is the sum of what the app knows about the project."""
    st, body, _ = _get(server(), "/api/project?name=northwind")
    assert st == 200
    roll = json.loads(body)
    assert [d["title"] for d in roll["docs"]] == [None]
    assert [u["name"] for u in roll["urls"]] == ["northwind"]
    assert roll["all_urls_ok"] is False


def test_a_registry_with_an_empty_list_does_not_break_the_group(server, broken_registry):
    """The routes of the group answer, whatever the registry says.

    The lists of a project left empty in the file of the registry used to
    answer a 500 on every route of the group.
    """
    base = server()
    for path in ("/api/projects", "/api/project?name=northwind",
                 "/api/project_report?key=northwind"):
        st, _headers, text = _request(base, "GET", path)
        assert st == 200, f"{path} answered {st}: {text[:200]}"
        assert not _looks_like_a_server_error(text)
    st, body, _ = _get(base, "/api/project?name=northwind")
    assert json.loads(body)["project"]["aliases"] == []


# ── the sweep: no route of the group answers with a server error ──────────

# Every route of the group, with every method and with the bodies a request
# can carry: the good ones, the empty ones, the broken ones and the ones of a
# project that is not there. The answer of each of them is a status and never
# a traceback.
SWEEP = (
    ("list", "GET", "/api/projects", None),
    ("rollup", "GET", "/api/project?name=northwind", None),
    ("rollup without a name", "GET", "/api/project", None),
    ("rollup with an empty name", "GET", "/api/project?name=", None),
    ("rollup of a project that is not there", "GET", "/api/project?name=nothing-here", None),
    ("rollup with a broken name", "GET", "/api/project?name=%00", None),
    ("report", "GET", "/api/project_report?key=northwind", None),
    ("report without a key", "GET", "/api/project_report", None),
    ("report of a project that is not there", "GET", "/api/project_report?key=nothing-here", None),
    ("list post", "POST", "/api/projects", b'{"key": "northwind"}'),
    ("list post empty", "POST", "/api/projects", b"{}"),
    ("list post broken", "POST", "/api/projects", b"{not json"),
    ("list post list", "POST", "/api/projects", b"[1, 2]"),
    ("list post null", "POST", "/api/projects", b"null"),
    ("list post no body", "POST", "/api/projects", b""),
    ("list put", "PUT", "/api/projects", b'{"key": "northwind"}'),
    ("list patch", "PATCH", "/api/projects", b'{"key": "northwind"}'),
    ("list delete", "DELETE", "/api/projects", None),
    ("rollup post", "POST", "/api/project", b'{"name": "northwind"}'),
    ("rollup post empty", "POST", "/api/project", b"{}"),
    ("rollup post broken", "POST", "/api/project", b"{not json"),
    ("rollup put", "PUT", "/api/project", b'{"name": "northwind"}'),
    ("rollup patch", "PATCH", "/api/project", b'{"name": "northwind"}'),
    ("rollup delete", "DELETE", "/api/project?name=northwind", None),
    ("report post", "POST", "/api/project_report", b'{"key": "northwind"}'),
    ("report post empty", "POST", "/api/project_report", b"{}"),
    ("report post broken", "POST", "/api/project_report", b"{not json"),
    ("report patch", "PATCH", "/api/project_report", b'{"key": "northwind"}'),
    ("report delete", "DELETE", "/api/project_report?key=northwind", None),
)


@pytest.mark.parametrize("label,method,path,raw", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_route_of_the_group_answers_with_a_server_error(server, registry, label, method, path, raw):
    """Every route of the group answers with a status and never with the
    traceback of the server.

    A 500 in the group is invisible: the dashboard asks for the rollup of a
    project on every visit, and a card that cannot be drawn is a card the
    person stops trusting.
    """
    st, headers, text = _request(server(), method, path, raw=raw)
    assert st < 500, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert not _looks_like_a_server_error(text), f"{method} {path} ({label}) leaked a traceback"
    ctype = headers.get("Content-Type", "")
    if path.startswith("/api/project_report") and st == 200:
        # The report of a project is a document, not a JSON answer.
        assert "markdown" in ctype.lower(), ctype
    else:
        assert "json" in ctype.lower(), f"{method} {path} ({label}) answered {ctype}"
        assert json.loads(text) is not None

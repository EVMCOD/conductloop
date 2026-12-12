"""The projects group, out of the monolith (task #21).

One question: *what is the state of a project?* The list of the projects the
app knows about, the rollup of one of them (its documents, its repositories,
the health of its URLs) and that same rollup written as a Markdown report.

The group moved here with the same answers, the same status codes and the
same security: these are GETs, so they go through the same gate as before
(the machine itself needs nothing; anywhere else needs a session, and a page
from another origin may not read them either). Nothing here writes: the
registry of projects is a file on disk and the rollup only reads it.

Two rules the group keeps, whatever the request carries:

* no answer of the group carries the traceback of the server. The registry
  is a file the person writes by hand, and a list left empty in it (a
  ``null`` where a list of aliases or of repositories belongs) must not
  take the whole group down;
* every method answers in JSON, the writes included: the group does not
  write, so a write on its paths is a clean 404 and nothing else.
"""
from __future__ import annotations

import json
from datetime import datetime
from urllib.parse import parse_qs, urlparse

from . import projects, relpaths
from .routing import router


def _json(obj) -> str:
    # The same serialization server.py used for these answers (indent 2,
    # ensure_ascii=False): the dashboard reads them exactly as before.
    return json.dumps(obj, ensure_ascii=False, default=str, indent=2)


def _qs(handler) -> dict:
    return parse_qs(urlparse(handler.path).query)


def _err(handler, status: int, body: bytes) -> None:
    """The error answers of before the move, byte for byte."""
    handler._send(status, body, "application/json")


def _as_list(value) -> list:
    """A list of the registry, whatever the file says.

    The registry of the projects is a JSON file the person writes by hand:
    a ``null`` there is an empty list, and a single value is a list of one.
    """
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return [value]


def _registry() -> list:
    """The projects of the app, with the lists they need.

    The rollup reads the lists of a project (its aliases, its
    repositories, its URLs) without asking: one of them left empty in the
    file of the registry used to answer a 500 on every route of the group
    (``None`` is not a list of aliases). They are normalized here, before
    anything reads them, and the answer of the group does not depend on how
    the file was written.
    """
    for project in projects.PROJECTS:
        project.aliases = _as_list(project.aliases)
        project.repo_paths = _as_list(project.repo_paths)
        project.url_names = _as_list(project.url_names)
        project.obsidian_globs = _as_list(project.obsidian_globs)
    return projects.PROJECTS


@router.get("/api/projects")
def projects_summary(handler) -> None:
    """Every project the app knows about, one row each."""
    _registry()  # the lists of the projects, before the rollup reads them
    handler._send(200, _json(projects.all_projects_summary()).encode(), "application/json")


@router.get("/api/project")
def project_rollup(handler) -> None:
    """Everything known about one project: its documents, its repositories and
    the health of its URLs."""
    name = (_qs(handler).get("name") or [""])[0]
    if not name:
        _err(handler, 400, b'{"error":"missing name"}')
        return
    _registry()  # the lists of the projects, before the rollup reads them
    roll = projects.rollup(name)
    if not roll:
        _err(handler, 404, b'{"error":"not found"}')
        return
    handler._send(200, _json(roll).encode(), "application/json")


@router.get("/api/project_report")
def project_report(handler) -> None:
    """The rollup of one project, written as a Markdown status report."""
    key = (_qs(handler).get("key") or [""])[0]
    if not key:
        _err(handler, 400, b'{"error":"key required"}')
        return
    _registry()  # the lists of the projects, before the rollup reads them
    d = projects.rollup(key)
    if not d:
        _err(handler, 404, b'{"error":"not found"}')
        return
    p = d["project"]
    md = []
    md.append(f"# {p['name']} — Status report")
    md.append("")
    md.append(f"_Auto-generated {datetime.now().strftime('%Y-%m-%d %H:%M')}_")
    md.append("")
    md.append("## Phase")
    md.append("")
    md.append(f"**{p.get('is_parent') and 'Parent project' or 'Standalone project'}**")
    if p.get("children"):
        md.append("")
        md.append("Sub-products:")
        for c in p["children"]:
            md.append(f"- `{c}`")
    md.append("")
    md.append("## URLs")
    md.append("")
    if d["urls"]:
        ok = sum(1 for u in d["urls"] if u["ok"])
        md.append(f"**{ok}/{len(d['urls'])} up**")
        md.append("")
        for u in d["urls"]:
            icon = "🟢" if u["ok"] else "🔴"
            # A URL that never answered has no status code: the report says
            # so instead of printing the word "None" in the middle of it.
            status = u.get("status_code")
            md.append(f"- {icon} **{u['name']}** "
                      f"({status if status is not None else 'no answer'}) — {u['url']}")
    else:
        md.append("_no URLs configured_")
    md.append("")
    md.append("## Repositories")
    md.append("")
    if d["repos"]:
        for r in d["repos"]:
            md.append(f"- 📁 **{r['name']}** — `{r['path']}`")
    else:
        md.append("_no repos on disk_")
    md.append("")
    md.append(f"## Mentioned in {len(d['docs'])} docs")
    md.append("")
    for doc in d["docs"][:15]:
        # A document without a title is named after its file: the name of a
        # file is the same on every platform (a title made of
        # "C:\\Users\\ana\\architecture.md" is a path, not a title).
        path = doc.get("path") or ""
        md.append(f"- [{doc.get('title') or relpaths.name(path)}]({path})")
    md.append("")
    handler._send(200, ("\n".join(md)).encode("utf-8"), "text/markdown; charset=utf-8")


def _no_write(handler) -> None:
    """The group does not write: the registry is a file on disk.

    A write on the paths of the group is a 404, and it says so in JSON like
    every other answer of the group (a plain text would leave the caller
    guessing whether the write went through).
    """
    _err(handler, 404, b'{"error":"not found"}')


@router.post("/api/projects")
@router.put("/api/projects")
@router.patch("/api/projects")
@router.delete("/api/projects")
def projects_no_write(handler) -> None:
    """The list of the projects is read-only."""
    _no_write(handler)


@router.post("/api/project")
@router.put("/api/project")
@router.patch("/api/project")
@router.delete("/api/project")
def project_no_write(handler) -> None:
    """The rollup of a project is read-only."""
    _no_write(handler)


@router.post("/api/project_report")
@router.put("/api/project_report")
@router.patch("/api/project_report")
@router.delete("/api/project_report")
def project_report_no_write(handler) -> None:
    """The report of a project is read-only."""
    _no_write(handler)

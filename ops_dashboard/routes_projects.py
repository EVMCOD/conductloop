"""The projects group, out of the monolith (task #21).

One question: *what is the state of a project?* The list of the projects the
app knows about, the rollup of one of them (its documents, its repositories,
the health of its URLs) and that same rollup written as a Markdown report.

The group moved here with the same answers, the same status codes and the
same security: these are GETs, so they go through the same gate as before
(the machine itself needs nothing; anywhere else needs a session, and a page
from another origin may not read them either). Nothing here writes: the
registry of projects is a file on disk and the rollup only reads it.
"""
from __future__ import annotations

import json
from datetime import datetime
from urllib.parse import parse_qs, urlparse

from . import projects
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


@router.get("/api/projects")
def projects_summary(handler) -> None:
    """Every project the app knows about, one row each."""
    handler._send(200, _json(projects.all_projects_summary()).encode(), "application/json")


@router.get("/api/project")
def project_rollup(handler) -> None:
    """Everything known about one project: its documents, its repositories and
    the health of its URLs."""
    name = (_qs(handler).get("name") or [""])[0]
    if not name:
        _err(handler, 400, b'{"error":"missing name"}')
        return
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
            md.append(f"- {icon} **{u['name']}** ({u['status_code']}) — {u['url']}")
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
        md.append(f"- [{doc['title'] or doc['path'].split('/')[-1]}]({doc['path']})")
    md.append("")
    handler._send(200, ("\n".join(md)).encode("utf-8"), "text/markdown; charset=utf-8")

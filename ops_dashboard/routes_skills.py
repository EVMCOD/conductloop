"""The skills routes of the app. Two groups live here, and they are not the
same thing:

* ``/api/learning/skills*`` — the skills of the "Aprendizaje" page (PR L5).
  Local-only, like the rest of /api/learning. Nothing here fetches anything
  remote (D16).
* ``/api/skills*`` — the index API the dashboard drives: the list of the
  indexed skills and the lookup by key. It answered from server.py's if/elif
  chain until task #40, and it is **not** local-only: it keeps the gate of
  the server (a session from outside the machine, the origin guard for
  everybody), exactly as it had.
"""
from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse

from .routes_learning import _body, _err, _local_only, _qs, _send_json
from .routing import router
from .skills import catalog


def _reindex() -> dict:
    from .indexers import skills as skills_indexer
    return skills_indexer.run()


def _state() -> dict:
    return {
        "ok": True,
        "external_dirs_enabled": catalog.external_dirs_enabled(),
        "dirs": {"vault": str(catalog.vault_dir()), "agents_dir": str(catalog.agents_dir()),
                 "claude_dir": str(catalog.claude_dir())},
        "skills": catalog.list_indexed(),
        "trusted_repos": catalog.trusted_repos(),
    }


def _fail(handler, e: catalog.SkillError) -> None:
    _err(handler, e.status, e.code, e.message)


# The paths a person types are paths of the machine, and a path of the
# machine can be one that cannot be used: a home folder of a user that does
# not exist ("~nobody"), a folder that cannot be read, a symlink that cannot
# be resolved. Those are a 400 of the route, never a crash of the server.
# ``SkillError`` is a ``ValueError``: it is caught before this one, so the
# answer of the catalog keeps its own code and its own status.
_PATH_ERRORS = (OSError, RuntimeError, ValueError)


@router.get("/api/learning/skills")
@_local_only
def skills_list(handler) -> None:
    _send_json(handler, 200, _state())


@router.post("/api/learning/skills/reindex")
@_local_only
def skills_reindex(handler) -> None:
    if _body(handler) is None:
        return
    counters = _reindex()
    _send_json(handler, 200, {**_state(), "counters": counters})


@router.post("/api/learning/skills/settings")
@_local_only
def skills_settings(handler) -> None:
    """Body: {external_dirs: bool} — D2 opt-in for ~/.agents/skills + ~/.claude/skills."""
    data = _body(handler)
    if data is None:
        return
    v = data.get("external_dirs")
    if not isinstance(v, bool):
        _err(handler, 400, "bad_setting", "external_dirs must be true or false")
        return
    catalog.set_external_dirs_enabled(v)
    counters = _reindex()
    _send_json(handler, 200, {**_state(), "counters": counters})


@router.post("/api/learning/skills/enable")
@_local_only
def skills_enable(handler) -> None:
    data = _body(handler)
    if data is None:
        return
    key, enabled = data.get("key"), data.get("enabled")
    if not isinstance(key, str) or not isinstance(enabled, bool):
        _err(handler, 400, "bad_request", "key (string) and enabled (bool) are required")
        return
    try:
        catalog.set_enabled(key, enabled)
    except catalog.SkillError as e:
        _fail(handler, e)
        return
    _send_json(handler, 200, {"ok": True, "key": key, "enabled": enabled})


@router.post("/api/learning/skills/export")
@_local_only
def skills_export(handler) -> None:
    """D1: copy a <vault>/skills skill to ~/.agents/skills/<name> (never overwrites)."""
    data = _body(handler)
    if data is None:
        return
    key = data.get("key")
    if not isinstance(key, str):
        _err(handler, 400, "bad_request", "key is required")
        return
    try:
        dest = catalog.export_skill(key)
    except catalog.SkillError as e:
        _fail(handler, e)
        return
    except _PATH_ERRORS:
        _err(handler, 409, "export_failed", "the skill could not be copied out of the vault")
        return
    _send_json(handler, 200, {"ok": True, "path": str(dest)})


@router.post("/api/learning/skills/trust")
@_local_only
def skills_trust(handler) -> None:
    """Body: {repo_path, trusted: bool} — D13, project skills per repo."""
    data = _body(handler)
    if data is None:
        return
    trusted = data.get("trusted")
    if not isinstance(trusted, bool):
        _err(handler, 400, "bad_request", "trusted must be true or false")
        return
    try:
        path = catalog.set_repo_trust(data.get("repo_path"), trusted)
    except catalog.SkillError as e:
        _fail(handler, e)
        return
    except _PATH_ERRORS:
        _err(handler, 400, "bad_repo", "repo_path is not a path of this machine")
        return
    _send_json(handler, 200, {"ok": True, "repo_path": path, "trusted": trusted,
                              "trusted_repos": catalog.trusted_repos()})


@router.get("/api/learning/skills/project")
@_local_only
def skills_project(handler) -> None:
    repo = (parse_qs(urlparse(handler.path).query).get("repo") or [""])[0]
    if not repo:
        _err(handler, 400, "bad_repo", "repo is required")
        return
    try:
        trusted = catalog.is_trusted(repo)
        recs = catalog.project_skills(repo)
    except catalog.SkillError as e:
        _fail(handler, e)
        return
    except _PATH_ERRORS:
        _err(handler, 400, "bad_repo", "repo is not a path of this machine")
        return
    _send_json(handler, 200, {"ok": True, "repo": repo, "trusted": trusted, "skills": [
        {"key": r.key, "description": r.description, "path": r.path, "loadable": r.loadable,
         "diagnostics": r.diag_dicts()} for r in recs]})

@router.post("/api/learning/skills/import")
@_local_only
def skills_import(handler) -> None:
    """Body: {path: absolute folder}. Validate and copy a local agentskills.io
    skill folder into the vault. Helper files are copied as-is and are never
    run. Import by URL is not implemented here (step 2)."""
    data = _body(handler)
    if data is None:
        return
    path = data.get("path")
    from .skills.import_folder import import_from_folder
    try:
        result = import_from_folder(path)
    except catalog.SkillError as e:
        _fail(handler, e)
        return
    except _PATH_ERRORS:
        _err(handler, 400, "bad_path", "the folder of the skill cannot be read")
        return
    counters = _reindex()
    _send_json(handler, 200, {**_state(), **result, "counters": counters})


# ── the skills index API (/api/skills*) ────────────────────────────────────
# These two paths answered from server.py's if/elif chain until task #40.
# They are NOT local-only: they keep the gate of the server (a session from
# outside the machine, the origin guard for everybody), exactly as they had.
# Nothing about them is tightened here.
#
# The answers are the ones of the old chain, byte for byte: the indented JSON
# of ``_json`` (not the compact one of the /api/learning group) and the plain
# "application/json" type.


def _json(obj) -> str:
    """The JSON of the old chain: indented, and never a surprise."""
    return json.dumps(obj, ensure_ascii=False, default=str, indent=2)


@router.get("/api/skills")
def skills_index_list(handler) -> None:
    """GET /api/skills — the indexed skills and the summary of the index.

    Query: ``category``, ``subcategory`` and ``q`` (a search over the name,
    the description and the key). The old chain took the first value of each
    one and ignored the rest, and so does this.

    The answer carries the skills of the Skill Workshop too (``skills``:
    the custom ones and the built-in ones, with their state), because that
    is where a person goes to write a skill (task #271).
    """
    from .indexers import skills as skills_idx
    from .skills import workshop
    qs = _qs(handler)
    rows = skills_idx.list_skills(
        category=qs.get("category", [None])[0],
        subcategory=qs.get("subcategory", [None])[0],
        query=qs.get("q", [None])[0],
    )
    try:
        workshop_skills = workshop.list_skills()
    except Exception:
        # The storage of the workshop is not answering: the index still is,
        # and the page shows no skill rather than a 500 of the whole page.
        workshop_skills = []
    handler._send(200, _json({"ok": True, "rows": rows, "summary": skills_idx.skills_summary(),
                              "skills": workshop_skills}).encode(),
                  "application/json")


@router.get("/api/skills/by/<rest...>")
def skills_index_by(handler, rest: str) -> None:
    """GET /api/skills/by/<key> — the skills whose name, description or key
    contains the key.

    The tail of the path is the key, slashes included: the old chain took
    everything after "/api/skills/by/" and searched for it, and so does this.
    """
    from .indexers import skills as skills_idx
    key = rest
    rows = skills_idx.list_skills(query=key)
    handler._send(200, _json({"rows": rows, "key": key}).encode(), "application/json")

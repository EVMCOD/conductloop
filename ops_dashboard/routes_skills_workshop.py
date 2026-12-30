"""The Skill Workshop over the wire (task #271), the Skill Doctor (task #280)
and the portable skill (task #293).

Six routes, and they are the ones of the OpenClaw 2.0 Skill Workshop:

* ``POST   /api/skills``             — a new custom skill
* ``PATCH  /api/skills/<skill_id>``  — change a skill (its text or its state)
* ``DELETE /api/skills/<skill_id>``  — delete a custom skill
* ``GET    /api/skills/doctor``      — the Skill Doctor: the token budget and
  the health of the skills of the workshop (the idea of Claude Code's
  ``/skill-doctor``)
* ``GET    /api/skills/<skill_id>/export`` — a skill as a standard
  ``SKILL.md`` (the shape Claude Code, OpenClaw 2.0, Hermes and Antigravity
  all read), with ``?raw=1`` as the file itself
* ``POST   /api/skills/import``      — a ``SKILL.md`` (a file or a text that
  was pasted) as a new skill of the workshop

The list itself (``GET /api/skills``) answers with the rows of the index
*and* with the skills of the workshop: it lives in ``routes_skills.py``,
next to the index API it grew out of.

Every answer of these routes is JSON and every refusal is a status of its
own:

* a body that is not JSON, a body that is not an object, a field that is
  missing, empty or of the wrong type: **400** (``bad_request``);
* a skill that is not there: **404** (``not_found``);
* a built-in skill that is being edited or deleted: **409** (``built_in``);
* a ``warn_tokens`` of the doctor that is not a positive number:
  **400** (``bad_warn_tokens``).

Never a 500: a body that a person (or a script) wrote wrong is a mistake
of the caller, and the app says so in a clean JSON answer.

The doctor, the export and the import are **local only**, like the rest of
the private data of the app: the skills of the owner are his, and they do
not have to travel to another machine. A remote request gets 403
``{"ok": false, "error": "local_only"}``.
"""
from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

from .routes_learning import _body, _err, _qs, _send_json
from .routing import router
from .skills import workshop

# The fields of a skill that the workshop owns.
FIELDS = ("name", "description", "instructions", "enabled")

# The most a caller can ask the doctor to warn about: a budget of a
# hundred million tokens is not a budget, it is a number nobody wrote on
# purpose.
MAX_WARN_TOKENS = 1_000_000


def _local_only(fn: Callable) -> Callable:
    """The door of the doctor: only this machine reads the skills."""

    @functools.wraps(fn)
    def wrapper(handler, **kwargs) -> None:
        if not handler._is_local():
            _err(handler, 403, "local_only", "the skill doctor is only available on this Mac")
            return
        fn(handler, **kwargs)

    return wrapper


def _warn_tokens(qs: dict) -> tuple[int | None, str]:
    """The budget the doctor warns about, checked.

    A budget that is not there is not a mistake: the default one is used.
    A budget that is there and is not a number, or that is zero or
    negative, is a mistake of the caller, and the route says so with a
    clean 400.
    """
    if "warn_tokens" not in qs:
        return workshop.DEFAULT_WARN_TOKENS, ""
    raw = str((qs.get("warn_tokens") or [""])[0]).strip()
    if not raw.isdigit():
        return None, "warn_tokens must be a positive number"
    value = int(raw)
    if value <= 0:
        return None, "warn_tokens must be greater than zero"
    return min(value, MAX_WARN_TOKENS), ""


def _answer_other_methods(path: str, gate: Callable,
                          methods: tuple[str, ...] = ("POST", "PUT", "PATCH", "DELETE")) -> None:
    """The methods a path does not have, with a JSON answer.

    It is the same idea as ``_answer_every_method`` (of
    ``routes_learning``), but it leaves the GET alone: the doctor has a
    GET, and the registry answers with the first route that matches.

    It is registered *before* the routes of the skill, because
    ``PATCH /api/skills/<skill_id>`` would otherwise catch the doctor as
    if it were the id of a skill.
    """
    for method in methods:
        def handler(h, _method: str = method, _path: str = path, **_kwargs) -> None:
            _err(h, 404, "not_found", f"{_method} {_path} is not an endpoint")
        handler.__name__ = ("no_" + method.lower() + "_"
                            + path.replace("/", "_").replace("<", "").replace(">", ""))
        router.add(method, path, gate(handler))


def _changes(data: dict[str, Any]) -> dict[str, Any]:
    """The fields of the body the workshop understands.

    The keys nobody knows are ignored (a client of a newer version may
    send them), but a body with none of them is a 400 of the route.
    """
    return {key: value for key, value in data.items() if key in FIELDS}


# The methods the doctor does not have answer 404 with a JSON body, and
# they are registered before the routes of the skill: the registry answers
# with the first route that matches, and ``PATCH /api/skills/<skill_id>``
# would otherwise catch "doctor" as if it were the id of a skill.
_answer_other_methods("/api/skills/doctor", _local_only)

# The same for the import: the methods it does not have answer 404 with a
# JSON body, and they are registered before the routes of the skill (the
# POST of the import is registered below, and it is left alone here).
_answer_other_methods("/api/skills/import", _local_only, ("GET", "PUT", "PATCH", "DELETE"))


@router.post("/api/skills")
def skills_workshop_create(handler: Any) -> None:
    """POST /api/skills — a new custom skill.

    Body: ``{"name": "...", "description": "...", "instructions": "..."}``.
    The name is the only field that is required; the description and the
    instructions may be empty. The skill starts switched on.
    """
    data = _body(handler)
    if data is None:
        return
    enabled = data.get("enabled")
    if enabled is None:
        enabled = True
    try:
        skill = workshop.create_skill(
            name=data.get("name"),
            description=data.get("description", ""),
            instructions=data.get("instructions", ""),
            enabled=enabled,
        )
    except workshop.WorkshopError as e:
        _err(handler, e.status, e.code, e.message)
        return
    _send_json(handler, 201, {"ok": True, "skill": skill})


@router.patch("/api/skills/<skill_id>")
def skills_workshop_update(handler: Any, skill_id: str) -> None:
    """PATCH /api/skills/<skill_id> — change a skill.

    Body: any of ``name``, ``description``, ``instructions`` and
    ``enabled``. The id of a skill is its number (``12``) or its slug
    (``deploy-checklist``). A built-in skill can only be switched on and
    off: its text lives in the package, so editing it is a 409.
    """
    data = _body(handler)
    if data is None:
        return
    try:
        # The body is checked before the skill is looked up: a body that is
        # wrong is wrong whatever the id of the skill is.
        changes = workshop.validate_changes(_changes(data))
        skill = workshop.update_skill(skill_id, changes)
    except workshop.WorkshopError as e:
        _err(handler, e.status, e.code, e.message)
        return
    _send_json(handler, 200, {"ok": True, "skill": skill})


@router.delete("/api/skills/<skill_id>")
def skills_workshop_delete(handler: Any, skill_id: str) -> None:
    """DELETE /api/skills/<skill_id> — delete a custom skill.

    A built-in skill is refused with a 409: it ships with the app and the
    workshop does not own it.
    """
    try:
        skill = workshop.delete_skill(skill_id)
    except workshop.WorkshopError as e:
        _err(handler, e.status, e.code, e.message)
        return
    _send_json(handler, 200, {"ok": True, "deleted": skill["id"], "skill": skill})


@router.get("/api/skills/doctor")
@_local_only
def skills_doctor(handler: Any) -> None:
    """GET /api/skills/doctor — the Skill Doctor of the workshop.

    The answer is the budget of the skills and what is wrong with them:

    * ``total_skills`` — how many skills there are (the ones that are on
      and the ones that are off, the built-in ones and the custom ones);
    * ``enabled_skills`` / ``enabled_tokens`` — how many of them are on
      and what they cost;
    * ``total_tokens`` — what all of them would cost;
    * ``warn_tokens`` — the budget that was used;
    * ``warning_count`` / ``warnings`` — the skills with something wrong
      with them;
    * ``skills`` — every skill with its estimate and its issues, the
      heaviest first.

    ``?warn_tokens=`` says the budget (1500 by default). A budget that is
    not a number, or that is zero or negative, is a clean 400
    (``bad_warn_tokens``): never a 500 of the server.
    """
    warn_tokens, error = _warn_tokens(_qs(handler))
    if error or warn_tokens is None:
        _err(handler, 400, "bad_warn_tokens", error or "warn_tokens must be a number")
        return
    try:
        report = workshop.diagnose_skills(warn_tokens=warn_tokens)
    except Exception:
        # The doctor is a convenience: a storage that is not answering is
        # an empty report, never a 500 of the server.
        report = {
            "total_skills": 0,
            "enabled_skills": 0,
            "enabled_tokens": 0,
            "total_tokens": 0,
            "warn_tokens": warn_tokens,
            "warning_count": 0,
            "warnings": [],
            "skills": [],
        }
    _send_json(handler, 200, {"ok": True, **report})


@router.get("/api/skills/<skill_id>/export")
@_local_only
def skills_export_markdown(handler: Any, skill_id: str) -> None:
    """GET /api/skills/<skill_id>/export — a skill as a standard SKILL.md.

    The answer is JSON: the skill, the name of the file it is written to
    (``<slug>-SKILL.md``) and the text of the file itself::

        {"ok": true, "filename": "deploy-checklist-SKILL.md",
         "markdown": "---\\nname: ...\\n---\\n\\n...", "skill": {...}}

    With ``?raw=1`` the answer is the file itself: ``text/markdown`` with
    a ``Content-Disposition`` that says its name, so a browser (or a
    ``curl``) can save it as it is.

    A custom skill (its number or its slug) and a built-in one (its
    ``builtin-...`` id) are both written. A skill that is not there is a
    clean 404, and a request from another machine is a 403
    (``local_only``): the skills of the owner do not travel.
    """
    try:
        out = workshop.export_skill_markdown(skill_id)
    except workshop.WorkshopError as e:
        _err(handler, e.status, e.code, e.message)
        return
    filename = str(out.get("filename") or "SKILL.md")
    markdown = str(out.get("markdown") or "")
    if (_qs(handler).get("raw") or [""])[0].strip() == "1":
        handler._send(200, markdown.encode("utf-8"), "text/markdown; charset=utf-8",
                      {"Content-Disposition": 'attachment; filename="' + filename + '"'})
        return
    _send_json(handler, 200, {"ok": True, "filename": filename,
                              "markdown": markdown, "skill": out.get("skill")})


@router.post("/api/skills/import")
@_local_only
def skills_import_markdown(handler: Any) -> None:
    """POST /api/skills/import — a SKILL.md as a new skill of the workshop.

    Body: ``{"markdown": "---\\nname: ...\\n---\\n\\n...", "enabled": true}``.
    The text is the file that was chosen (or the text that was pasted),
    and the skill it describes is created: it starts switched on, unless
    the body says ``"enabled": false``.

    The file is read by hand: a ``name:`` and an optional
    ``description:`` in the frontmatter, and the body as the
    instructions. A file that is not a skill is a clean 400
    (``bad_request``), never a 500 of the server.
    """
    data = _body(handler)
    if data is None:
        return
    markdown = data.get("markdown")
    if not isinstance(markdown, str):
        _err(handler, 400, "bad_request", "the markdown must be text")
        return
    enabled = data.get("enabled")
    if enabled is None:
        enabled = True
    try:
        result = workshop.import_skill_markdown(markdown, enabled=enabled)
    except workshop.WorkshopError as e:
        _err(handler, e.status, e.code, e.message)
        return
    skill = result.get("skill") if isinstance(result.get("skill"), dict) else result
    _send_json(handler, 201, {"ok": True, "skill": skill})

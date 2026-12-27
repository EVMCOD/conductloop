"""The Skill Workshop over the wire (task #271).

Three routes, and they are the ones of the OpenClaw 2.0 Skill Workshop:

* ``POST   /api/skills``             — a new custom skill
* ``PATCH  /api/skills/<skill_id>``  — change a skill (its text or its state)
* ``DELETE /api/skills/<skill_id>``  — delete a custom skill

The list itself (``GET /api/skills``) answers with the rows of the index
*and* with the skills of the workshop: it lives in ``routes_skills.py``,
next to the index API it grew out of.

Every answer of these routes is JSON and every refusal is a status of its
own:

* a body that is not JSON, a body that is not an object, a field that is
  missing, empty or of the wrong type: **400** (``bad_request``);
* a skill that is not there: **404** (``not_found``);
* a built-in skill that is being edited or deleted: **409** (``built_in``).

Never a 500: a body that a person (or a script) wrote wrong is a mistake
of the caller, and the app says so in a clean JSON answer.
"""
from __future__ import annotations

from typing import Any

from .routes_learning import _body, _err, _send_json
from .routing import router
from .skills import workshop

# The fields of a skill that the workshop owns.
FIELDS = ("name", "description", "instructions", "enabled")


def _changes(data: dict[str, Any]) -> dict[str, Any]:
    """The fields of the body the workshop understands.

    The keys nobody knows are ignored (a client of a newer version may
    send them), but a body with none of them is a 400 of the route.
    """
    return {key: value for key, value in data.items() if key in FIELDS}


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

"""The unified global search (task #278): one question, one answer, five lists.

``GET /api/search?q=…&limit=…`` looks for a word in the five things a
person wants to reach when they do not remember where they put them:

* **chats** — the conversations of the team chat (``team_chat.search_threads``);
* **skills** — the skills of the workshop, the built-in ones and the custom
  ones (``skills.workshop.list_skills``);
* **taskflows** — the 1-click playbooks of ``/workflows`` (``taskflows``);
* **connectors** — the apps of the catalogue, the ones that are registered
  (``connector_registry``);
* **documents** — what the brain has indexed: the notes of the vault and
  the pages the connectors have synced (``brain_documents``, task #289).

The answer is always the same shape, so the caller never has to guess::

    ok=true, query=…, total=12,
    groups = chats + skills + taskflows + connectors + documents

Every item of a group carries the same five things: ``id``, ``title``,
``subtitle``, ``url`` and ``kind``. The ⌘K palette draws them as they are
and follows the ``url`` when the person picks one.

**Zero-500.** This route is a convenience, and a convenience never takes
the server down:

* a word that is empty (or not there) is not a mistake: it is a search
  with nothing to look for, and it answers 200 with the five empty lists;
* a ``limit`` that is not a number, or that is zero or negative, is a
  mistake of the caller: it is a clean 400, never a crash;
* a source that breaks (a database that is not there, a pack that cannot
  be read) degrades to an empty list of its group: the other four groups
  still answer, and the person still finds what they were looking for;
* a failure nobody expected is a clean 503, never a 500 of the server.

The route is **local only**, like the rest of the private data of the app:
the conversations, the skills and the notes of the owner do not travel to
another machine. A remote request gets 403 with the code ``local_only``.
"""
from __future__ import annotations

import functools
import logging
from collections.abc import Callable
from urllib.parse import quote

from .routes_learning import _err, _qs, _send_json
from .routing import router

log = logging.getLogger(__name__)

# The five lists of the answer, in the order they are drawn.
GROUPS = ("chats", "skills", "taskflows", "connectors", "documents")

# How many results of each group come back when the caller does not say.
DEFAULT_LIMIT = 8
# The most a caller can ask for. A limit above it is a limit, not an error.
MAX_LIMIT = 50
# The longest word the search accepts. Past that it is not a word any more.
MAX_QUERY = 200


def _local_only(fn: Callable) -> Callable:
    """The door of the route: only this machine searches the private data."""

    @functools.wraps(fn)
    def wrapper(handler, **kwargs) -> None:
        if not handler._is_local():
            _err(handler, 403, "local_only", "the search is only available on this Mac")
            return
        fn(handler, **kwargs)

    return wrapper


def _matches(query: str, haystack: str) -> bool:
    """Whether the word is in the text, without regard to the case.

    Two ways of saying yes, because the person types what they remember:
    the whole word in the text ("deploy" in "deploy the app"), or every
    word of it in the text ("deploy app" in "how to deploy the app").
    """
    text = str(haystack or "").lower()
    word = str(query or "").lower().strip()
    if not word:
        return False
    if word in text:
        return True
    return all(part in text for part in word.split())


def _limit_of(qs: dict) -> tuple[int | None, str]:
    """The number of results of each group, checked.

    A limit that is not there is not a mistake: the default one is used.
    A limit that is there and is not a number, or that is zero or negative,
    is a mistake of the caller, and the route says so with a clean 400.
    """
    raw = (qs.get("limit") or [""])[0]
    if str(raw).strip() == "":
        return DEFAULT_LIMIT, ""
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return None, "limit must be a number"
    if value <= 0:
        return None, "limit must be greater than zero"
    return min(value, MAX_LIMIT), ""


# ── the four sources ───────────────────────────────────────────────────────

def _chats(query: str, limit: int) -> list[dict]:
    """The conversations that say the word."""
    try:
        from . import team_chat

        rows = team_chat.search_threads(query, limit=limit) or []
    except Exception:
        # The search is a convenience: a database that is not there is an
        # empty list of chats, not a crash of the server.
        log.warning("the chats could not be searched", exc_info=True)
        return []
    out: list[dict] = []
    for row in rows:
        raw_id = row.get("thread_id")
        if raw_id is None:
            continue
        try:
            thread_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        title = str(row.get("title") or "").strip()
        snippet = str(row.get("snippet") or "").strip()
        project = str(row.get("project_name") or "").strip()
        out.append({
            "id": thread_id,
            "title": title or f"Chat {thread_id}",
            "subtitle": snippet or project,
            "url": f"/chat?thread={thread_id}",
            "kind": "chat",
        })
    return out[:limit]


def _skills(query: str, limit: int) -> list[dict]:
    """The skills of the workshop whose name, slug or description says it."""
    try:
        from .skills import workshop

        rows = workshop.list_skills() or []
    except Exception:
        log.warning("the skills could not be read", exc_info=True)
        return []
    out: list[dict] = []
    for skill in rows:
        if not isinstance(skill, dict):
            continue
        name = str(skill.get("name") or "").strip()
        slug = str(skill.get("slug") or "").strip()
        description = str(skill.get("description") or "").strip()
        if not _matches(query, " ".join((name, slug, description))):
            continue
        skill_id = str(skill.get("id") or slug or name)
        if not skill_id:
            continue
        out.append({
            "id": skill_id,
            "title": name or skill_id,
            "subtitle": description,
            "url": "/workflows?skill=" + quote(skill_id, safe=""),
            "kind": "skill",
        })
    return out[:limit]


def _taskflows(query: str, limit: int) -> list[dict]:
    """The 1-click playbooks whose name, id or description says the word."""
    try:
        from . import taskflows
        from .i18n import current_locale

        rows = taskflows.list_taskflows() or []
        locale = current_locale()
    except Exception:
        log.warning("the taskflows could not be read", exc_info=True)
        return []
    out: list[dict] = []
    for template in rows:
        template_id = str(getattr(template, "id", "") or "").strip()
        if not template_id:
            continue
        names = " ".join(str(getattr(template, name, "") or "") for name in (
            "name_en", "name_es", "description_en", "description_es", "category"))
        if not _matches(query, template_id + " " + names):
            continue
        try:
            title = template.name(locale)
            description = template.description(locale)
        except Exception:
            title = str(getattr(template, "name_en", "") or template_id)
            description = str(getattr(template, "description_en", "") or "")
        out.append({
            "id": template_id,
            "title": title or template_id,
            "subtitle": description,
            "url": "/workflows?taskflow=" + quote(template_id, safe=""),
            "kind": "taskflow",
        })
    return out[:limit]


def _connectors(query: str, limit: int) -> list[dict]:
    """The apps of the catalogue whose name, slug or description says it."""
    try:
        from . import connector_registry

        specs = connector_registry.all_specs() or []
    except Exception:
        log.warning("the connectors could not be read", exc_info=True)
        return []
    out: list[dict] = []
    for spec in specs:
        spec_id = str(getattr(spec, "id", "") or "").strip()
        name = str(getattr(spec, "name", "") or "").strip()
        description = str(getattr(spec, "description", "") or "").strip()
        description_es = str(getattr(spec, "description_es", "") or "").strip()
        category = str(getattr(spec, "category", "") or "").strip()
        if not _matches(query, " ".join((spec_id, name, description,
                                         description_es, category))):
            continue
        if not spec_id:
            continue
        out.append({
            "id": spec_id,
            "title": name or spec_id,
            "subtitle": description or description_es,
            "url": "/connectors?connector=" + quote(spec_id, safe=""),
            "kind": "connector",
        })
    return out[:limit]


def _documents(query: str, limit: int) -> list[dict]:
    """The documents of the brain that say the word (task #289).

    Every note of the vault and every page the connectors have synced live
    in the same table, so one read finds them all. The answer of the
    palette opens the note of the app (``/note/<id>``): the person stays
    inside the dashboard and reads the document where it was indexed.
    """
    try:
        from . import brain_documents

        answer = brain_documents.search(query=query, limit=limit)
    except Exception:
        # The search is a convenience: an index that cannot be read is an
        # empty list of documents, not a crash of the server.
        log.warning("the documents could not be searched", exc_info=True)
        return []
    out: list[dict] = []
    for document in (answer or {}).get("documents") or []:
        if not isinstance(document, dict):
            continue
        raw_id = document.get("id")
        if raw_id is None:
            continue
        try:
            doc_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        title = str(document.get("title") or "").strip()
        source = str(document.get("source") or "").strip()
        snippet = str(document.get("snippet") or "").strip()
        subtitle = f"{source} · {snippet}" if source else snippet
        subtitle = subtitle[:200]
        out.append({
            "id": str(doc_id),
            "title": title or f"Document {doc_id}",
            "subtitle": subtitle,
            "url": f"/note/{doc_id}",
            "kind": "document",
        })
    return out[:limit]


# ── the route ──────────────────────────────────────────────────────────────

@router.get("/api/search")
@_local_only
def global_search(handler) -> None:
    """GET /api/search — the one search of the whole app.

    ``?q=`` is the word and ``?limit=`` how many results of each group
    come back (from 1 to 50, eight by default).

    * An empty or missing word is not an error: it answers 200 with the
      five empty lists and an empty query.
    * A ``limit`` that is not a number, or that is zero or negative, is a
      clean 400 with the code ``bad_limit``.
    * A source that breaks degrades to an empty list: the answer is
      always 200 with the five groups in it.
    """
    qs = _qs(handler)
    limit, error = _limit_of(qs)
    if error or limit is None:
        _err(handler, 400, "bad_limit", error or "limit must be a number")
        return
    raw_query = (qs.get("q") or [""])[0]
    query = str(raw_query or "").strip()[:MAX_QUERY]
    groups: dict[str, list[dict]] = {name: [] for name in GROUPS}
    if not query:
        _send_json(handler, 200, dict(ok=True, query="", total=0, groups=groups))
        return
    groups["chats"] = _chats(query, limit)
    groups["skills"] = _skills(query, limit)
    groups["taskflows"] = _taskflows(query, limit)
    groups["connectors"] = _connectors(query, limit)
    groups["documents"] = _documents(query, limit)
    total = sum(len(items) for items in groups.values())
    _send_json(handler, 200, dict(ok=True, query=query, total=total, groups=groups))


@router.post("/api/search")
@router.put("/api/search")
@router.patch("/api/search")
@router.delete("/api/search")
def search_no_write(handler) -> None:
    """The search only reads: a write on it is a clean 404 in JSON."""
    _err(handler, 404, "not_found", "the search only reads")


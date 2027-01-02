"""The tools of the agents do what their schemas say.

A rehearsal of a goal task with a real model (2027-01-02) found three places
where a tool and its schema disagreed:

* ``list_url_health`` with a project read ``Project.urls``, which does not
  exist: it crashed on every call;
* ``write_artifact`` refuses to write without ``confirm: true`` and never
  offered it, so the agent learnt of it from the refusal, and an agent that
  wrote its whole deliverable in its last round lost it;
* the table of known arguments did not know what the schemas offer
  (``markdown``, ``project``, ``source``), so a model that followed a schema
  was warned for it.

The business of the fixture is fictional on purpose (``acme``).
"""
from __future__ import annotations

from ops_dashboard import projects as projects_mod
from ops_dashboard import tools
from ops_dashboard.indexers import live_urls
from ops_dashboard.projects import Project


def test_the_urls_of_one_business_are_read_by_their_names(monkeypatch):
    monkeypatch.setattr(projects_mod, "PROJECTS", [
        Project(key="acme", name="Acme", aliases=[], url_names=["acme-web"]),
    ])
    monkeypatch.setattr(live_urls, "latest", lambda: [
        {"name": "acme-web", "ok": 1, "status": 200},
        {"name": "other-site", "ok": 0, "status": 500},
    ])
    out = tools.call("list_url_health", {"project": "acme"})
    assert out == {"ok": True, "result": [{"name": "acme-web", "ok": 1, "status": 200}]}
    assert len(tools.call("list_url_health", {})["result"]) == 2


def test_every_argument_a_schema_offers_is_a_known_argument():
    for spec in tools.TOOLS:
        offered = set(spec["input_schema"].get("properties") or {})
        known = tools._KNOWN_ARGS.get(spec["name"])
        assert known is not None, spec["name"]
        assert offered <= known, (spec["name"], sorted(offered - known))


def test_the_write_tools_that_need_confirm_offer_it():
    specs = {t["name"]: t for t in tools.TOOLS}
    for name in ("write_artifact", "create_todo"):
        confirm = specs[name]["input_schema"]["properties"].get("confirm")
        assert confirm and confirm["type"] == "boolean", name
        refusal = tools.call(name, {"project": "acme", "title": "t", "markdown": "m", "text": "t"})
        assert refusal["ok"] is False and "confirm" in refusal["error"]

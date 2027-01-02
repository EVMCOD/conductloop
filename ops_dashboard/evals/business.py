"""Offline evals for the BUSINESS EXAM, step 1: the numbers of a business
reach the Boardroom.

The exam asks, week after week, whether the product can run a business: does
its traffic reach the Boardroom, does its money reach it, is a business nobody
runs still visible? This first step measures only the numbers of a business —
the traffic and the money — and not what the Boardroom does with them.

What runs here is the REAL code, not a mock of it:

* the real registry of projects (``projects.PROJECTS``), so the Boardroom and
  the anomaly detector talk about the business of the case and not about the
  projects of the developer;
* the real GA4 registry and its daily metrics (``db_ga.add_ga_site``,
  ``db_ga.upsert_ga_metrics_daily``);
* the real revenue sources and events (``db_revenue.add_revenue_source``,
  ``db_revenue.insert_revenue_event``);
* the real anomaly detector (``indexers.anomalies.detect_recent_anomalies``);
* the real revenue summary of the week (``db_revenue.revenue_summary``);
* the real portfolio of the Boardroom (``boardroom.portfolio``);
* the real trust of the owner (``action_trust``) and the real path of an
  agent's write (``connector_tools.call`` under ``acting_as``, then
  ``connector_actions``), with a connector of the case that never leaves the
  machine.

The business of the case is fictional ("Acme Shop", key ``acme``) and it lives
in the throwaway database of the case: the runner gives every case its own
SQLite file (``case_env``), the same isolation the path of the owner uses, so
nothing here ever touches the database of the developer. There is no model, no
network and no key: the provider is accepted and ignored.

The numbers of the case are read back with the code of the product and put in
``Outcome.business``: the anomalies the detector found for the business, the
money of the last seven days, and the row of the business in the portfolio of
the Boardroom. A read that raises does not crash the case: its error goes to
``Outcome.business["errors"]`` and the checks of the case fail.
"""
from __future__ import annotations

import datetime as dt
import tempfile
import time
from pathlib import Path
from typing import Any

from . import checks as _checks

# The business of the case: fictional, and the only one in the registry.
PROJECT_KEY = "acme"
PROJECT_NAME = "Acme Shop"
PROPERTY_ID = "properties/000"

# The window of money the Boardroom is asked about: the last seven days.
WEEK_DAYS = 7

# The fields of an anomaly that say what it is about.
_TITLE_KEYS = ("title", "label", "message")

# The connector of the trust cases: the mail of the shop, fictional. Its only
# write returns what it would send; nothing leaves the machine.
TRUST_CONNECTOR = "acmemail"
TRUST_ACTION = "send_offer"
TRUST_ROLES = ("writer", "researcher")


def _business_fixtures(case: Any) -> dict:
    """The fixtures of the business of the case.

    They live in ``params.fixtures.business`` (the week of the business is
    its own thing, not a fixture of the vault), and the ones of
    ``fixtures.business`` are read too, so a case can put them where it reads
    better.
    """
    params = getattr(case, "params", None) or {}
    fx = (params.get("fixtures") or {}).get("business")
    if not fx:
        fx = (getattr(case, "fixtures", None) or {}).get("business")
    return dict(fx or {})


def _days(count: int) -> list[dt.date]:
    """The days of the week of the business, oldest first.

    The last one is YESTERDAY in UTC: a day of the business that has just
    ended, the day the traffic and the money of the shop belong to.
    """
    today = dt.datetime.now(dt.UTC).date()
    return [today - dt.timedelta(days=count - i) for i in range(count)]


def _isolate_db(patches: Any) -> None:
    """The throwaway database of the case, never the database of the developer.

    The runner already gives every case its own SQLite file; this is the
    belt for the case that calls this module outside the runner.
    """
    from .. import db

    default = Path(db._DB_DIR) / "ops.db"
    try:
        same = Path(db.DB_PATH).resolve() == default.resolve()
    except OSError:                                   # pragma: no cover - unreadable path
        same = False
    if not same:
        return
    tmp = Path(tempfile.mkdtemp(prefix="cl-eval-business-")) / "ops.db"
    patches.setattr(db, "DB_PATH", tmp)
    patches.setenv("CONDUCTLOOP_DB_PATH", str(tmp))
    db.init_db()


def run_business_week(suite: Any, case: Any, provider: Any, patches: Any) -> Any:
    """The week of a business: seed its numbers, read them back, and give the
    checks the state of the Boardroom.

    ``provider`` is accepted and ignored: the exam has no model, no network
    and no key.
    """
    from .. import boardroom, brain, business_goals, db, db_ga, db_revenue, projects
    from ..indexers import anomalies

    fx = _business_fixtures(case)
    ga_users = [int(v) for v in (fx.get("ga_users") or [])]
    revenue_cents = [int(v) for v in (fx.get("revenue_cents") or [])]
    wants_ceo = bool(fx.get("ceo"))
    idle_days = fx.get("ceo_idle_days")
    goals = [g for g in (fx.get("goals") or []) if isinstance(g, dict)]
    wants_plan = bool(fx.get("plan"))
    finish_work = bool(fx.get("finish_work"))
    finish_as = str(fx.get("finish_as") or "done")
    wants_beat = bool(fx.get("beat"))
    numbers_days = fx.get("numbers")
    run_ticks = int(fx.get("runs") or 0)
    wants_briefing = bool(fx.get("briefing"))
    revenue_after = [int(v) for v in (fx.get("revenue_after_cents") or [])]
    trust = fx.get("trust") if isinstance(fx.get("trust"), dict) else None

    # The words of the anomalies are in the language of the person: the
    # machine that runs the case must not decide what the Boardroom says.
    patches.setattr(brain, "_load_config", lambda: {})

    # The registry of the business: only Acme, in the database of the case.
    _isolate_db(patches)
    patches.setattr(projects, "PROJECTS", [
        projects.Project(key=PROJECT_KEY, name=PROJECT_NAME, aliases=[PROJECT_KEY]),
    ])

    out: dict[str, Any] = {
        "anomalies": [],
        "revenue_7d_cents": 0,
        "portfolio_row": None,
        "recap": None,
        "planned": [],
        "ran": 0,
        "briefing": "",
        "nudges": [],
        "numbers": None,
        "trust": None,
        "errors": [],
    }

    # ── the traffic of the business ───────────────────────────────────
    try:
        site_id = db_ga.add_ga_site(property_id=PROPERTY_ID, display_name=PROJECT_NAME,
                                     project_key=PROJECT_KEY)
        for day, users in zip(_days(len(ga_users)), ga_users):
            db_ga.upsert_ga_metrics_daily(site_id=site_id, property_id=PROPERTY_ID,
                                           project_key=PROJECT_KEY, date=day.isoformat(),
                                           users=users, sessions=users, page_views=2 * users)
    except Exception as e:                            # noqa: BLE001 - the case fails, not the suite
        out["errors"].append("ga: " + type(e).__name__ + ": " + str(e))

    # ── the money of the business ─────────────────────────────────────
    try:
        if revenue_cents:
            source_id = db_revenue.add_revenue_source("Acme Stripe", "stripe", PROJECT_KEY)
            for i, (day, cents) in enumerate(zip(_days(len(revenue_cents)), revenue_cents)):
                occurred_at = int(dt.datetime.combine(day, dt.time(12, 0),
                                                       tzinfo=dt.UTC).timestamp())
                db_revenue.insert_revenue_event(
                    source_id=source_id, source_type="stripe", project_key=PROJECT_KEY,
                    external_id=PROJECT_KEY + "-" + str(i), event_type="payment_succeeded",
                    amount_cents=cents, currency="eur", status="succeeded",
                    occurred_at=occurred_at)
    except Exception as e:                            # noqa: BLE001 - the case fails, not the suite
        out["errors"].append("revenue: " + type(e).__name__ + ": " + str(e))

    # ── the goals of the week ─────────────────────────────────────────
    try:
        for goal in goals:
            business_goals.set_goal(PROJECT_KEY, str(goal.get("metric")), int(goal.get("target") or 0))
    except Exception as e:                            # noqa: BLE001 - the case fails, not the suite
        out["errors"].append("goals: " + type(e).__name__ + ": " + str(e))

    # ── the CEO of the business (or the absence of one) ──────────────
    if wants_ceo:
        try:
            if not db.list_teams():
                # A seat needs a team to belong to: the team of the business.
                db.create_team(PROJECT_KEY, PROJECT_NAME, type="mixed")
            boardroom.create_ceo(name="Acme CEO", project_slug=PROJECT_KEY,
                                 persona_summary="runs the shop")
            if idle_days is not None:
                # The CEO says it is working; its last activity was idle_days ago.
                last = int(time.time()) - int(idle_days) * 86400
                with db.get_connection() as conn:
                    conn.execute(
                        "UPDATE team_members SET status = 'working', last_active_at = ? "
                        " WHERE project_slug = ? AND is_ceo = 1",
                        (last, PROJECT_KEY),
                    )
                    conn.commit()
        except Exception as e:                        # noqa: BLE001 - the case fails, not the suite
            out["errors"].append("ceo: " + type(e).__name__ + ": " + str(e))

    # ── the work the goals turn into ─────────────────────────────────
    if wants_plan:
        try:
            if fx.get("plan") == "week":
                # The weekly job, as the scheduler runs it: nobody asks. It
                # may run more than one week; what it planned is in goal_tasks.
                from .. import scheduler
                job = {name: fn for name, _spec, fn in scheduler._system_jobs()}["goal_work"]
                if not callable(job):
                    raise TypeError("the job goal_work is not a function")
                for _week in range(int(fx.get("weeks") or 1)):
                    job()
                with db.get_connection() as conn:
                    made_list = [dict(r) for r in conn.execute(
                        "SELECT task_id, metric, role FROM goal_tasks WHERE project_key = ? ORDER BY id",
                        (PROJECT_KEY,)).fetchall()]
            else:
                made_list = business_goals.plan_work(PROJECT_KEY)
            for made in made_list:
                task = db.get_task(int(made["task_id"])) or {}
                out["planned"].append(made | {"prompt": str(task.get("prompt") or ""),
                                              "status": str(task.get("status") or "")})
        except Exception as e:                        # noqa: BLE001 - the case fails, not the suite
            out["errors"].append("plan: " + type(e).__name__ + ": " + str(e))

    # ── the work runs by itself, a few tasks a day ───────────────────
    if run_ticks:
        try:
            from .. import orchestrator, scheduler
            # No model and no network: the mock is the one provider, chosen
            # on purpose, and every run ends before the next tick.
            patches.setattr(brain, "list_providers_status",
                            lambda: [{"name": "mock", "available": True, "model": None}])
            patches.setenv("BRAIN_PROVIDER", "mock")
            if "runs_per_day" in fx:
                patches.setenv("GOAL_RUNS_PER_DAY", str(int(fx["runs_per_day"])))
            if "answer" in fx:
                # What the agent of the case says at the end of its run.
                last_word = str(fx["answer"])
                patches.setattr(brain.MockProvider, "ask", lambda self, *a, **kw: last_word)
            real_run = orchestrator.run_task
            patches.setattr(orchestrator, "run_task",
                            lambda task_id, sync=True, **kw: real_run(task_id, sync=True, **kw))
            runner = {name: fn for name, _spec, fn in scheduler._system_jobs()}["goal_runs"]
            if not callable(runner):
                raise TypeError("the job goal_runs is not a function")
            for _tick in range(run_ticks):
                runner()
            with db.get_connection() as conn:
                out["ran"] = int(conn.execute(
                    "SELECT COUNT(*) AS n FROM runs r JOIN goal_tasks g ON g.task_id = r.task_id"
                ).fetchone()["n"])
            for made in out["planned"]:
                made["status"] = str((db.get_task(int(made["task_id"])) or {}).get("status") or "")
        except Exception as e:                        # noqa: BLE001 - the case fails, not the suite
            out["errors"].append("runs: " + type(e).__name__ + ": " + str(e))

    # ── the owner is told the next morning ───────────────────────────
    if wants_briefing:
        try:
            from .. import briefing, i18n
            # The words of the case are English: the machine that runs it
            # must not decide the language of the briefing.
            patches.setattr(i18n, "current_locale", lambda: "en")
            out["briefing"] = briefing.compose()
        except Exception as e:                        # noqa: BLE001 - the case fails, not the suite
            out["errors"].append("briefing: " + type(e).__name__ + ": " + str(e))

    # ── the work is done, and the money that came after it ───────────
    try:
        if finish_work:
            for made in out["planned"]:
                db.update_task(int(made["task_id"]), status=finish_as)
        if revenue_after:
            sources = db_revenue.list_revenue_sources(project_key=PROJECT_KEY)
            source_id = (sources[0]["id"] if sources
                         else db_revenue.add_revenue_source("Acme Stripe", "stripe", PROJECT_KEY))
            for i, cents in enumerate(revenue_after):
                db_revenue.insert_revenue_event(
                    source_id=source_id, source_type="stripe", project_key=PROJECT_KEY,
                    external_id=PROJECT_KEY + "-after-" + str(i), event_type="payment_succeeded",
                    amount_cents=cents, currency="eur", status="succeeded",
                    occurred_at=int(time.time()) - 3600)
    except Exception as e:                            # noqa: BLE001 - the case fails, not the suite
        out["errors"].append("after: " + type(e).__name__ + ": " + str(e))

    # ── the heartbeat tells the owner what cannot wait for the morning ─
    if wants_beat:
        try:
            from .. import i18n, nudges
            # The words of the case are English, and the beat is at noon: the
            # machine that runs it decides neither the language nor the night.
            patches.setattr(i18n, "current_locale", lambda: "en")
            noon = dt.datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
            out["nudges"] = [str(n.get("text") or "") for n in nudges.beat(noon.timestamp())]
        except Exception as e:                        # noqa: BLE001 - the case fails, not the suite
            out["errors"].append("beat: " + type(e).__name__ + ": " + str(e))

    # ── an agent reads the numbers of the business, as a task does ───
    if numbers_days is not None:
        try:
            from .. import tools
            answer = tools.call("business_numbers", {"project": PROJECT_KEY, "days": int(numbers_days)})
            out["numbers"] = answer.get("result") if answer.get("ok") else None
            if not answer.get("ok"):
                out["errors"].append("numbers: " + str(answer.get("error")))
        except Exception as e:                        # noqa: BLE001 - the case fails, not the suite
            out["errors"].append("numbers: " + type(e).__name__ + ": " + str(e))

    # ── the trust of the owner in the writes of an agent ─────────────
    if trust is not None:
        try:
            out["trust"] = _run_trust(trust, patches)
        except Exception as e:                        # noqa: BLE001 - the case fails, not the suite
            out["errors"].append("trust: " + type(e).__name__ + ": " + str(e))

    # ── read it back with the code of the product ────────────────────
    try:
        found = anomalies.detect_recent_anomalies().get("anomalies") or []
        out["anomalies"] = [a for a in found if _belongs_to_the_business(a)]
    except Exception as e:                            # noqa: BLE001 - the case fails, not the suite
        out["errors"].append("anomalies: " + type(e).__name__ + ": " + str(e))

    try:
        since = int((dt.datetime.now(dt.UTC) - dt.timedelta(days=WEEK_DAYS)).timestamp())
        summary = db_revenue.revenue_summary(project_key=PROJECT_KEY, since=since)
        out["revenue_7d_cents"] = int(summary.get("total_cents") or 0)
    except Exception as e:                            # noqa: BLE001 - the case fails, not the suite
        out["errors"].append("revenue_summary: " + type(e).__name__ + ": " + str(e))

    try:
        rows = boardroom.portfolio().get("projects") or []
        out["portfolio_row"] = next((r for r in rows if str(r.get("key")) == PROJECT_KEY), None)
    except Exception as e:                            # noqa: BLE001 - the case fails, not the suite
        out["errors"].append("portfolio: " + type(e).__name__ + ": " + str(e))

    try:
        payload = boardroom._recap_payload()
        out["recap"] = {
            "anomalies": list(payload.get("anomalies") or []),
            "static_synthesis": boardroom._static_synthesis(payload),
        }
    except Exception as e:                            # noqa: BLE001 - the case fails, not the suite
        out["errors"].append("recap: " + type(e).__name__ + ": " + str(e))

    return _checks.Outcome(business=out)


def _trust_spec() -> Any:
    """The mail of the shop: a connector with one write that never leaves the machine."""
    from .. import connector_registry as registry

    def send_offer(_client: Any, payload: dict) -> dict:
        return {"sent": True, "to": str(payload.get("to") or "")}

    return registry.ConnectorSpec(
        id=TRUST_CONNECTOR, name="Acme Mail", auth="token", allowed_hosts=("mail.acme.invalid",),
        actions={TRUST_ACTION: registry.ActionSpec(TRUST_ACTION, "write", "Send an offer", send_offer)},
    )


def _run_trust(trust: dict, patches: Any) -> dict:
    """The owner confirms the writes of one agent, maybe lets them go alone, and
    an agent asks once more: does that last write go alone, and for whom?

    Every write is asked the way an agent asks it: ``connector_tools.call``
    inside the turn of its seat (``acting_as``). The owner's decisions go
    through ``connector_actions.confirm`` and his switches through
    ``action_trust``, the same calls the Connectors page makes.
    """
    from .. import action_trust, connector_tools, db
    from .. import connector_actions as actions
    from .. import connector_registry as registry
    from .. import connector_store as store

    if not db.list_teams():
        db.create_team(PROJECT_KEY, PROJECT_NAME, type="mixed")
    team_id = int(db.list_teams()[0]["id"])
    seats: dict[str, int] = {}
    for role in TRUST_ROLES:
        seats[role] = int(db.add_member(team_id, "Acme " + role, type="ai", role=role))
    with db.get_connection() as conn:
        conn.execute("UPDATE team_members SET project_slug = ? WHERE team_id = ?", (PROJECT_KEY, team_id))
        conn.commit()

    # The registry of the case: the connectors of the product plus the mail of
    # the shop, put back when the case ends.
    patches.setattr(registry, "_REGISTRY", dict(registry._REGISTRY) | {TRUST_CONNECTOR: _trust_spec()})
    store.upsert_account(TRUST_CONNECTOR, status="connected", permission="write",
                         connected_at=int(time.time()))
    tool = connector_tools.TOOL_PREFIX + connector_tools.tool_name(TRUST_CONNECTOR, TRUST_ACTION)

    asker = seats[str(trust.get("asker") or "writer")]
    for i in range(int(trust.get("confirmed") or 0)):
        with connector_tools.acting_as(asker):
            asked = connector_tools.call(tool, {"to": "customer-" + str(i) + "@example.com"})
        row = next(a for a in actions.list_actions() if a["id"] == asked.get("action_id"))
        actions.confirm(int(row["id"]), str(row["payload_hash"]))
    if trust.get("auto"):
        action_trust.set_auto(asker, TRUST_CONNECTOR, TRUST_ACTION, True)
    if trust.get("paused"):
        action_trust.set_paused(True)

    with connector_tools.acting_as(seats[str(trust.get("last_by") or "writer")]):
        last = connector_tools.call(tool, {"to": "customer-last@example.com"})
    return {
        "seats": seats,
        "last": {"ok": bool(last.get("ok")), "status": str(last.get("status") or ""),
                 "auto": bool(last.get("auto")), "error": last.get("error")},
        "standing": action_trust.standing(),
    }


def _belongs_to_the_business(anomaly: dict) -> bool:
    """Is this anomaly about the business of the case?"""
    if str(anomaly.get("project") or "") == PROJECT_KEY:
        return True
    title = _anomaly_title(anomaly)
    return PROJECT_NAME in title or PROJECT_KEY in title


def _anomaly_title(anomaly: dict) -> str:
    """What the anomaly says: its title, its label and its message."""
    return " ".join(str(anomaly.get(k) or "") for k in _TITLE_KEYS)

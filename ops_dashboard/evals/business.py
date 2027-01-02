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
* the real portfolio of the Boardroom (``boardroom.portfolio``).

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
    revenue_after = [int(v) for v in (fx.get("revenue_after_cents") or [])]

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
            for made in business_goals.plan_work(PROJECT_KEY):
                task = db.get_task(int(made["task_id"])) or {}
                out["planned"].append(made | {"prompt": str(task.get("prompt") or ""),
                                              "status": str(task.get("status") or "")})
        except Exception as e:                        # noqa: BLE001 - the case fails, not the suite
            out["errors"].append("plan: " + type(e).__name__ + ": " + str(e))

    # ── the work is done, and the money that came after it ───────────
    try:
        if finish_work:
            for made in out["planned"]:
                db.update_task(int(made["task_id"]), status="done")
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


def _belongs_to_the_business(anomaly: dict) -> bool:
    """Is this anomaly about the business of the case?"""
    if str(anomaly.get("project") or "") == PROJECT_KEY:
        return True
    title = _anomaly_title(anomaly)
    return PROJECT_NAME in title or PROJECT_KEY in title


def _anomaly_title(anomaly: dict) -> str:
    """What the anomaly says: its title, its label and its message."""
    return " ".join(str(anomaly.get(k) or "") for k in _TITLE_KEYS)

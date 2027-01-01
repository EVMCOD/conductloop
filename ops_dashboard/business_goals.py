"""The goals of a business: one to three numbers for the week, and how far each one is.

The Boardroom knew the numbers of a business (its traffic, its money) and
nothing about what those numbers should be. A CEO could read "320 EUR this
week" and not know whether that was good: nobody had said "500 a week". The
plan of the loop (step 5: objective -> work -> result) starts here: every
business can carry one to three numeric goals for the week, and the portfolio
of the Boardroom says where each one stands.

The metrics are the ones the product already reads for a business, with the
same rules the Boardroom uses, so a goal and the Boardroom can never disagree:

* ``revenue_7d`` -- the money of the last seven days, in cents: only the
  ``payment_succeeded`` events, as the Boardroom counts them;
* ``sessions_7d`` -- the GA4 sessions of the last seven days.

A goal whose number cannot be read (no revenue source, no GA4 property for the
business) is ``no_data``: it is not "behind", because nothing was measured.
"""
from __future__ import annotations

import datetime as dt
import time

from . import db

# The numbers a goal can be about, and how they are shown.
METRICS: dict[str, str] = {
    "revenue_7d": "Revenue, last 7 days",
    "sessions_7d": "Sessions, last 7 days",
}
MAX_GOALS_PER_BUSINESS = 3
WEEK_SECONDS = 7 * 86400


def set_goal(project_key: str, metric: str, target: int) -> dict:
    """Set the goal of a business for a metric (one goal per metric).

    Raises ValueError for an unknown metric, a target that is not a positive
    whole number, or a fourth goal for the same business.
    """
    key = (project_key or "").strip()
    if not key:
        raise ValueError("project_key is required")
    if metric not in METRICS:
        raise ValueError("unknown metric " + repr(metric) + "; known: " + ", ".join(sorted(METRICS)))
    if isinstance(target, bool) or not isinstance(target, int) or target <= 0:
        raise ValueError("target must be a positive whole number")
    now = int(time.time())
    with db.get_connection() as conn:
        existing = conn.execute(
            "SELECT id FROM business_goals WHERE project_key = ? AND metric = ?",
            (key, metric),
        ).fetchone()
        if existing is None:
            count = conn.execute(
                "SELECT COUNT(*) FROM business_goals WHERE project_key = ?", (key,)
            ).fetchone()[0]
            if count >= MAX_GOALS_PER_BUSINESS:
                raise ValueError("a business has at most " + str(MAX_GOALS_PER_BUSINESS) + " goals")
            conn.execute(
                "INSERT INTO business_goals (project_key, metric, target, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (key, metric, target, now, now),
            )
        else:
            conn.execute(
                "UPDATE business_goals SET target = ?, updated_at = ? WHERE id = ?",
                (target, now, existing["id"]),
            )
        conn.commit()
    return {"project_key": key, "metric": metric, "target": target}


def remove_goal(project_key: str, metric: str) -> bool:
    """Remove the goal of a business for a metric. True when there was one."""
    with db.get_connection() as conn:
        cur = conn.execute(
            "DELETE FROM business_goals WHERE project_key = ? AND metric = ?",
            ((project_key or "").strip(), metric),
        )
        conn.commit()
        return cur.rowcount > 0


def list_goals(project_key: str | None = None) -> list[dict]:
    """The goals, of one business or of all of them, in the order they were set."""
    sql = "SELECT project_key, metric, target, created_at, updated_at FROM business_goals"
    params: tuple = ()
    if project_key:
        sql += " WHERE project_key = ?"
        params = (project_key,)
    with db.get_connection() as conn:
        rows = conn.execute(sql + " ORDER BY id", params).fetchall()
    return [dict(r) for r in rows]


def current_value(project_key: str, metric: str, *, now: int | None = None) -> int | None:
    """The number of the metric for the business now, or None when it cannot be read."""
    now = int(time.time()) if now is None else now
    with db.get_connection() as conn:
        if metric == "revenue_7d":
            if conn.execute("SELECT 1 FROM revenue_sources WHERE project_key = ? LIMIT 1",
                            (project_key,)).fetchone() is None:
                return None
            row = conn.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) FROM revenue_events"
                " WHERE event_type = 'payment_succeeded' AND project_key = ? AND occurred_at >= ?",
                (project_key, now - WEEK_SECONDS),
            ).fetchone()
            return int(row[0] or 0)
        if metric == "sessions_7d":
            if conn.execute("SELECT 1 FROM ga_sites WHERE project_key = ? LIMIT 1",
                            (project_key,)).fetchone() is None:
                return None
            since = (dt.datetime.fromtimestamp(now, dt.UTC).date() - dt.timedelta(days=7)).isoformat()
            row = conn.execute(
                "SELECT COALESCE(SUM(sessions), 0) FROM ga_metrics_daily"
                " WHERE project_key = ? AND date >= ?",
                (project_key, since),
            ).fetchone()
            return int(row[0] or 0)
    return None


def progress(project_key: str, *, now: int | None = None) -> list[dict]:
    """Where each goal of the business stands: met, behind or no_data."""
    out = []
    for goal in list_goals(project_key):
        metric = goal["metric"]
        target = int(goal["target"])
        current = current_value(project_key, metric, now=now)
        if current is None:
            status, share = "no_data", None
        else:
            share = int(current * 100 / target) if target else None
            status = "met" if current >= target else "behind"
        out.append({
            "metric": metric,
            "label": METRICS.get(metric, metric),
            "target": target,
            "current": current,
            "share": share,
            "status": status,
        })
    return out

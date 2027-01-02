"""The context blocks a question asks for.

Some questions are not about the notes but about the numbers: how much money
came in, how much traffic the site had, how many errors Sentry saw, what
looked wrong lately. For those the brain builds a tight summary — a few lines
of facts — and puts it in front of the prompt, so the answer is about the
business and not only about what the vault happens to say.

This module is that piece: the keywords that tell the four kinds of question
apart, and the four builders that read the database and write the blocks. It
was part of ``brain.py``. It lives here because it is a piece with its own
rules — which question asks for which block, how much of it, in which period —
and none of the provider plumbing. ``brain.py`` re-exports the names, so every
caller that reached for ``brain._build_revenue_context`` (or the keyword
patterns) keeps working.
"""
from __future__ import annotations

import datetime as dt
import re
import time

from . import db

# ---------- the context blocks a question asks for ----------

REVENUE_KEYWORDS = re.compile(
    r"\b("
    r"revenue|ingresos?|ganancias?|facturaci[oó]n|ventas?|subscriptions?|suscriptores?|"
    r"mrr|arr|churn|"
    r"cu[aá]nto\s+(he\s+)?(ganado|vendido|facturado|ingresado)|"
    r"money|paid|payments?|charges?"
    r")\b",
    re.IGNORECASE,
)

GA_KEYWORDS = re.compile(
    r"\b("
    r"analytics|tr[aá]fico|visitas?|usuarios?|visitantes?|page[ -]?views?|sessions?|"
    r"tr[aá]fico\s+(de|web|del\s+sitio)|"
    r"cu[aá]nta\s+(gente|visitas|usuarios|visitantes|tr[aá]fico)\s+(ha\s+)?(venido|entrado|visitado)?|"
    r"cu[aá]nto\s+tr[aá]fico|"
    r"bounce|engagement|"
    r"qu[eé]\s+tanto\s+(recibe|entra|llega)\s+(a|en)\s+(la\s+)?(web|p[aá]gina|sitio)"
    r")\b",
    re.IGNORECASE,
)

SENTRY_KEYWORDS = re.compile(
    r"\b("
    r"sentry|errores?|bugs?|excepciones?|crashes?|stack[ -]?traces?|"
    r"qu[eé]\s+(errores?|bugs?|excepciones?|crashes)\s+(hay|tengo|tiene)?|"
    r"issues?\s+(de|en)\s+(sentry|producci[oó]n|proyecto)|"
    r"algo\s+(roto|ca[ií]do|fallando)|"
    r"se\s+(cay[oó]|rompi[oó]|ha\s+ca[ií]do)|"
    r"est[aá]\s+(roto|ca[ií]do|fallando)"
    r")\b",
    re.IGNORECASE,
)

ANOMALY_KEYWORDS = re.compile(
    r"\b("
    r"anomal[ií]as?|alertas?|spikes?|drops?|ca[ií]das?\s+repentinas?|"
    r"qu[eé]\s+(anomal[ií]as?|alertas)\s+hay|"
    r"hay\s+algo\s+(raro|extra[nñ]o|fuera\s+de\s+lo\s+normal)|"
    r"detect[ao]r\s+problemas"
    r")\b",
    re.IGNORECASE,
)


def _build_revenue_context(question: str, project_key: str | None = None) -> str:
    """When the question is about money/revenue, build a tight summary block.

    Includes: total, by source, by project, top 5 events.
    If a project_key is detected, focuses on that project.
    """
    try:
        summary = db.revenue_summary(project_key=project_key)
        if summary.get("count", 0) == 0:
            return ""
        # If a month is mentioned (e.g. "mayo", "june", "2026-05"), filter by since
        month_match = re.search(r"\b(enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre|\d{4}-\d{2})\b", question, re.IGNORECASE)
        since = None
        if month_match:
            m = month_match.group(1).lower()
            months = {"enero":1,"febrero":2,"marzo":3,"abril":4,"mayo":5,"junio":6,"julio":7,"agosto":8,"septiembre":9,"octubre":10,"noviembre":11,"diciembre":12}
            if m in months:
                # Last occurrence of that month (most recent)
                now = time.gmtime()
                yr = now.tm_year
                if months[m] > now.tm_mon:
                    yr -= 1
                import calendar
                _, last_day = calendar.monthrange(yr, months[m])
                since = int(time.mktime((yr, months[m], 1, 0, 0, 0, 0, 0, 0)))
                until = int(time.mktime((yr, months[m], last_day, 23, 59, 59, 0, 0, 0))) + 1
                summary = db.revenue_summary(project_key=project_key, since=since, until=until)
        lines = []
        title = "Revenue"
        if since:
            import calendar as _cal
            yr = time.gmtime(since).tm_year
            mo = time.gmtime(since).tm_mon
            title = f"Revenue {yr}-{mo:02d} ({_cal.month_name[mo]} {yr})"
        if project_key:
            title += f" for project '{project_key}'"
        lines.append(f"{title}: €{summary['total_cents']/100:,.2f} from {summary['count']} events")
        if summary.get("by_source"):
            lines.append("by source: " + ", ".join(
                f"{r['source_type']}=€{r['total']/100:,.0f}({r['cnt']})"
                for r in summary["by_source"][:5]
            ))
        if summary.get("by_project"):
            lines.append("by project: " + ", ".join(
                f"{r['project_key']}=€{r['total']/100:,.0f}({r['cnt']})"
                for r in summary["by_project"][:6]
            ))
        if summary.get("by_type"):
            lines.append("by event type: " + ", ".join(
                f"{r['event_type']}=€{r['total']/100:,.0f}({r['cnt']})"
                for r in summary["by_type"][:5]
            ))
        # Top 5 most recent events
        events = db.list_revenue_events(project_key=project_key, limit=5)
        if events:
            lines.append("recent events:")
            for e in events:
                d = time.strftime("%Y-%m-%d", time.gmtime(e["occurred_at"]))
                lines.append(f"  {d} {e['source_type']} {e['project_key']} {e['event_type']} €{e['amount_cents']/100:+.2f} ({e['status']})")
        return "\n".join(lines)
    except Exception as e:
        return f"(revenue lookup failed: {e})"


def _build_ga_context(question: str, project_key: str | None = None) -> str:
    """When the question is about traffic/analytics, build a tight summary.

    Includes: total users/sessions/page_views, per-site breakdown, recent daily trend.
    """
    try:
        # Determine period: default last 7 days, look for "mes" or "30d" etc.
        days = 7
        m = re.search(r"\b(\d{1,3})\s*(d[ií]as?|days?)\b", question, re.IGNORECASE)
        if m:
            days = max(1, min(int(m.group(1)), 365))
        elif re.search(r"\b(mes|month|este\s+mes|last\s+month)\b", question, re.IGNORECASE):
            days = 30
        # Compute since date
        since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
        summary = db.ga_summary(project_key=project_key, since=since)
        totals = summary.get("totals", {})
        if totals.get("users", 0) == 0:
            return ""
        lines = []
        title = f"GA4 traffic (last {days}d"
        if project_key:
            title += f" for project '{project_key}'"
        title += ")"
        lines.append(f"{title}: {totals.get('users', 0):,} users, {totals.get('sessions', 0):,} sessions, {totals.get('page_views', 0):,} page views")
        eng = totals.get("avg_engagement_rate", 0) * 100
        bounce = totals.get("avg_bounce_rate", 0) * 100
        lines.append(f"engagement {eng:.0f}%, bounce {bounce:.0f}%, avg session {totals.get('avg_session_duration', 0):.0f}s")
        if summary.get("by_site"):
            lines.append("by site: " + ", ".join(
                f"{r['display_name']}={r['users']:,}u/{r['sessions']:,}s"
                for r in summary["by_site"][:8]
            ))
        # Recent daily trend
        daily = db.ga_daily_totals(project_key=project_key, since=since)
        if daily:
            recent = daily[-7:]
            lines.append("recent days: " + ", ".join(
                f"{d['date'][-5:]}={d['users']:,}u" for d in recent
            ))
        return "\n".join(lines)
    except Exception as e:
        return f"(ga lookup failed: {e})"


def _build_sentry_context(question: str, project_key: str | None = None) -> str:
    """When the question is about errors/bugs/Sentry, build a tight summary.

    Includes: total issues by level, top 10 most-frequent unresolved issues,
    recent activity. Filters by project if detected.
    """
    try:
        days = 7
        m = re.search(r"\b(\d{1,3})\s*(d[ií]as?|days?)\b", question, re.IGNORECASE)
        if m: days = max(1, min(int(m.group(1)), 90))
        elif re.search(r"\b(mes|month|esta\s+semana)\b", question, re.IGNORECASE): days = 30
        since = int(time.time()) - days * 86400
        summary = db.sentry_summary(since=since)
        if summary["total"] == 0:
            return ""
        lines = []
        title = f"Sentry issues (last {days}d"
        if project_key: title += f" for '{project_key}'"
        title += ")"
        lines.append(f"{title}: {summary['total']} total")
        if summary.get("by_level"):
            lines.append("by level: " + ", ".join(
                f"{r['level']}={r['cnt']}" for r in summary["by_level"]
            ))
        # Top 10 most-frequent unresolved
        issues = db.list_sentry_issues(project_key=project_key, status="unresolved", limit=10)
        if issues:
            lines.append("top unresolved issues:")
            for it in issues:
                ts = time.strftime("%Y-%m-%d", time.gmtime(it["last_seen"]))
                lines.append(f"  {ts} [{it['level']}] {it['title'][:60]} ({it['event_count']} events, last in {it['culprit'][:40] if it['culprit'] else 'unknown'})")
        return "\n".join(lines)
    except Exception as e:
        return f"(sentry lookup failed: {e})"


DECISION_KEYWORDS = re.compile(
    r"\b("
    r"decisions?|decid\w*|decisi[oó]n(es)?|"
    r"qu[eé]\s+(dijimos|quedamos|acordamos)"
    r")\b",
    re.IGNORECASE,
)

TASK_KEYWORDS = re.compile(
    r"\b("
    r"tasks?|to-?dos?|pending|overdue|due\s+today|remind(ers?)?|"
    r"tareas?|pendientes?|vencen?|atrasad[ao]s?|recordatorios?|"
    r"qu[eé]\s+tengo\s+(que\s+hacer|hoy|pendiente)"
    r")\b",
    re.IGNORECASE,
)


def _build_decisions_context(question: str, project_key: str | None = None) -> str:
    """When the question is about what was decided, list the recent decisions
    of the owner (newest first)."""
    try:
        from . import db_decisions
        rows = db_decisions.list_decisions(project=project_key, limit=8)
        if not rows:
            return ""
        lines = [f"Recent decisions of the owner ({len(rows)}):"]
        for d in rows:
            day = time.strftime("%Y-%m-%d", time.localtime(int(d.get("decided_at") or 0)))
            title = str(d.get("title") or "").strip()
            what = str(d.get("decision") or "").strip()
            detail = f" — {what}" if what and what != title else ""
            lines.append(f"  - {day} {title}{detail}")
        return "\n".join(lines)
    except Exception as e:
        return f"(decisions lookup failed: {e})"


def _build_tasks_context(question: str, project_key: str | None = None) -> str:
    """When the question is about what is pending, list the open tasks of the
    owner, with the ones due today and the overdue ones marked by the LOCAL day."""
    try:
        sql = "SELECT content, due_date FROM user_todos WHERE status = 'open'"
        params: list = []
        if project_key:
            sql += " AND project_key = ?"
            params.append(project_key)
        sql += " ORDER BY due_date IS NULL, due_date, priority DESC, id LIMIT 15"
        with db.get_connection() as conn:
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        if not rows:
            return ""
        today = dt.date.today()
        start = int(dt.datetime.combine(today, dt.time.min).astimezone().timestamp())
        end = int(dt.datetime.combine(today + dt.timedelta(days=1), dt.time.min).astimezone().timestamp())
        lines = [f"Open tasks of the owner ({len(rows)}):"]
        for t in rows:
            due = t.get("due_date")
            mark = ""
            if due is not None:
                day = time.strftime("%Y-%m-%d", time.localtime(int(due)))
                if due < start:
                    mark = f" (overdue since {day})"
                elif due < end:
                    mark = " (due today)"
                else:
                    mark = f" (due {day})"
            lines.append(f"  - {t['content']}{mark}")
        return "\n".join(lines)
    except Exception as e:
        return f"(tasks lookup failed: {e})"


def _build_anomaly_context(question: str, project_key: str | None = None) -> str:
    """When the question is about anomalies/alerts, build a tight summary."""
    try:
        from .indexers import anomalies as _anomalies
        result = _anomalies.detect_recent_anomalies()
        if not result["anomalies"]:
            return ""
        lines = []
        lines.append(f"Detected {result['count']} anomalies (high: {result['by_severity']['high']}, medium: {result['by_severity']['medium']}):")
        for a in result["anomalies"][:8]:
            sev = a["severity"]
            icon = "🔴" if sev == "high" else ("🟡" if sev == "medium" else "🔵")
            lines.append(f"  {icon} {a.get('message')}")
        return "\n".join(lines)
    except Exception as e:
        return f"(anomaly lookup failed: {e})"

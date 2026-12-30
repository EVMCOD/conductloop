"""TaskFlows: the 1-click multi-step playbooks of /workflows (task #273).

A **workflow** of the catalog is a prompt with a form in front of it: the
person fills the fields, the server writes the prompt, and the person takes
it where they want it. A **TaskFlow** is the other thing: a playbook that
already knows the steps, so one click starts the whole sequence — collect
the diff, run the tests, open the pull request — instead of asking the
person to remember the order.

The library is curated, not generated: ten playbooks that a small team
runs every week, in five families:

    engineering   the code that ships (review, incident)
    ops           the machine that stays up (health check, release)
    sales         the money that comes in (lead, pipeline)
    support       the customers that stay (escalation, feedback)
    executive     the decisions that wait (brief, board meeting)

Every template has the same shape, so a new one is a new entry and nothing
else:

    id                       the name in the API (code_review_ship)
    category                 the family it belongs to
    name_en / name_es        the name of the playbook, in both languages
    description_en / _es     what it does, in both languages
    steps                    the ordered steps, in English
    steps_es                 the same steps, in Spanish
    recommended_connectors   the slugs of the connectors it wants
    default_prompt           the prompt the run starts with

The steps are written in both languages because the person reads them
before pressing the button: a Spanish owner has to see what is about to
happen, in Spanish. The two lists are always the same length (a test says
so), so the page never has to guess which step is missing.

The runs are kept in the table ``taskflow_runs`` (migration 62): one row per
click, with the template it came from, the project it belongs to (if any),
the note of the person and the steps that were queued.

Every refusal of this module is a :class:`TaskFlowError`: it carries the
code and the status the route answers with (400 or 404), so a body that a
person wrote wrong is a clean answer and never a 500 of the server.
"""
from __future__ import annotations

import inspect
import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from . import db, safety_policy

# The families of the library. Every TaskFlow belongs to one of them: the
# pills of the page are these, and a TaskFlow of a new family is one line
# more here.
CATEGORIES: tuple[str, ...] = ("engineering", "ops", "sales", "support", "executive")

# How long the note of a person may be (the run carries it).
MAX_NOTE = 2000
# The key of a project is a slug: the name the registry of the projects uses.
MAX_PROJECT_KEY = 120

_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")

# The state a run is in when it is created. It is queued: the app has the
# record, and the executor of the app picks it up.
QUEUED = "queued"

# The states a run goes through once the executor takes it (task #286):
# it is running while the playbook works, and it ends as completed (with
# the summary of what it said) or as failed (with the reason why not).
RUNNING = "running"
COMPLETED = "completed"
FAILED = "failed"

# The longest summary a run keeps: enough to say what the playbook did,
# short enough for the page to show a preview of it.
MAX_SUMMARY = 8000

# The columns the lifecycle of a run needs. The migration (69) adds them;
# this is the belt to its braces, for a database that was made before it
# existed.
RUN_COLUMNS: tuple[tuple[str, str], ...] = (
    ("output_summary", "TEXT"),
    ("error_message", "TEXT"),
    ("started_at", "INTEGER"),
    ("finished_at", "INTEGER"),
)


class TaskFlowError(ValueError):
    """A TaskFlow the app cannot do. Carries the code and the status."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


@dataclass(frozen=True)
class TaskFlow:
    """One playbook of the library."""

    id: str
    category: str
    name_en: str
    name_es: str
    description_en: str
    description_es: str
    steps: tuple[str, ...]
    steps_es: tuple[str, ...]
    recommended_connectors: tuple[str, ...]
    default_prompt: str

    def name(self, locale: str = "en") -> str:
        """The name of the playbook, in the language of the person."""
        return self.name_es if _is_spanish(locale) else self.name_en

    def description(self, locale: str = "en") -> str:
        """What the playbook does, in the language of the person."""
        return self.description_es if _is_spanish(locale) else self.description_en

    def steps_for(self, locale: str = "en") -> list[str]:
        """The steps, in the language of the person.

        The English list is the one that is always there: a Spanish list
        that is shorter (it never is — a test says so) would leave a step
        without a sentence, so the English one is the fallback.
        """
        if _is_spanish(locale) and len(self.steps_es) == len(self.steps):
            return list(self.steps_es)
        return list(self.steps)

    def to_dict(self, locale: str = "en") -> dict:
        """The template as the API sends it.

        It carries the two languages of everything (the page repaints itself
        when the person changes the language) and the English steps, which
        are the ones the run is built from.
        """
        return dict(
            id=self.id,
            category=self.category,
            name=self.name(locale),
            name_en=self.name_en,
            name_es=self.name_es,
            description=self.description(locale),
            description_en=self.description_en,
            description_es=self.description_es,
            steps=list(self.steps),
            steps_es=list(self.steps_es),
            recommended_connectors=list(self.recommended_connectors),
            default_prompt=self.default_prompt,
            step_count=len(self.steps),
        )


def _is_spanish(locale: str) -> bool:
    return str(locale or "").strip().lower().startswith("es")


# ── the library ─────────────────────────────────────────────────────────────

TASKFLOWS: tuple[TaskFlow, ...] = (
    TaskFlow(
        id="code_review_ship",
        category="engineering",
        name_en="Ship a change with confidence",
        name_es="Publicar un cambio con confianza",
        description_en=(
            "The change is written and nobody wants to publish it alone: "
            "the diff, the tests, the security, the changelog and the pull "
            "request, in that order."
        ),
        description_es=(
            "El cambio está escrito y nadie quiere publicarlo solo: el diff, "
            "las pruebas, la seguridad, el changelog y la pull request, en ese orden."
        ),
        steps=(
            "Collect the diff and the issue it solves",
            "Run the tests and the linter",
            "Review the security and the new dependencies",
            "Write the changelog entry",
            "Open the pull request and ask for a review",
        ),
        steps_es=(
            "Reúne el diff y la incidencia que resuelve",
            "Ejecuta las pruebas y el linter",
            "Revisa la seguridad y las dependencias nuevas",
            "Escribe la entrada del changelog",
            "Abre la pull request y pide revisión",
        ),
        recommended_connectors=("github", "linear", "slack"),
        default_prompt=(
            "Take the pending change of this project to the finish line: read "
            "the diff, run the tests and the linter, check the security and "
            "the dependencies, write the changelog entry and open the pull "
            "request with a summary a reviewer can read in a minute."
        ),
    ),
    TaskFlow(
        id="incident_response",
        category="engineering",
        name_en="Put out a fire",
        name_es="Apagar un incendio",
        description_en=(
            "Something is broken and everybody is watching: what is broken, "
            "how to reproduce it, how to mitigate it, how to make sure it "
            "does not come back."
        ),
        description_es=(
            "Algo está roto y todo el mundo mira: qué está roto, cómo "
            "reproducirlo, cómo mitigarlo y cómo evitar que vuelva."
        ),
        steps=(
            "Say what is broken and who is affected",
            "Reproduce the failure with the logs of the moment",
            "Mitigate: roll back or switch the feature off",
            "Verify the fix with the health check",
            "Write the postmortem and the alerts that were missing",
        ),
        steps_es=(
            "Diplica qué está roto y a quién afecta",
            "Reproduce el fallo con los logs del momento",
            "Mitiga: revierte el cambio o apaga la función",
            "Verifica el arreglo con la comprobación de salud",
            "Escribe el postmortem y las alertas que faltaban",
        ),
        recommended_connectors=("sentry", "pagerduty", "slack", "github"),
        default_prompt=(
            "Run the incident response of this project: say what is broken "
            "and who is affected, reproduce the failure with the logs, "
            "mitigate it (roll back or disable), verify the fix with the "
            "health check and write the postmortem with the alerts that "
            "would have caught it."
        ),
    ),
    TaskFlow(
        id="morning_health_check",
        category="ops",
        name_en="The morning health check",
        name_es="El control de salud de la mañana",
        description_en=(
            "The first page of the day: are the pages up, did anything fail "
            "during the night, is the last backup good, and what does the "
            "person have to know."
        ),
        description_es=(
            "La primera página del día: si las páginas están en pie, si algo "
            "falló durante la noche, si la última copia de seguridad sirve "
            "y qué tiene que saber la persona."
        ),
        steps=(
            "Check the uptime of the watched pages",
            "Read the errors of the last night",
            "Check the jobs that failed",
            "Check the last backup",
            "Write the one-page summary",
        ),
        steps_es=(
            "Comprueba la disponibilidad de las páginas vigiladas",
            "Lee los errores de la noche",
            "Revisa los trabajos que fallaron",
            "Comprueba la última copia de seguridad",
            "Escribe el resumen de una página",
        ),
        recommended_connectors=("betterstack", "sentry", "cloudflare"),
        default_prompt=(
            "Do the morning health check of this project: the uptime of the "
            "watched pages, the errors of the last night, the jobs that "
            "failed and the state of the last backup. Finish with a summary "
            "of one page that says what is fine and what is not."
        ),
    ),
    TaskFlow(
        id="release_rollout",
        category="ops",
        name_en="Release a version",
        name_es="Publicar una versión",
        description_en=(
            "A release is a sequence and it is easy to forget a step of it: "
            "the changelog, the tests, the tag, the staging, the production."
        ),
        description_es=(
            "Una publicación es una secuencia y es fácil olvidar un paso: el "
            "changelog, las pruebas, la etiqueta, el staging y la producción."
        ),
        steps=(
            "Freeze the branch and write the changelog",
            "Run the whole test suite",
            "Tag the release and build the artefacts",
            "Deploy to staging and check it",
            "Deploy to production and announce it",
        ),
        steps_es=(
            "Congela la rama y escribe el changelog",
            "Ejecuta toda la batería de pruebas",
            "Etiqueta la versión y compila los artefactos",
            "Publica en staging y compruébala",
            "Publica en producción y anúnciala",
        ),
        recommended_connectors=("github", "vercel", "circleci", "slack"),
        default_prompt=(
            "Run the release of this project: freeze the branch and write the "
            "changelog, run the whole test suite, tag the release and build "
            "the artefacts, deploy to staging and check it, then deploy to "
            "production and write the announcement."
        ),
    ),
    TaskFlow(
        id="lead_to_proposal",
        category="sales",
        name_en="From a lead to a proposal",
        name_es="De un lead a una propuesta",
        description_en=(
            "A prospect in the pipeline and nobody has written to them yet: "
            "research, the person who decides, the message, the follow-up "
            "and the proposal."
        ),
        description_es=(
            "Un prospecto en el embudo y nadie le ha escrito todavía: la "
            "investigación, quien decide, el mensaje, el seguimiento y la propuesta."
        ),
        steps=(
            "Research the company and find the pain",
            "Find the person who decides",
            "Write the outreach message",
            "Follow up twice, and then stop",
            "Write the proposal with the price",
        ),
        steps_es=(
            "Investiga la empresa y encuentra el dolor",
            "Encuentra a la persona que decide",
            "Escribe el mensaje de primer contacto",
            "Haz dos seguimientos y para",
            "Escribe la propuesta con el precio",
        ),
        recommended_connectors=("hubspot", "gmail", "google_calendar", "slack"),
        default_prompt=(
            "Take this lead to a proposal: research the company and the pain "
            "it has, find the person who decides, write the outreach "
            "message, plan two follow-ups and then stop, and write the "
            "proposal with its price."
        ),
    ),
    TaskFlow(
        id="pipeline_review",
        category="sales",
        name_en="Review the pipeline",
        name_es="Revisar el embudo",
        description_en=(
            "The month is closing and the numbers of the pipeline are a "
            "mess: score the opportunities, find the stalled ones and write "
            "the next action of each one."
        ),
        description_es=(
            "Se acaba el mes y los números del embudo son un caos: puntúa "
            "las oportunidades, busca las estancadas y escribe la próxima "
            "acción de cada una."
        ),
        steps=(
            "Pull the open opportunities",
            "Score each one by heat and by size",
            "Find the ones that stalled",
            "Write the next action of each one",
            "Report the forecast of the month",
        ),
        steps_es=(
            "Saca las oportunidades abiertas",
            "Puntúa cada una por interés y por tamaño",
            "Busca las que se han estancado",
            "Escribe la próxima acción de cada una",
            "Informa de la previsión del mes",
        ),
        recommended_connectors=("hubspot", "pipedrive", "airtable", "gmail"),
        default_prompt=(
            "Review the pipeline of this business: pull the open "
            "opportunities, score each one by heat and size, find the ones "
            "that stalled and why, write the next action of each one and "
            "report the forecast of the month."
        ),
    ),
    TaskFlow(
        id="ticket_escalation",
        category="support",
        name_en="Escalate a ticket that is stuck",
        name_es="Escalar un ticket atascado",
        description_en=(
            "The customer is waiting and the ticket has stopped moving: read "
            "the whole thread, reproduce the problem, hand it to "
            "engineering and keep the customer informed."
        ),
        description_es=(
            "El cliente espera y el ticket se ha parado: lee el hilo "
            "completo, reproduce el problema, pásalo a ingeniería y ten al "
            "cliente al tanto."
        ),
        steps=(
            "Read the whole thread and the history of the account",
            "Reproduce the problem",
            "Write the reproduction for engineering",
            "Tell the customer what is happening",
            "Close the ticket when the fix lands",
        ),
        steps_es=(
            "Lee el hilo entero y el historial de la cuenta",
            "Reproduce el problema",
            "Escribe la reproducción para ingeniería",
            "Cuéntale al cliente lo que está pasando",
            "Cierra el ticket cuando llegue la solución",
        ),
        recommended_connectors=("intercom", "zendesk", "jira", "slack"),
        default_prompt=(
            "Escalate this support ticket: read the whole thread and the "
            "history of the account, reproduce the problem, write the "
            "reproduction for engineering, tell the customer what is "
            "happening and when, and close the ticket when the fix lands."
        ),
    ),
    TaskFlow(
        id="customer_feedback_loop",
        category="support",
        name_en="Turn feedback into work",
        name_es="Convertir los comentarios en trabajo",
        description_en=(
            "The customers have said the same thing for three weeks and "
            "nobody has done anything: group the feedback, pick the three "
            "that hurt the most and file the work."
        ),
        description_es=(
            "Los clientes llevan tres semanas diciendo lo mismo y nadie ha "
            "hecho nada: agrupa los comentarios, elige los tres que más "
            "duelen y convierte el trabajo en tareas."
        ),
        steps=(
            "Collect the feedback of the last weeks",
            "Group it by theme",
            "Pick the three that hurt the most",
            "File the tasks and tell the customer",
            "Say what was done",
        ),
        steps_es=(
            "Recoge los comentarios de las últimas semanas",
            "Agrúpalos por tema",
            "Elige los tres que más duelen",
            "Crea las tareas y avisa al cliente",
            "Cuenta lo que se ha hecho",
        ),
        recommended_connectors=("productboard", "notion", "jira", "gmail"),
        default_prompt=(
            "Turn the feedback of the customers into work: collect what was "
            "said in the last weeks, group it by theme, pick the three "
            "themes that hurt the most, file the tasks for each one, tell "
            "the customers what was done and say so in the release notes."
        ),
    ),
    TaskFlow(
        id="weekly_executive_brief",
        category="executive",
        name_en="The weekly brief",
        name_es="El informe semanal",
        description_en=(
            "The week in one page: the numbers, how they moved, the risks, "
            "the decisions that are waiting and what is coming."
        ),
        description_es=(
            "La semana en una página: los números, cómo se han movido, los "
            "riesgos, las decisiones que esperan y lo que viene."
        ),
        steps=(
            "Gather the numbers of the week",
            "Compare them with the week before",
            "List the risks and the blockers",
            "List the decisions that are waiting",
            "Write the one-pager",
        ),
        steps_es=(
            "Reúne los números de la semana",
            "Compáralos con la semana anterior",
            "Enumera los riesgos y los bloqueos",
            "Enumera las decisiones que esperan",
            "Escribe el informe de una página",
        ),
        recommended_connectors=("stripe", "plausible", "slack", "notion"),
        default_prompt=(
            "Write the weekly brief of this business: gather the numbers of "
            "the week, compare them with the week before, list the risks "
            "and the blockers, list the decisions that are waiting for a "
            "person, and finish with one page a reader can read in a minute."
        ),
    ),
    TaskFlow(
        id="board_meeting_prep",
        category="executive",
        name_en="Prepare the board meeting",
        name_es="Preparar la reunión del consejo",
        description_en=(
            "The meeting is on Thursday and the material does not exist: the "
            "metrics of the quarter, the decisions to be taken, the notes "
            "and the minutes."
        ),
        description_es=(
            "La reunión es el jueves y el material no existe: las métricas "
            "del trimestre, las decisiones que hay que tomar, el orden del "
            "día y el acta."
        ),
        steps=(
            "Collect the metrics of the quarter",
            "Collect the decisions to be taken",
            "Draft the slides and the agenda",
            "Send the material to the attendees",
            "Write the minutes after the meeting",
        ),
        steps_es=(
            "Reúne las métricas del trimestre",
            "Reúne las decisiones que hay que tomar",
            "Redacta las diapositivas y el orden del día",
            "Envía el material a los asistentes",
            "Escribe el acta después de la reunión",
        ),
        recommended_connectors=("google_calendar", "google_drive", "notion", "slack"),
        default_prompt=(
            "Prepare the board meeting of this business: collect the metrics "
            "of the quarter, collect the decisions that have to be taken, "
            "draft the slides and the agenda, write the material for the "
            "attendees and, after the meeting, the minutes with the "
            "decisions and the owners."
        ),
    ),
)


# ── the doors of the library ────────────────────────────────────────────────

def list_taskflows(category: str | None = None) -> list[TaskFlow]:
    """The playbooks of the library, in the order they are shown.

    ``category`` narrows the list to one family. A family that is not one
    of the five is refused by the route (a 400), never silently ignored.
    """
    if category:
        wanted = str(category).strip().lower()
        return [tf for tf in TASKFLOWS if tf.category == wanted]
    return list(TASKFLOWS)


def get_taskflow(template_id: Any) -> TaskFlow | None:
    """The playbook with that id, or None when there is none."""
    key = str(template_id or "").strip()
    if not key:
        return None
    for tf in TASKFLOWS:
        if tf.id == key:
            return tf
    return None


def categories() -> list[str]:
    """The families of the library: the pills of the page."""
    return list(CATEGORIES)


# ── what a body may carry ───────────────────────────────────────────────────

def valid_template_id(value: Any) -> str:
    """The id of a template, as the app writes it.

    A body without a template, or with one that is not text, is refused
    here: the route answers with a 400 of its own, never with a 500.
    """
    if value is None:
        raise TaskFlowError("template_id_required", "template_id is required")
    if not isinstance(value, str):
        raise TaskFlowError("bad_request", "template_id must be text")
    key = value.strip()
    if not key:
        raise TaskFlowError("template_id_required", "template_id is required")
    if len(key) > 120:
        raise TaskFlowError("bad_request", "template_id is too long")
    return key


def valid_project_key(value: Any) -> str | None:
    """The project the run belongs to, as the app writes it.

    ``None`` when the body says nothing about it (the run is not tied to a
    project). A value that is not text, or a text that is not a slug, is
    refused: a run of a project that does not exist is a run nobody finds.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise TaskFlowError("bad_request", "project_key must be text")
    key = value.strip()
    if not key:
        return None
    if len(key) > MAX_PROJECT_KEY or not _KEY_RE.match(key):
        raise TaskFlowError("bad_request", "project_key is not a valid project key")
    return key


def valid_note(value: Any) -> str:
    """The note of the person, as the app writes it.

    A value that is not text is refused here: the column is TEXT, and a
    value that is quietly dropped is a note the person believes is there.
    """
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TaskFlowError("bad_request", "custom_note must be text")
    note = value.strip()
    if len(note) > MAX_NOTE:
        raise TaskFlowError("bad_request",
                            "custom_note is too long (max " + str(MAX_NOTE) + ")")
    return note


# ── the runs ────────────────────────────────────────────────────────────────

def ensure_schema(conn: sqlite3.Connection) -> None:
    """The table of the runs, if it is not there yet.

    The migration creates it; this is the belt to its braces, for a
    database that was made before the migration existed. The columns of
    the lifecycle (task #286) are added the same way: a database that was
    made before the migration of the lifecycle existed still works.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS taskflow_runs ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  template_id TEXT NOT NULL,"
        "  project_key TEXT,"
        "  custom_note TEXT NOT NULL DEFAULT '',"
        "  status TEXT NOT NULL DEFAULT 'queued',"
        "  steps TEXT NOT NULL DEFAULT '[]',"
        "  prompt TEXT NOT NULL DEFAULT '',"
        "  output_summary TEXT,"
        "  error_message TEXT,"
        "  started_at INTEGER,"
        "  finished_at INTEGER,"
        "  created_at INTEGER NOT NULL)")
    _ensure_run_columns(conn)


def _ensure_run_columns(conn: sqlite3.Connection) -> None:
    """The columns of the lifecycle of a run, when they are not there yet.

    Idempotent: a column that is already there is not added again.
    """
    try:
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(taskflow_runs)")}
    except sqlite3.Error:
        return
    for name, ddl in RUN_COLUMNS:
        if name in columns:
            continue
        try:
            conn.execute("ALTER TABLE taskflow_runs ADD COLUMN " + name + " " + ddl)
        except sqlite3.Error:
            pass


def build_prompt(template: TaskFlow, note: str = "") -> str:
    """The prompt of a run: the one of the template, with the note of the
    person at the end (when there is one)."""
    if not note:
        return template.default_prompt
    return template.default_prompt + "\n\n" + note


def create_run(template: TaskFlow, *, project_key: str | None = None,
               custom_note: str = "") -> dict:
    """Write the run of a TaskFlow and give it back.

    The run is the record of the click: what was run, in which project,
    with which note, and the steps that were queued. It is written in the
    database of the app, so the recent runs survive a restart.

    A run is agent work: the playbooks of this product act (they write
    their artifacts, they create leads, they send mail). So the policy of
    /settings has the last word here (task #287): a machine whose policy
    does not let the agents write refuses the run with a 403 that says
    why, instead of queueing work the agents may not do.
    """
    allowed, reason = safety_policy.check_tool_action(capability="write_workspace")
    if not allowed:
        raise TaskFlowError(safety_policy.REFUSAL_CODE, reason, 403)
    now = int(time.time())
    steps = list(template.steps)
    prompt = build_prompt(template, custom_note)
    with db.db() as conn:
        ensure_schema(conn)
        cur = conn.execute(
            "INSERT INTO taskflow_runs (template_id, project_key, custom_note, "
            "status, steps, prompt, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (template.id, project_key, custom_note, QUEUED, json.dumps(steps),
             prompt, now))
        run_id = int(cur.lastrowid or 0)
    return dict(
        run_id=run_id,
        template_id=template.id,
        project_key=project_key,
        custom_note=custom_note,
        status=QUEUED,
        steps=steps,
        prompt=prompt,
        created_at=now,
    )


def list_runs(limit: int = 20) -> list[dict]:
    """The runs of the TaskFlows, the most recent first.

    A limit that is not a number is the default one, and a limit that is
    not sane is clamped: the list of the page is never the whole table.
    """
    try:
        count = int(limit)
    except (TypeError, ValueError):
        count = 20
    count = max(1, min(count, 100))
    try:
        with db.db() as conn:
            ensure_schema(conn)
            rows = conn.execute(
                "SELECT id, template_id, project_key, custom_note, status, steps, "
                "output_summary, error_message, created_at, started_at, finished_at "
                "FROM taskflow_runs ORDER BY id DESC LIMIT ?",
                (count,)).fetchall()
    except sqlite3.Error:
        return []
    out: list[dict] = []
    for row in rows:
        try:
            steps = json.loads(row["steps"] or "[]")
        except (TypeError, ValueError):
            steps = []
        if not isinstance(steps, list):
            steps = []
        out.append(dict(
            run_id=int(row["id"]),
            template_id=str(row["template_id"] or ""),
            project_key=str(row["project_key"]) if row["project_key"] else None,
            custom_note=str(row["custom_note"] or ""),
            status=str(row["status"] or QUEUED),
            steps=[str(step) for step in steps],
            output_summary=str(row["output_summary"] or ""),
            error_message=str(row["error_message"] or ""),
            created_at=int(row["created_at"] or 0),
            started_at=int(row["started_at"] or 0),
            finished_at=int(row["finished_at"] or 0),
        ))
    return out


# ── recurring schedules (task #285) ─────────────────────────────────────────

CADENCES: tuple[str, ...] = ("hourly", "daily", "weekdays", "weekly")


def valid_cadence(value: Any) -> str:
    """Validate a recurring schedule cadence."""
    if not isinstance(value, str):
        raise TaskFlowError("bad_request", "cadence must be a string")
    cadence = value.strip().lower()
    if cadence not in CADENCES:
        raise TaskFlowError("bad_request", "cadence must be one of " + ", ".join(CADENCES))
    return cadence


def valid_hour_utc(value: Any) -> int:
    """Validate an integer UTC hour in 0..23."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TaskFlowError("bad_request", "hour_utc must be an integer 0..23")
    if value < 0 or value > 23:
        raise TaskFlowError("bad_request", "hour_utc must be between 0 and 23")
    return value


def ensure_schedules_schema(conn: sqlite3.Connection) -> None:
    """Create the taskflow_schedules table if not yet present."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS taskflow_schedules ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  template_id TEXT NOT NULL,"
        "  cadence TEXT NOT NULL,"
        "  hour_utc INTEGER NOT NULL DEFAULT 8,"
        "  enabled INTEGER NOT NULL DEFAULT 1,"
        "  project_key TEXT,"
        "  custom_note TEXT NOT NULL DEFAULT '',"
        "  last_run_at INTEGER,"
        "  created_at INTEGER NOT NULL)")


def _schedule_row(row: sqlite3.Row) -> dict:
    return dict(
        id=int(row["id"]),
        template_id=str(row["template_id"] or ""),
        cadence=str(row["cadence"] or "daily"),
        hour_utc=int(row["hour_utc"] or 0),
        enabled=bool(row["enabled"]),
        project_key=str(row["project_key"]) if row["project_key"] else None,
        custom_note=str(row["custom_note"] or ""),
        last_run_at=int(row["last_run_at"]) if row["last_run_at"] is not None else None,
        created_at=int(row["created_at"] or 0),
    )


def list_schedules() -> list[dict]:
    """Return all recurring TaskFlow schedules, newest first."""
    try:
        with db.db() as conn:
            ensure_schedules_schema(conn)
            rows = conn.execute(
                "SELECT id, template_id, cadence, hour_utc, enabled, project_key, "
                "custom_note, last_run_at, created_at FROM taskflow_schedules "
                "ORDER BY id DESC").fetchall()
    except sqlite3.Error:
        return []
    return [_schedule_row(r) for r in rows]


def create_schedule(template_id: str, cadence: str, *, hour_utc: int = 8,
                    project_key: str | None = None, custom_note: str = "") -> dict:
    """Create and persist a recurring TaskFlow schedule."""
    tid = valid_template_id(template_id)
    if get_taskflow(tid) is None:
        raise TaskFlowError("not_found", "there is no taskflow with that id", status=404)
    cad = valid_cadence(cadence)
    hr = valid_hour_utc(hour_utc)
    proj = valid_project_key(project_key)
    note = valid_note(custom_note)
    now = int(time.time())
    with db.db() as conn:
        ensure_schedules_schema(conn)
        cur = conn.execute(
            "INSERT INTO taskflow_schedules "
            "(template_id, cadence, hour_utc, enabled, project_key, custom_note, created_at) "
            "VALUES (?, ?, ?, 1, ?, ?, ?)",
            (tid, cad, hr, proj, note, now))
        sid = int(cur.lastrowid or 0)
        row = conn.execute(
            "SELECT id, template_id, cadence, hour_utc, enabled, project_key, "
            "custom_note, last_run_at, created_at FROM taskflow_schedules WHERE id = ?",
            (sid,)).fetchone()
    return _schedule_row(row)


def update_schedule(schedule_id: int, *, enabled: Any = None, cadence: Any = None,
                    hour_utc: Any = None) -> dict | None:
    """Update enabled, cadence, and/or hour_utc on an existing schedule."""
    updates: list[str] = []
    params: list[Any] = []
    if enabled is not None:
        if not isinstance(enabled, bool):
            raise TaskFlowError("bad_request", "enabled must be a boolean")
        updates.append("enabled = ?")
        params.append(1 if enabled else 0)
    if cadence is not None:
        updates.append("cadence = ?")
        params.append(valid_cadence(cadence))
    if hour_utc is not None:
        updates.append("hour_utc = ?")
        params.append(valid_hour_utc(hour_utc))
    if not updates:
        raise TaskFlowError("bad_request", "nothing to update")
    with db.db() as conn:
        ensure_schedules_schema(conn)
        exists = conn.execute(
            "SELECT id FROM taskflow_schedules WHERE id = ?", (schedule_id,)).fetchone()
        if not exists:
            return None
        params.append(schedule_id)
        conn.execute(
            "UPDATE taskflow_schedules SET " + ", ".join(updates) + " WHERE id = ?",
            params)
        row = conn.execute(
            "SELECT id, template_id, cadence, hour_utc, enabled, project_key, "
            "custom_note, last_run_at, created_at FROM taskflow_schedules WHERE id = ?",
            (schedule_id,)).fetchone()
    return _schedule_row(row)


def delete_schedule(schedule_id: int) -> bool:
    """Delete a recurring TaskFlow schedule. Returns True if deleted."""
    with db.db() as conn:
        ensure_schedules_schema(conn)
        cur = conn.execute("DELETE FROM taskflow_schedules WHERE id = ?", (schedule_id,))
        return (cur.rowcount or 0) > 0


# ── the executor (task #286) ───────────────────────────────────────────────
#
# Until now a run was a record of a click and nothing more: the row said
# which playbook was started, and the rest was up to the person. This
# section closes the loop:
#
#   * ``fire_due_schedules`` starts the runs of the recurring schedules
#     that are due (the hourly, daily, weekday and weekly ones);
#   * ``execute_queued_runs`` takes the runs that are waiting in the
#     queue, works on them and writes down what happened to each one.
#
# Both are safe to call from the tick of the scheduler: they never raise
# for a fault of the outside world, they answer with what they did.

def _now_utc(now_ts: int | None = None) -> datetime:
    """The moment the executor works on, in UTC.

    The moment can be given (``now_ts``, seconds since the epoch) so a
    test can ask what a schedule would do at a given hour. Without it,
    the clock of the machine is the answer.
    """
    if now_ts is None:
        return datetime.now(UTC)
    try:
        stamp = int(now_ts)
    except (TypeError, ValueError):
        stamp = int(time.time())
    try:
        return datetime.fromtimestamp(stamp, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return datetime.now(UTC)


def _window_of(schedule: dict, now: datetime) -> tuple[int, int] | None:
    """The window of time a schedule fires in, in seconds since the epoch.

    ``None`` when the schedule cannot fire in this window: a weekday
    schedule on a Saturday, or a daily one whose hour has not come yet.

    The window is what keeps a schedule from firing twice: the hour of an
    hourly one, the day of a daily one, the week of a weekly one. A
    schedule that already fired in its window is not due any more.
    """
    cadence = str(schedule.get("cadence") or "daily")
    try:
        hour = int(schedule.get("hour_utc") or 0)
    except (TypeError, ValueError):
        hour = 0
    hour = max(0, min(hour, 23))
    if cadence == "hourly":
        start = now.replace(minute=0, second=0, microsecond=0)
        return (int(start.timestamp()),
                int((start + timedelta(hours=1)).timestamp()))
    if cadence == "weekly":
        # The week starts on Monday, in UTC: the same week for everybody.
        start = (now - timedelta(days=now.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0)
    else:
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if cadence == "weekdays" and now.weekday() >= 5:
        return None
    fire_at = start + timedelta(hours=hour)
    if now < fire_at:
        # The hour of the schedule has not come yet.
        return None
    if cadence == "weekly":
        end = start + timedelta(days=7)
    else:
        end = start + timedelta(days=1)
    return int(fire_at.timestamp()), int(end.timestamp())


def due_schedules(now_ts: int | None = None) -> list[dict]:
    """The recurring schedules that are due to fire right now.

    Only the ones that are enabled are looked at, and only the ones that
    have not fired in their window: a schedule that fired ten minutes ago
    is not due again until its next window.
    """
    now = _now_utc(now_ts)
    try:
        with db.db() as conn:
            ensure_schedules_schema(conn)
            rows = conn.execute(
                "SELECT id, template_id, cadence, hour_utc, enabled, project_key, "
                "custom_note, last_run_at, created_at FROM taskflow_schedules "
                "WHERE enabled = 1").fetchall()
    except sqlite3.Error:
        return []
    out: list[dict] = []
    for row in rows:
        schedule = _schedule_row(row)
        window = _window_of(schedule, now)
        if window is None:
            continue
        start, end = window
        last = schedule.get("last_run_at")
        if last is not None and int(last) >= start:
            # It already fired in this window.
            continue
        schedule["window_start"] = start
        schedule["window_end"] = end
        out.append(schedule)
    return out


def _claim_schedule(schedule_id: int, window_start: int, stamp: int) -> bool:
    """Take the window of a schedule, once.

    The claim is the update itself: it only happens when the schedule has
    not fired in this window, so two ticks (or two machines on the same
    database) cannot start the same run twice.
    """
    try:
        with db.db() as conn:
            ensure_schedules_schema(conn)
            cur = conn.execute(
                "UPDATE taskflow_schedules SET last_run_at = ? "
                "WHERE id = ? AND (last_run_at IS NULL OR last_run_at < ?)",
                (stamp, schedule_id, window_start))
            return (cur.rowcount or 0) > 0
    except sqlite3.Error:
        return False


def fire_due_schedules(now_ts: int | None = None) -> list[dict]:
    """Start the runs of the schedules that are due, and say which ones.

    Every run that starts here is a run of the library: the template, the
    project and the note of the schedule are the ones of the click.
    """
    now = _now_utc(now_ts)
    stamp = int(now.timestamp())
    out: list[dict] = []
    for schedule in due_schedules(stamp):
        schedule_id = int(schedule.get("id") or 0)
        window_start = int(schedule.get("window_start") or 0)
        template = get_taskflow(schedule.get("template_id"))
        if template is None:
            # The playbook is not in the library any more. The window is
            # claimed anyway, so the tick does not look at it again every
            # thirty seconds.
            _claim_schedule(schedule_id, window_start, stamp)
            continue
        if not _claim_schedule(schedule_id, window_start, stamp):
            # Somebody else took the window.
            continue
        try:
            run = create_run(template, project_key=schedule.get("project_key"),
                             custom_note=str(schedule.get("custom_note") or ""))
        except (sqlite3.Error, TaskFlowError):
            # The database said no, or the safety policy of the machine
            # does not let the agents write: the window is claimed anyway,
            # so the tick does not look at it again every thirty seconds.
            continue
        run["schedule_id"] = schedule_id
        out.append(run)
    return out


def _runner_timeout() -> float:
    """How long one run may wait for its provider.

    ``OPS_TASKFLOW_TIMEOUT`` overrides it; anything that is not a positive
    number falls back to two minutes, and nothing waits longer than a
    quarter of an hour (the tick of the scheduler must not be stuck).
    """
    raw = (os.environ.get("OPS_TASKFLOW_TIMEOUT") or "").strip()
    try:
        value = float(raw)
    except ValueError:
        return 120.0
    if not value > 0:
        return 120.0
    return min(value, 900.0)


def _dry_summary(run: dict) -> str:
    """What a run says when there is no model to say it.

    The steps of the playbook are the plan; a machine without a key
    prepared it but could not run it. The person reads that, and knows
    what the playbook was going to do.
    """
    steps = run.get("steps") or []
    lines: list[str] = []
    for index, step in enumerate(steps, start=1):
        lines.append(f"{index}. {step}")
    body = "\n".join(lines) if lines else "(the playbook has no steps)"
    return ("The playbook was prepared but not executed: no AI provider is "
            "configured on this machine. The steps it was going to run:\n" + body)


def _ask_the_brain(prompt: str, run: dict):
    """Ask the brain of the machine, with a deadline.

    The deadline matters: the tick of the scheduler is one thread, and a
    call that never returns would stop every other job of the app.
    """
    from . import brain

    timeout = _runner_timeout()
    try:
        import concurrent.futures as cf
    except ImportError:  # pragma: no cover - the stdlib always has it
        return brain.ask(prompt, project_key=run.get("project_key"))
    ex = cf.ThreadPoolExecutor(max_workers=1)
    try:
        future = ex.submit(brain.ask, prompt, project_key=run.get("project_key"))
        return future.result(timeout=timeout)
    except cf.TimeoutError:
        raise TimeoutError(
            f"the provider did not answer within {timeout:g}s, so the run did not finish"
        ) from None
    finally:
        ex.shutdown(wait=False, cancel_futures=True)


def _default_runner(prompt: str, run: dict) -> dict:
    """The runner of the app: the brain of the machine, or a dry run.

    A machine without a key (or with a provider that cannot answer) does
    not crash: the run is marked as failed with the reason written down,
    and its summary says what the playbook was going to do. A run that
    did not happen is never written down as a run that did.
    """
    from . import brain

    try:
        provider = brain.resolve_provider()
    except Exception as exc:
        return {"summary": _dry_summary(run),
                "error": str(exc) or "the provider could not be resolved"}
    name = str(getattr(provider, "name", "") or "")
    if not name or name == "mock":
        # The mock provider answers without a model: it is the floor of the
        # app, not a real answer. Never write it down as one.
        return {"summary": _dry_summary(run),
                "error": "no AI provider is configured: the playbook was prepared "
                         "but not sent to a model"}
    try:
        answer = _ask_the_brain(prompt, run)
    except Exception as exc:
        return {"summary": _dry_summary(run),
                "error": str(exc) or "the provider did not answer"}
    text = str(getattr(answer, "answer", "") or "").strip()
    if not text:
        return {"summary": _dry_summary(run),
                "error": "the provider answered with nothing"}
    return {"summary": text}


def _call_runner(runner, prompt: str, run: dict):
    """Call the runner of a run.

    A runner takes the prompt of the run, and the run with it when it
    wants it: the two are both given, and a runner that only wants the
    prompt is called with the prompt alone.
    """
    try:
        params = [p for p in inspect.signature(runner).parameters.values()
                  if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
        takes_run = len(params) >= 2
    except (TypeError, ValueError):
        takes_run = True
    if takes_run:
        return runner(prompt, run)
    return runner(prompt)


def _reading_of(result: Any) -> tuple[str, str]:
    """What a runner said: the summary of the run, and the error (if any).

    A runner may answer with a text, or with an object that carries the
    summary and the reason it could not do the work.
    """
    if result is None:
        return "", ""
    if isinstance(result, str):
        return result.strip(), ""
    if isinstance(result, dict):
        error = str(result.get("error") or "").strip()
        summary = ""
        for key in ("summary", "output", "text", "answer"):
            value = result.get(key)
            if isinstance(value, str) and value.strip():
                summary = value.strip()
                break
        if not summary:
            try:
                summary = json.dumps(result, ensure_ascii=False)
            except (TypeError, ValueError):
                summary = str(result)
        return summary, error
    return str(result).strip(), ""


def _update_run(run_id: int, **fields: Any) -> None:
    """Write down a change in the life of a run."""
    if not run_id:
        return
    names = [name for name in fields
             if name in ("status", "output_summary", "error_message",
                         "started_at", "finished_at")]
    if not names:
        return
    sets = ", ".join(name + " = ?" for name in names)
    params: list[Any] = [fields[name] for name in names] + [run_id]
    try:
        with db.db() as conn:
            ensure_schema(conn)
            conn.execute("UPDATE taskflow_runs SET " + sets + " WHERE id = ?", params)
    except sqlite3.Error:
        pass


def _claim_run(run_id: int, started: int) -> bool:
    """Take a run of the queue, once.

    The claim is the update itself: it only happens when the run is still
    queued, so the tick of the scheduler and a cycle asked for by the
    person cannot work on the same run at the same time.
    """
    try:
        with db.db() as conn:
            ensure_schema(conn)
            cur = conn.execute(
                "UPDATE taskflow_runs SET status = ?, started_at = ?, "
                "finished_at = NULL, error_message = NULL "
                "WHERE id = ? AND status = ?", (RUNNING, started, run_id, QUEUED))
            return (cur.rowcount or 0) > 0
    except sqlite3.Error:
        return False


def _run_of(row: sqlite3.Row) -> dict:
    """A row of the table of the runs, as the executor reads it."""
    try:
        steps = json.loads(row["steps"] or "[]")
    except (TypeError, ValueError):
        steps = []
    if not isinstance(steps, list):
        steps = []
    return dict(
        run_id=int(row["id"]),
        template_id=str(row["template_id"] or ""),
        project_key=str(row["project_key"]) if row["project_key"] else None,
        custom_note=str(row["custom_note"] or ""),
        status=str(row["status"] or QUEUED),
        steps=[str(step) for step in steps],
        prompt=str(row["prompt"] or ""),
        created_at=int(row["created_at"] or 0),
    )


def execute_queued_runs(limit: int = 3, runner_fn=None) -> list[dict]:
    """Run the runs that are waiting in the queue, and say how they went.

    A run is taken, marked as running, executed (the prompt of the
    playbook) and marked as completed with what it said, or as failed
    with the reason why it could not be done. A run that cannot be
    executed is a failed run with the reason written down: it is never a
    crash of the server, and never a run that says it worked when it did
    not.

    ``runner_fn`` replaces the brain of the machine (the tests use it to
    run without a provider). It takes the prompt of the run, and the run
    with it when it wants it.
    """
    try:
        count = int(limit)
    except (TypeError, ValueError):
        count = 3
    count = max(1, min(count, 20))
    try:
        with db.db() as conn:
            ensure_schema(conn)
            rows = conn.execute(
                "SELECT id, template_id, project_key, custom_note, status, steps, "
                "prompt, created_at FROM taskflow_runs WHERE status = ? "
                "ORDER BY id ASC LIMIT ?", (QUEUED, count)).fetchall()
    except sqlite3.Error:
        return []
    runner = runner_fn if runner_fn is not None else _default_runner
    out: list[dict] = []
    for row in rows:
        done = _execute_run(_run_of(row), runner)
        if done is not None:
            out.append(done)
    return out


def _execute_run(run: dict, runner) -> dict | None:
    """One run, from the queue to its end.

    ``None`` when the run was not claimed: somebody else took it (the tick
    of the scheduler and the cycle of the person can cross).
    """
    run_id = int(run.get("run_id") or 0)
    started = int(time.time())
    if not _claim_run(run_id, started):
        return None
    prompt = str(run.get("prompt") or "")
    try:
        result = _call_runner(runner, prompt, run)
    except Exception as exc:
        message = str(exc) or exc.__class__.__name__
        finished = int(time.time())
        _update_run(run_id, status=FAILED, error_message=message[:MAX_SUMMARY],
                    finished_at=finished)
        return dict(run_id=run_id, status=FAILED, error_message=message[:MAX_SUMMARY],
                    output_summary="", started_at=started, finished_at=finished)
    summary, error = _reading_of(result)
    finished = int(time.time())
    if error:
        _update_run(run_id, status=FAILED, error_message=error[:MAX_SUMMARY],
                    output_summary=summary[:MAX_SUMMARY], finished_at=finished)
        return dict(run_id=run_id, status=FAILED, error_message=error[:MAX_SUMMARY],
                    output_summary=summary[:MAX_SUMMARY], started_at=started,
                    finished_at=finished)
    _update_run(run_id, status=COMPLETED, output_summary=summary[:MAX_SUMMARY],
                error_message="", finished_at=finished)
    return dict(run_id=run_id, status=COMPLETED, error_message="",
                output_summary=summary[:MAX_SUMMARY], started_at=started,
                finished_at=finished)

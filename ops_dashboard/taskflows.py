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

import json
import re
import sqlite3
import time
from dataclasses import dataclass
from typing import Any

from . import db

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
# record, and the agents of the project pick it up.
QUEUED = "queued"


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
    database that was made before the migration existed.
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
        "  created_at INTEGER NOT NULL)")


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
    """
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
                "created_at FROM taskflow_runs ORDER BY id DESC LIMIT ?",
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
            created_at=int(row["created_at"] or 0),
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

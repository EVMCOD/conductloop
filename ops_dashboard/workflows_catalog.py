"""The catalog of business workflows (/workflows): the ready-made agents.

A workflow is a prompt with a form in front of it. The person fills the
fields, the server writes the prompt, and the person takes it where they
want it (the chat, a copy, a document). Nothing is sent anywhere: the
catalog is static text, and the prompt never leaves the computer until the
person carries it.

Every workflow has the same shape, so a new one is a new entry and nothing
else: the page, the API and the tests do not change.

    id                 the name in the URL (lead_prospector)
    category           the family it belongs to (sales, marketing, ops, product)
    title_en / _es     the name of the workflow, in both languages
    description_en/es  what it does, in both languages
    inputs             the fields of the form: name, label, placeholder, required
    prompt_template    the prompt the fields are poured into
    target_route       where the result usually goes (/leads), or nothing

The helpers are the three doors of the catalog: the list (with a category
and a search), one workflow by its id, and the prompt of a workflow with its
fields filled in.

    from .workflows_catalog import list_workflows, render_workflow_prompt
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# The families of the catalog. Every workflow belongs to one of them: the
# pills of the page are these, and a workflow of a new family is one line
# more here.
CATEGORIES: tuple[str, ...] = ("sales", "marketing", "ops", "product")

# The placeholder of a field in a prompt: the name of the field between
# braces. Only a name that looks like a name is a placeholder, so a prompt
# can talk about JSON without the writer tripping over it.
_PLACEHOLDER = re.compile(r"[{]([A-Za-z_][A-Za-z0-9_]*)[}]")

# What an empty optional field says in the prompt. It is better than an
# empty line: the agent knows the field was not filled in.
_NOT_SPECIFIED = "(not specified)"


class WorkflowError(Exception):
    """Something is wrong with a workflow: it is not there, or a field is missing."""

    code = "workflow_error"

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code


class UnknownWorkflow(WorkflowError):
    """There is no workflow with that id."""

    code = "not_found"


class MissingInputs(WorkflowError):
    """A field the workflow needs was not filled in."""

    code = "missing_inputs"

    def __init__(self, fields: list[str]) -> None:
        self.fields = list(fields)
        super().__init__(
            "these fields are required: " + ", ".join(self.fields),
            code="missing_inputs",
        )


@dataclass(frozen=True)
class WorkflowInput:
    """One field of the form of a workflow."""

    name: str
    label_en: str
    label_es: str
    placeholder_en: str
    placeholder_es: str
    required: bool = True

    def label(self, locale: str = "en") -> str:
        return self.label_es if _is_spanish(locale) else self.label_en

    def placeholder(self, locale: str = "en") -> str:
        return self.placeholder_es if _is_spanish(locale) else self.placeholder_en

    def to_dict(self, locale: str = "en") -> dict:
        """The field as the API sends it: both languages, so the page can
        repaint itself when the person changes the language."""
        return {
            "name": self.name,
            "label": self.label(locale),
            "label_en": self.label_en,
            "label_es": self.label_es,
            "placeholder": self.placeholder(locale),
            "placeholder_en": self.placeholder_en,
            "placeholder_es": self.placeholder_es,
            "required": self.required,
        }


@dataclass(frozen=True)
class Workflow:
    """One workflow of the catalog."""

    id: str
    category: str
    title_en: str
    title_es: str
    description_en: str
    description_es: str
    inputs: tuple[WorkflowInput, ...]
    prompt_template: str
    target_route: str | None = None

    def title(self, locale: str = "en") -> str:
        return self.title_es if _is_spanish(locale) else self.title_en

    def description(self, locale: str = "en") -> str:
        return self.description_es if _is_spanish(locale) else self.description_en

    def required_fields(self) -> list[str]:
        """The names of the fields the workflow cannot do without."""
        return [i.name for i in self.inputs if i.required]

    def to_dict(self, locale: str = "en") -> dict:
        """The workflow as the API sends it."""
        return {
            "id": self.id,
            "category": self.category,
            "title": self.title(locale),
            "title_en": self.title_en,
            "title_es": self.title_es,
            "description": self.description(locale),
            "description_en": self.description_en,
            "description_es": self.description_es,
            "inputs": [i.to_dict(locale) for i in self.inputs],
            "required": self.required_fields(),
            "target_route": self.target_route,
        }


def _is_spanish(locale: str) -> bool:
    return str(locale or "").strip().lower().startswith("es")


# ── the catalog: the seven workflows of Sales & Clients ────────────────────
# The first family of the catalog. The other three (marketing, ops, product)
# are empty on purpose: the pills are there, and the families fill up as the
# workflows are written.

WORKFLOWS: tuple[Workflow, ...] = (
    Workflow(
        id="lead_prospector",
        category="sales",
        title_en="Client Prospector by ICP",
        title_es="Buscador de clientes por ICP",
        description_en="Find the companies that fit your ideal customer profile, and write the first message for each one.",
        description_es="Encuentra las empresas que encajan con tu cliente ideal y escribe el primer mensaje para cada una.",
        inputs=(
            WorkflowInput(
                name="icp",
                label_en="Ideal customer profile",
                label_es="Cliente ideal",
                placeholder_en="e.g. agencies of 50-200 people that sell software services",
                placeholder_es="p. ej. agencias de 50-200 personas que venden servicios de software",
                required=True,
            ),
            WorkflowInput(
                name="market",
                label_en="Market or sector",
                label_es="Mercado o sector",
                placeholder_en="e.g. healthcare software in Europe",
                placeholder_es="p. ej. software de salud en Europa",
                required=False,
            ),
            WorkflowInput(
                name="volume",
                label_en="How many prospects",
                label_es="Cuántos prospectos",
                placeholder_en="e.g. 10",
                placeholder_es="p. ej. 10",
                required=False,
            ),
            WorkflowInput(
                name="sources",
                label_en="Where to look",
                label_es="Dónde buscar",
                placeholder_en="e.g. directories, job boards, conference lists",
                placeholder_es="p. ej. directorios, bolsas de empleo, listas de conferencias",
                required=False,
            ),
        ),
        prompt_template=(
            "You are a prospecting agent. Find companies in the {market} market that fit this "
            "ideal customer profile:\n\n"
            "{icp}\n\n"
            "Where to look: {sources}\n\n"
            "How many prospects: {volume}\n\n"
            "For every prospect write:\n"
            "- Company name and website\n"
            "- Size (number of people) and sector\n"
            "- Why it fits the profile, in one sentence\n"
            "- The first message you would send: a subject line and three lines\n"
            "- The contact you would start from, only when you are sure of it\n\n"
            "Rules: never invent a company, a contact or a number. When you are not sure of a "
            "fact, write \"unknown\" and keep going. Return a table with one row per prospect, "
            "the clearest prospects first."
        ),
        target_route="/leads",
    ),
    Workflow(
        id="outreach_drafter",
        category="sales",
        title_en="Personalized Outreach Drafter",
        title_es="Redactor de contacto personalizado",
        description_en="Write one message that sounds like it was written for that prospect, not for everybody.",
        description_es="Escribe un mensaje que suene escrito para ese prospecto, no para todo el mundo.",
        inputs=(
            WorkflowInput(
                name="prospect",
                label_en="Prospect (name and company)",
                label_es="Prospecto (nombre y empresa)",
                placeholder_en="e.g. Alex Turner, Northwind",
                placeholder_es="p. ej. Alex Turner, Northwind",
                required=True,
            ),
            WorkflowInput(
                name="context",
                label_en="What you know about them",
                label_es="Lo que sabes de ellos",
                placeholder_en="e.g. they run the same stack and grew 30% this year",
                placeholder_es="p. ej. usan el mismo stack y crecieron un 30% este año",
                required=False,
            ),
            WorkflowInput(
                name="angle",
                label_en="What you want to propose",
                label_es="Lo que quieres proponer",
                placeholder_en="e.g. a two-week pilot to cut their reporting time",
                placeholder_es="p. ej. un piloto de dos semanas para reducir su tiempo de informes",
                required=False,
            ),
            WorkflowInput(
                name="tone",
                label_en="Tone",
                label_es="Tono",
                placeholder_en="e.g. direct and friendly",
                placeholder_es="p. ej. directo y cordial",
                required=False,
            ),
        ),
        prompt_template=(
            "You are an outreach agent. Write one personalized message to {prospect}.\n\n"
            "What I know about them:\n{context}\n\n"
            "What I want to propose:\n{angle}\n\n"
            "Tone: {tone}\n\n"
            "Rules: one message, under 150 words, with a subject line. Use the facts I gave you "
            "and nothing else. Do not invent a case study, a number or a name. If I gave you no "
            "context, write the message anyway, but keep it short and true."
        ),
        target_route="/leads",
    ),
    Workflow(
        id="followup_bot",
        category="sales",
        title_en="Automatic Follow-Up Drafter",
        title_es="Redactor de seguimiento automático",
        description_en="A deal that went quiet: the next message, and whether it is still worth writing.",
        description_es="Una operación que se enfrió: el siguiente mensaje, y si todavía vale la pena escribirlo.",
        inputs=(
            WorkflowInput(
                name="thread",
                label_en="The last exchange (yours and theirs)",
                label_es="El último intercambio (tuyo y el suyo)",
                placeholder_en="e.g. I sent the proposal on Monday, they read it and did not answer",
                placeholder_es="p. ej. envié la propuesta el lunes, la leyó y no contestó",
                required=True,
            ),
            WorkflowInput(
                name="days",
                label_en="Days since the last contact",
                label_es="Días desde el último contacto",
                placeholder_en="e.g. 9",
                placeholder_es="p. ej. 9",
                required=False,
            ),
            WorkflowInput(
                name="goal",
                label_en="What you want to happen next",
                label_es="Lo que quieres que pase después",
                placeholder_en="e.g. a call next week",
                placeholder_es="p. ej. una llamada la semana que viene",
                required=False,
            ),
            WorkflowInput(
                name="tone",
                label_en="Tone",
                label_es="Tono",
                placeholder_en="e.g. light, no pressure",
                placeholder_es="p. ej. ligero, sin presionar",
                required=False,
            ),
        ),
        prompt_template=(
            "You are a follow-up agent. A deal went quiet.\n\n"
            "The last exchange:\n{thread}\n\n"
            "Days since the last contact: {days}\n"
            "What I want to happen next: {goal}\n"
            "Tone: {tone}\n\n"
            "First, answer in two lines: is this still worth a message, and why. Then write the "
            "message: under 90 words, no pressure, one clear ask, and a reply that is easy to give. "
            "Do not invent a deadline, a discount or a new fact."
        ),
        target_route="/leads",
    ),
    Workflow(
        id="email_triage",
        category="sales",
        title_en="Inbox Triage & Reply Drafts",
        title_es="Triaje del buzón y borradores de respuesta",
        description_en="Sort the inbox into what needs an answer today and what can wait, and write the replies.",
        description_es="Ordena el buzón entre lo que necesita respuesta hoy y lo que puede esperar, y escribe las respuestas.",
        inputs=(
            WorkflowInput(
                name="inbox",
                label_en="The messages to triage",
                label_es="Los mensajes que hay que ordenar",
                placeholder_en="paste the list of messages: sender, subject, date, first lines",
                placeholder_es="pega la lista: remitente, asunto, fecha, primeras líneas",
                required=True,
            ),
            WorkflowInput(
                name="focus",
                label_en="What matters most this week",
                label_es="Lo que más importa esta semana",
                placeholder_en="e.g. renewals and angry customers",
                placeholder_es="p. ej. renovaciones y clientes enfadados",
                required=False,
            ),
        ),
        prompt_template=(
            "You are an inbox agent. Triage the messages below.\n\n"
            "{inbox}\n\n"
            "What matters most this week: {focus}\n\n"
            "Sort every message into exactly one of these four buckets:\n"
            "- answer today (it waits on me)\n"
            "- answer this week\n"
            "- delegate (somebody else owns it)\n"
            "- ignore (no answer needed)\n\n"
            "For each message write one line of reason. Then, for the messages that wait on me, "
            "write the reply I would send: short, concrete, and with the next step in it. Do not "
            "promise a date, a price or a delivery that I did not give you."
        ),
        target_route="/leads",
    ),
    Workflow(
        id="meeting_prep",
        category="sales",
        title_en="Client Meeting Prep Dossier",
        title_es="Dossier de preparación de reunión",
        description_en="Walk into the meeting knowing what they care about, what is open, and what to ask.",
        description_es="Entra a la reunión sabiendo qué les importa, qué está abierto y qué preguntar.",
        inputs=(
            WorkflowInput(
                name="client",
                label_en="Client (company and people)",
                label_es="Cliente (empresa y personas)",
                placeholder_en="e.g. Northwind, the operations lead and the CFO",
                placeholder_es="p. ej. Northwind, la responsable de operaciones y el director financiero",
                required=True,
            ),
            WorkflowInput(
                name="context",
                label_en="What you know about them",
                label_es="Lo que sabes de ellos",
                placeholder_en="e.g. they signed last year and use it for weekly reports",
                placeholder_es="p. ej. firmaron el año pasado y lo usan para informes semanales",
                required=False,
            ),
            WorkflowInput(
                name="agenda",
                label_en="The agenda of the meeting",
                label_es="La agenda de la reunión",
                placeholder_en="e.g. renewal, a second team, the migration",
                placeholder_es="p. ej. renovación, un segundo equipo, la migración",
                required=False,
            ),
            WorkflowInput(
                name="goals",
                label_en="What you want to achieve",
                label_es="Lo que quieres conseguir",
                placeholder_en="e.g. a decision on the renewal before the quarter ends",
                placeholder_es="p. ej. una decisión sobre la renovación antes de que acabe el trimestre",
                required=False,
            ),
        ),
        prompt_template=(
            "You are a meeting-prep agent. Prepare the dossier for the meeting with {client}.\n\n"
            "What I know about them:\n{context}\n\n"
            "The agenda:\n{agenda}\n\n"
            "What I want to achieve:\n{goals}\n\n"
            "The dossier has these parts:\n"
            "- Who they are and what they care about (only from what I gave you)\n"
            "- The history with us, and what is still open\n"
            "- The three questions I should ask, and why each one matters\n"
            "- The three things I should say, in the order I should say them\n"
            "- The decision I want out of the meeting, and what to do if the answer is no\n\n"
            "Mark clearly anything you do not know, instead of filling the gap yourself."
        ),
        target_route="/leads",
    ),
    Workflow(
        id="proposal_generator",
        category="sales",
        title_en="Commercial Proposal Generator",
        title_es="Generador de propuestas comerciales",
        description_en="A proposal you can send: scope, deliverables, timeline, price and the assumptions.",
        description_es="Una propuesta que se puede enviar: alcance, entregables, plazos, precio y supuestos.",
        inputs=(
            WorkflowInput(
                name="client",
                label_en="Client",
                label_es="Cliente",
                placeholder_en="e.g. Northwind",
                placeholder_es="p. ej. Northwind",
                required=True,
            ),
            WorkflowInput(
                name="scope",
                label_en="Scope of the work",
                label_es="Alcance del trabajo",
                placeholder_en="e.g. the migration, the integration and the training of two teams",
                placeholder_es="p. ej. la migración, la integración y la formación de dos equipos",
                required=True,
            ),
            WorkflowInput(
                name="price",
                label_en="Price and conditions",
                label_es="Precio y condiciones",
                placeholder_en="e.g. 12,000 EUR, paid in three parts, 30 days",
                placeholder_es="p. ej. 12.000 EUR, en tres partes, a 30 días",
                required=False,
            ),
            WorkflowInput(
                name="timeline",
                label_en="Timeline",
                label_es="Plazos",
                placeholder_en="e.g. six weeks from the kickoff",
                placeholder_es="p. ej. seis semanas desde la reunión de inicio",
                required=False,
            ),
            WorkflowInput(
                name="validity",
                label_en="Valid until",
                label_es="Válida hasta",
                placeholder_en="e.g. the end of the month",
                placeholder_es="p. ej. fin de mes",
                required=False,
            ),
        ),
        prompt_template=(
            "You are a proposal agent. Write the commercial proposal for {client}.\n\n"
            "Scope of the work:\n{scope}\n\n"
            "Price and conditions:\n{price}\n\n"
            "Timeline:\n{timeline}\n\n"
            "The proposal has these parts, in this order:\n"
            "1. One paragraph: the situation of the client and what the work changes.\n"
            "2. The scope: the things that are included, and the things that are not.\n"
            "3. The deliverables: what the client has at the end of each phase.\n"
            "4. The timeline, with the phases and who does what.\n"
            "5. The price, with the conditions of payment.\n"
            "6. The assumptions this proposal rests on.\n"
            "7. The next step: what we need from them, and by when.\n\n"
            "Valid until: {validity}\n\n"
            "Rules: write the price exactly as I gave it, never a number of your own. Keep every "
            "promise I did not make out of the proposal, and put it in the assumptions instead."
        ),
        target_route="/leads",
    ),
    Workflow(
        id="churn_detector",
        category="sales",
        title_en="At-Risk Client & Support Detector",
        title_es="Detector de clientes en riesgo y de soporte",
        description_en="Read the signals of every client, and say who to call today and why.",
        description_es="Lee las señales de cada cliente, y di a quién hay que llamar hoy y por qué.",
        inputs=(
            WorkflowInput(
                name="clients",
                label_en="The clients (name, plan, last activity, open tickets)",
                label_es="Los clientes (nombre, plan, última actividad, tickets abiertos)",
                placeholder_en="paste one client per line",
                placeholder_es="pega un cliente por línea",
                required=True,
            ),
            WorkflowInput(
                name="signals",
                label_en="Other signals you have",
                label_es="Otras señales que tengas",
                placeholder_en="e.g. two support tickets last week, no login for 30 days",
                placeholder_es="p. ej. dos tickets de soporte la semana pasada, sin login desde hace 30 días",
                required=False,
            ),
            WorkflowInput(
                name="period",
                label_en="The period to look at",
                label_es="El periodo que miramos",
                placeholder_en="e.g. the last 90 days",
                placeholder_es="p. ej. los últimos 90 días",
                required=False,
            ),
        ),
        prompt_template=(
            "You are a retention agent. Read the clients below and find the ones who are about "
            "to leave.\n\n"
            "The clients:\n{clients}\n\n"
            "Other signals:\n{signals}\n\n"
            "The period: {period}\n\n"
            "For every client at risk write:\n"
            "- The client and the risk level (high, medium, low)\n"
            "- The signals you saw, each one named\n"
            "- Why it matters, in one sentence\n"
            "- The action I should take this week, and who should take it\n\n"
            "Then give me the short list: the three clients to call today, in order, and the one "
            "thing to say to each. Rules: use only the signals I gave you, mark anything you had "
            "to assume, and never call a client at risk without naming at least one signal."
        ),
        target_route="/leads",
    ),
)

# The catalog by id: the lookup of a workflow does not walk the list.
_BY_ID: dict[str, Workflow] = {w.id: w for w in WORKFLOWS}


# ── the helpers ────────────────────────────────────────────────────────────

def list_workflows(category: str | None = None, q: str | None = None) -> list[Workflow]:
    """The workflows of the catalog, in the order they are shown.

    ``category`` narrows the list to one family and ``q`` searches the name,
    the description and the id of the workflows, in both languages. The
    search is what the person types, so it is compared in lower case and the
    words around it do not matter.
    """
    out = list(WORKFLOWS)
    if category:
        wanted = str(category).strip().lower()
        out = [w for w in out if w.category == wanted]
    query = str(q or "").strip().lower()
    if query:
        out = [w for w in out if _matches(w, query)]
    return out


def _matches(workflow: Workflow, query: str) -> bool:
    """Does this workflow answer the search? The name, the description and
    the id are searched, in both languages: the person searches for what
    they read, not for the language the catalog was written in."""
    haystack = " ".join([
        workflow.id,
        workflow.category,
        workflow.title_en,
        workflow.title_es,
        workflow.description_en,
        workflow.description_es,
    ]).lower()
    return query in haystack


def get_workflow(workflow_id: str) -> Workflow | None:
    """The workflow with that id, or None when there is none."""
    return _BY_ID.get(str(workflow_id or "").strip())


def workflow_counts() -> dict[str, int]:
    """How many workflows there are in each family (and in total)."""
    counts: dict[str, int] = {category: 0 for category in CATEGORIES}
    for workflow in WORKFLOWS:
        counts[workflow.category] = counts.get(workflow.category, 0) + 1
    counts["all"] = len(WORKFLOWS)
    return counts


def render_workflow_prompt(workflow_id: str, values: dict | None = None) -> str:
    """The prompt of a workflow, with its fields filled in.

    The fields that are required have to be there: a workflow without them
    would write a prompt about nothing, so a missing one is refused
    (:class:`MissingInputs`). An unknown id is refused too
    (:class:`UnknownWorkflow`).

    The prompt that comes out is clean: no empty lines where a field was
    left out, and no leftover placeholder.
    """
    workflow = get_workflow(workflow_id)
    if workflow is None:
        raise UnknownWorkflow("there is no workflow called " + repr(workflow_id))
    given = {str(k): v for k, v in (values or {}).items()}
    missing = [
        field.name
        for field in workflow.inputs
        if field.required and not str(given.get(field.name) or "").strip()
    ]
    if missing:
        raise MissingInputs(missing)
    rendered = _PLACEHOLDER.sub(lambda m: _value_for(given, m.group(1)), workflow.prompt_template)
    return _tidy(rendered)


def _value_for(given: dict, name: str) -> str:
    """What a placeholder becomes: the value of the field, or the words that
    say the field was left empty."""
    value = str(given.get(name) or "").strip()
    return value if value else _NOT_SPECIFIED


def _tidy(text: str) -> str:
    """The prompt as it should be read: no trailing spaces, no hole where a
    field was empty, and one empty line between the parts."""
    lines = [line.rstrip() for line in text.splitlines()]
    out: list[str] = []
    for line in lines:
        if not line and out and not out[-1]:
            continue
        out.append(line)
    return "\n".join(out).strip()

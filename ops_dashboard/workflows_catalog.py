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

The catalog holds twenty workflows in four families: seven of Sales &
Clients, five of Marketing & Content, four of Admin & Operations and four
of Product & Business.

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


# ── the catalog: the twenty workflows of the four families ─────────────────
# Four families: the seven of Sales & Clients, the five of Marketing &
# Content, the four of Admin & Operations and the four of Product &
# Business. Inside a family the order is the order of the day: the workflow
# that a person needs first is the first one of its family.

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
    # ── Marketing & Content ────────────────────────────────────────────────
    Workflow(
        id="content_factory",
        category="marketing",
        title_en="Content Factory for LinkedIn, X & Newsletter",
        title_es="Fábrica de contenido para LinkedIn, X y newsletter",
        description_en="One idea, three formats: the post for LinkedIn, the thread for X and the newsletter that sends it.",
        description_es="Una idea, tres formatos: la publicación de LinkedIn, el hilo de X y el newsletter que lo manda.",
        inputs=(
            WorkflowInput(
                name="idea",
                label_en="The idea or the raw material",
                label_es="La idea o la materia prima",
                placeholder_en="e.g. how we cut the reporting time of a team in half",
                placeholder_es="p. ej. cómo redujimos a la mitad el tiempo de informes de un equipo",
                required=True,
            ),
            WorkflowInput(
                name="audience",
                label_en="Who it is for",
                label_es="Para quién es",
                placeholder_en="e.g. operations managers of mid-sized service companies",
                placeholder_es="p. ej. responsables de operaciones de empresas de servicios medianas",
                required=False,
            ),
            WorkflowInput(
                name="channels",
                label_en="Which formats to write",
                label_es="Qué formatos quieres",
                placeholder_en="e.g. LinkedIn post, X thread, newsletter",
                placeholder_es="p. ej. publicación de LinkedIn, hilo de X, newsletter",
                required=False,
            ),
            WorkflowInput(
                name="voice",
                label_en="Tone of voice",
                label_es="Tono de voz",
                placeholder_en="e.g. plain, no jargon, one idea per paragraph",
                placeholder_es="p. ej. claro, sin jerga, una idea por párrafo",
                required=False,
            ),
            WorkflowInput(
                name="proof",
                label_en="Proof you can use",
                label_es="Pruebas que puedes usar",
                placeholder_en="e.g. two quotes from clients and one number",
                placeholder_es="p. ej. dos citas de clientes y una cifra",
                required=False,
            ),
        ),
        prompt_template=(
            "You are a content agent. Turn one idea into the pieces of {channels}.\n\n"
            "The idea:\n{idea}\n\n"
            "Who it is for:\n{audience}\n\n"
            "Tone of voice:\n{voice}\n\n"
            "Proof you can use:\n{proof}\n\n"
            "Write every piece with:\n"
            "- A first line that stops the scroll, and says what the piece is about\n"
            "- The idea itself: three short lines for a post, five for a thread\n"
            "- The proof I gave you, quoted and with the source it comes from\n"
            "- One closing line that says what to do next\n\n"
            "Rules: use only the facts I gave you, and never write a number, a quote "
            "or a result that is not there. Write in the language I wrote the idea "
            "in. Mark as \"unknown\" what you would need and do not have, and carry "
            "the same idea in every piece without repeating the same sentence twice."
        ),
    ),
    Workflow(
        id="competitor_radar",
        category="marketing",
        title_en="Competitor & Pricing Radar",
        title_es="Radar de competidores y precios",
        description_en="Watch what the competitors say and charge, and say what it means for us.",
        description_es="Vigila lo que dicen y cobran los competidores, y di qué significa para nosotros.",
        inputs=(
            WorkflowInput(
                name="competitors",
                label_en="The competitors to watch",
                label_es="Los competidores que hay que vigilar",
                placeholder_en="e.g. three rivals we meet in deals",
                placeholder_es="p. ej. tres rivales con los que nos encontramos en operaciones",
                required=True,
            ),
            WorkflowInput(
                name="sources",
                label_en="Where to look",
                label_es="Dónde mirar",
                placeholder_en="e.g. their pricing pages, their changelogs and their posts",
                placeholder_es="p. ej. sus páginas de precios, sus changelogs y sus publicaciones",
                required=False,
            ),
            WorkflowInput(
                name="period",
                label_en="The period to compare",
                label_es="El periodo a comparar",
                placeholder_en="e.g. the last 90 days",
                placeholder_es="p. ej. los últimos 90 días",
                required=False,
            ),
            WorkflowInput(
                name="our_position",
                label_en="Where we stand",
                label_es="Dónde estamos",
                placeholder_en="e.g. cheaper, but we take longer to onboard",
                placeholder_es="p. ej. más baratos, pero tardamos más en la incorporación",
                required=False,
            ),
        ),
        prompt_template=(
            "You are a competitive-intelligence agent. Read the competitors below and tell me "
            "what changed and what it means for us.\n\n"
            "The competitors:\n{competitors}\n\n"
            "Where to look:\n{sources}\n\n"
            "The period:\n{period}\n\n"
            "Where we stand:\n{our_position}\n\n"
            "For every competitor write:\n"
            "- The competitor and what I can see: message, price, packaging\n"
            "- What changed in the period, with the date when I know it\n"
            "- The threat it is for us: high, medium or low, and the reason\n"
            "- What we should do about it this month\n\n"
            "Then give me the three moves to make first, in order, and the one question I "
            "should answer before I trust any of this. Rules: never invent a price, a "
            "feature or a launch date; write \"unknown\" instead. Keep apart what you saw "
            "and what you infer, and say which is which."
        ),
    ),
    Workflow(
        id="seo_opportunities",
        category="marketing",
        title_en="SEO & Keyword Opportunity Finder",
        title_es="Buscador de oportunidades SEO y palabras clave",
        description_en="Find the searches you could win, the page to write for each one, and what it is worth.",
        description_es="Encuentra las búsquedas que podrías ganar, la página que escribes para cada una y cuánto valen.",
        inputs=(
            WorkflowInput(
                name="site",
                label_en="The site or the product",
                label_es="El sitio web o el producto",
                placeholder_en="e.g. the reporting tool for service companies",
                placeholder_es="p. ej. la herramienta de informes para empresas de servicios",
                required=True,
            ),
            WorkflowInput(
                name="market",
                label_en="Market and language",
                label_es="Mercado e idioma",
                placeholder_en="e.g. Spain, in Spanish",
                placeholder_es="p. ej. España, en español",
                required=False,
            ),
            WorkflowInput(
                name="goals",
                label_en="What matters most",
                label_es="Lo que más importa",
                placeholder_en="e.g. qualified leads for the demo",
                placeholder_es="p. ej. clientes cualificados para la demo",
                required=False,
            ),
            WorkflowInput(
                name="competitors",
                label_en="Who ranks today",
                label_es="Quién posiciona hoy",
                placeholder_en="e.g. two incumbents and one small rival",
                placeholder_es="p. ej. dos incumbentes y un rival pequeño",
                required=False,
            ),
        ),
        prompt_template=(
            "You are an SEO agent. Find the searches this site could win.\n\n"
            "The site or product:\n{site}\n\n"
            "Market and language:\n{market}\n\n"
            "What matters most:\n{goals}\n\n"
            "Who ranks today:\n{competitors}\n\n"
            "Give me a table with one row per keyword:\n"
            "- The keyword, in the language of the market\n"
            "- The intent behind it: to know, to compare, to buy, to do\n"
            "- How hard it looks to rank, and why\n"
            "- The page we would write for it: a new one, or a section of one we have\n"
            "- The angle that would make it ours\n\n"
            "Then the plan: the five pages to write first, in order, and for each one the "
            "question it has to answer and the two or three sections it needs. Close with "
            "the quick wins we can do this week without writing a single new page.\n\n"
            "Rules: do not invent a search volume or a difficulty score; write \"unknown\" "
            "and say what would be needed to know it. Write the keywords in the language "
            "of the market, and never promise a position."
        ),
    ),
    Workflow(
        id="mentions_monitor",
        category="marketing",
        title_en="Brand Mentions & Reviews Monitor",
        title_es="Monitor de menciones y reseñas de marca",
        description_en="Read what is being said about the brand, and say which mention deserves an answer today.",
        description_es="Lee lo que se dice de la marca, y di qué mención merece una respuesta hoy.",
        inputs=(
            WorkflowInput(
                name="mentions",
                label_en="The mentions and the reviews",
                label_es="Las menciones y las reseñas",
                placeholder_en="paste them: source, date, text, rating",
                placeholder_es="pega: fuente, fecha, texto, valoración",
                required=True,
            ),
            WorkflowInput(
                name="brand",
                label_en="The brand and what it does",
                label_es="La marca y qué hace",
                placeholder_en="e.g. a reporting tool for service companies",
                placeholder_es="p. ej. una herramienta de informes para empresas de servicios",
                required=False,
            ),
            WorkflowInput(
                name="channels",
                label_en="Where to watch",
                label_es="Dónde vigilar",
                placeholder_en="e.g. social mentions, review sites, support tickets",
                placeholder_es="p. ej. menciones sociales, webs de reseñas, tickets de soporte",
                required=False,
            ),
            WorkflowInput(
                name="voice",
                label_en="How we answer",
                label_es="Cómo respondemos",
                placeholder_en="e.g. calm, we admit what is true",
                placeholder_es="p. ej. tranquilo, admitimos lo que es cierto",
                required=False,
            ),
        ),
        prompt_template=(
            "You are a brand-monitoring agent. Read the mentions below and tell me which "
            "one deserves an answer today.\n\n"
            "The mentions:\n{mentions}\n\n"
            "The brand:\n{brand}\n\n"
            "Where to watch:\n{channels}\n\n"
            "How we answer:\n{voice}\n\n"
            "For every mention write:\n"
            "- The source, the date and what it says, in one line\n"
            "- The sentiment (positive, neutral, negative) and the urgency (high, medium, low)\n"
            "- Why it matters, and who it is about\n"
            "- The answer I would publish, or \"no answer needed\" and why\n\n"
            "Then give me the order of the work: the three mentions to answer today, the "
            "ones to watch, and the ones to leave alone. Rules: answer only what the "
            "mention really says, never promise a fix or a date, and mark the mentions "
            "where you had to guess the tone of the writer."
        ),
    ),
    Workflow(
        id="content_repurposer",
        category="marketing",
        title_en="Long-Form Content Repurposer",
        title_es="Reutilizador de contenido largo",
        description_en="Turn one long piece into a week of short posts, without repeating yourself.",
        description_es="Convierte un texto largo en una semana de publicaciones cortas, sin repetirte.",
        inputs=(
            WorkflowInput(
                name="source",
                label_en="The long piece",
                label_es="El texto largo",
                placeholder_en="paste the article, the transcript or the report",
                placeholder_es="pega el artículo, la transcripción o el informe",
                required=True,
            ),
            WorkflowInput(
                name="formats",
                label_en="Which pieces to write",
                label_es="Qué piezas escribir",
                placeholder_en="e.g. three LinkedIn posts, one X thread, one newsletter",
                placeholder_es="p. ej. tres publicaciones de LinkedIn, un hilo de X, un newsletter",
                required=False,
            ),
            WorkflowInput(
                name="goal",
                label_en="What we want to achieve",
                label_es="Lo que queremos conseguir",
                placeholder_en="e.g. sign-ups for the newsletter",
                placeholder_es="p. ej. altas en el newsletter",
                required=False,
            ),
            WorkflowInput(
                name="voice",
                label_en="Tone of voice",
                label_es="Tono de voz",
                placeholder_en="e.g. plain and practical",
                placeholder_es="p. ej. claro y práctico",
                required=False,
            ),
        ),
        prompt_template=(
            "You are a repurposing agent. Turn the long piece below into {formats}.\n\n"
            "The long piece:\n{source}\n\n"
            "What we want to achieve:\n{goal}\n\n"
            "Tone of voice:\n{voice}\n\n"
            "First, give me the key ideas of the piece in a numbered list: five at most, "
            "each one a sentence that could stand on its own.\n\n"
            "Then write every piece:\n"
            "- Its own opening line, different from the others\n"
            "- The idea it carries, and only that idea\n"
            "- The proof that is in the original text, with the same numbers\n"
            "- A closing line with the next step\n\n"
            "Finish with the order in which to publish them over the week, and the day "
            "you would leave free. Rules: never add a fact, a number or a quote that is "
            "not in the original text, keep the tone of the piece, and do not repeat the "
            "same sentence in two pieces."
        ),
    ),
    # ── Admin & Operations ─────────────────────────────────────────────────
    Workflow(
        id="invoice_extractor",
        category="ops",
        title_en="Invoice Extractor for Accounting (CSV)",
        title_es="Extractor de facturas para contabilidad (CSV)",
        description_en="Read the invoices and give back the rows the accountant needs, ready to import.",
        description_es="Lee las facturas y devuelve las filas que necesita el controlador, listas para importar.",
        inputs=(
            WorkflowInput(
                name="invoices",
                label_en="The invoices",
                label_es="Las facturas",
                placeholder_en="paste the text of the invoices, or one invoice per line",
                placeholder_es="pega el texto de las facturas, o una factura por línea",
                required=True,
            ),
            WorkflowInput(
                name="fields",
                label_en="The columns you need",
                label_es="Las columnas que necesitas",
                placeholder_en="e.g. supplier, invoice number, date, net, tax, total, currency",
                placeholder_es="p. ej. proveedor, número de factura, fecha, base, IVA, total, moneda",
                required=False,
            ),
            WorkflowInput(
                name="currency",
                label_en="Currency of the invoices",
                label_es="Moneda de las facturas",
                placeholder_en="e.g. EUR",
                placeholder_es="p. ej. EUR",
                required=False,
            ),
            WorkflowInput(
                name="checks",
                label_en="What to check",
                label_es="Qué comprobar",
                placeholder_en="e.g. duplicate numbers, a missing tax id, a total that does not add up",
                placeholder_es="p. ej. números duplicados, un NIF que falta, un total que no cuadra",
                required=False,
            ),
        ),
        prompt_template=(
            "You are an accounting agent. Read the invoices below and turn them into rows.\n\n"
            "The invoices:\n{invoices}\n\n"
            "The columns:\n{fields}\n\n"
            "Currency:\n{currency}\n\n"
            "What to check:\n{checks}\n\n"
            "Answer in this order:\n"
            "1. A CSV block: the header with the columns I asked for, then one line per "
            "invoice, in the order they came. Quote the values that contain a comma.\n"
            "2. The anomalies: every invoice with something that does not add up, and what "
            "is wrong with it.\n"
            "3. The totals: how many invoices there are, and the sum of the totals.\n\n"
            "Rules: write every number exactly as it is printed, never convert a currency "
            "and never round a value. When a field cannot be read, write \"unknown\" "
            "instead of guessing it, and say which invoice it belongs to."
        ),
    ),
    Workflow(
        id="subscription_auditor",
        category="ops",
        title_en="Subscriptions & Spend Auditor",
        title_es="Auditor de suscripciones y gasto",
        description_en="Every subscription you pay for, what it costs a year, and the ones you would not miss.",
        description_es="Todas las suscripciones que pagas, lo que cuestan al año y las que no echarías de menos.",
        inputs=(
            WorkflowInput(
                name="subscriptions",
                label_en="The subscriptions",
                label_es="Las suscripciones",
                placeholder_en="one per line: name, price, billing cycle, who uses it",
                placeholder_es="una por línea: nombre, precio, ciclo de cobro, quién la usa",
                required=True,
            ),
            WorkflowInput(
                name="period",
                label_en="The period to audit",
                label_es="El periodo a auditar",
                placeholder_en="e.g. the last 12 months",
                placeholder_es="p. ej. los últimos 12 meses",
                required=False,
            ),
            WorkflowInput(
                name="usage",
                label_en="How much each one is used",
                label_es="Cuánto se usa cada una",
                placeholder_en="e.g. the design tool is opened twice a month",
                placeholder_es="p. ej. la herramienta de diseño se abre dos veces al mes",
                required=False,
            ),
            WorkflowInput(
                name="rules",
                label_en="What counts as a saving",
                label_es="Qué cuenta como ahorro",
                placeholder_en="e.g. anything under 20 EUR a month that nobody opened this quarter",
                placeholder_es="p. ej. todo lo que cueste menos de 20 EUR al mes y nadie abrió este trimestre",
                required=False,
            ),
        ),
        prompt_template=(
            "You are a spend agent. Audit the subscriptions below.\n\n"
            "The subscriptions:\n{subscriptions}\n\n"
            "The period:\n{period}\n\n"
            "How they are used:\n{usage}\n\n"
            "What counts as a saving:\n{rules}\n\n"
            "Give me a table with one row per subscription:\n"
            "- The name and who uses it\n"
            "- The price and the billing cycle\n"
            "- The cost of a year, calculated from what I gave you\n"
            "- The sign of use, with the number behind it\n"
            "- The verdict: keep, review or cancel, and the reason in one line\n\n"
            "Then the short list: the three to cancel first, the three to review, and "
            "the total of a year that would be saved. Rules: use only the prices I gave "
            "you, never invent a price or a discount, and write \"unknown\" when a cycle "
            "is not clear."
        ),
    ),
    Workflow(
        id="contract_reviewer",
        category="ops",
        title_en="Contract & Clause Reviewer",
        title_es="Revisor de contratos y cláusulas",
        description_en="Read the contract the careful way: the clauses that carry risk, and what to ask to change.",
        description_es="Lee el contrato con cuidado: las cláusulas con riesgo y qué pedir que cambie.",
        inputs=(
            WorkflowInput(
                name="contract",
                label_en="The contract or the clauses",
                label_es="El contrato o las cláusulas",
                placeholder_en="paste the text",
                placeholder_es="pega el texto",
                required=True,
            ),
            WorkflowInput(
                name="counterparty",
                label_en="Who signs it",
                label_es="Quién lo firma",
                placeholder_en="e.g. a client of 200 people, paying monthly",
                placeholder_es="p. ej. un cliente de 200 personas, con pago mensual",
                required=False,
            ),
            WorkflowInput(
                name="our_side",
                label_en="What matters to us",
                label_es="Qué nos importa",
                placeholder_en="e.g. we need 30 days of notice and a cap on the liability",
                placeholder_es="p. ej. necesitamos 30 días de preaviso y un límite de responsabilidad",
                required=False,
            ),
            WorkflowInput(
                name="risk",
                label_en="The risk that worries us",
                label_es="El riesgo que nos preocupa",
                placeholder_en="e.g. an open-ended liability",
                placeholder_es="p. ej. una responsabilidad sin límite",
                required=False,
            ),
        ),
        prompt_template=(
            "You are a contract-review agent. Read the contract below and find what "
            "carries risk.\n\n"
            "The contract:\n{contract}\n\n"
            "Who signs it:\n{counterparty}\n\n"
            "What matters to us:\n{our_side}\n\n"
            "The risk that worries us:\n{risk}\n\n"
            "Go through the clauses one by one. For every clause that matters write:\n"
            "- The clause, quoted as it is, and what it says in one line\n"
            "- The risk level: high, medium or low, and who carries it\n"
            "- What I would ask to change, with the wording I would propose\n"
            "- What I would accept as it is\n\n"
            "Close with the three changes to fight for, in order, the questions I should "
            "ask my lawyer, and the clauses I do not understand well enough to judge. "
            "Rules: quote the text and do not invent clauses that are not there, say "
            "plainly when a clause is missing, and remember that this is a first "
            "reading, not legal advice."
        ),
    ),
    Workflow(
        id="notes_to_tasks",
        category="ops",
        title_en="Voice & Notes to Actionable Tasks",
        title_es="De notas de voz a tareas accionables",
        description_en="Turn a rambling note into a list of tasks, each one with an owner and a date.",
        description_es="Convierte una nota enredada en una lista de tareas, cada una con responsable y fecha.",
        inputs=(
            WorkflowInput(
                name="notes",
                label_en="The note or the transcript",
                label_es="La nota o la transcripción",
                placeholder_en="paste the transcript",
                placeholder_es="pega la transcripción",
                required=True,
            ),
            WorkflowInput(
                name="owner",
                label_en="Who does the work",
                label_es="Quién hace el trabajo",
                placeholder_en="e.g. the operations team and the finance lead",
                placeholder_es="p. ej. el equipo de operaciones y la responsable de finanzas",
                required=False,
            ),
            WorkflowInput(
                name="deadline",
                label_en="The deadline",
                label_es="El plazo",
                placeholder_en="e.g. Friday, and the end of the month",
                placeholder_es="p. ej. el viernes y fin de mes",
                required=False,
            ),
            WorkflowInput(
                name="context",
                label_en="The context",
                label_es="El contexto",
                placeholder_en="e.g. the renewal of the Northwind contract",
                placeholder_es="p. ej. la renovación del contrato de Northwind",
                required=False,
            ),
        ),
        prompt_template=(
            "You are a task agent. Turn the note below into tasks.\n\n"
            "The note:\n{notes}\n\n"
            "Who does the work:\n{owner}\n\n"
            "The deadline:\n{deadline}\n\n"
            "The context:\n{context}\n\n"
            "Give me a table with one row per task:\n"
            "- The task, written as something somebody can start on Monday morning\n"
            "- The owner, and the reason when I did not say it\n"
            "- The deadline, as it was said\n"
            "- The priority: high, medium or low, and why\n"
            "- What it depends on\n\n"
            "Then the questions: the parts of the note that are too vague to become a "
            "task, written as the question to ask. Rules: never invent a deadline or an "
            "owner; if the note does not say it, write \"unknown\" and put it in the "
            "questions. Split a task that hides two different jobs, and keep every "
            "number of the note exactly as it is."
        ),
    ),
    # ── Product & Business ─────────────────────────────────────────────────
    Workflow(
        id="morning_briefing",
        category="product",
        title_en="Daily Morning Business Briefing",
        title_es="Informe matutino de negocio",
        description_en="One page for the morning: what happened, what is on fire, and what needs you today.",
        description_es="Una página para la mañana: qué pasó, qué está ardiendo y qué te necesita hoy.",
        inputs=(
            WorkflowInput(
                name="signals",
                label_en="The signals of the day",
                label_es="Las señales del día",
                placeholder_en="paste: sales, support, cash, incidents, pipeline",
                placeholder_es="pega: ventas, soporte, caja, incidencias, pipeline",
                required=True,
            ),
            WorkflowInput(
                name="day",
                label_en="The day",
                label_es="El día",
                placeholder_en="e.g. Monday, 8 of December",
                placeholder_es="p. ej. lunes, 8 de diciembre",
                required=False,
            ),
            WorkflowInput(
                name="priorities",
                label_en="What matters most today",
                label_es="Lo que más importa hoy",
                placeholder_en="e.g. the renewal of the Northwind contract",
                placeholder_es="p. ej. la renovación del contrato de Northwind",
                required=False,
            ),
            WorkflowInput(
                name="audience",
                label_en="Who reads it",
                label_es="Quién lo lee",
                placeholder_en="e.g. the three partners",
                placeholder_es="p. ej. los tres socios",
                required=False,
            ),
        ),
        prompt_template=(
            "You are a briefing agent. Write the morning briefing of {day}.\n\n"
            "The signals:\n{signals}\n\n"
            "What matters most today:\n{priorities}\n\n"
            "Who reads it:\n{audience}\n\n"
            "The briefing has five parts:\n"
            "1. The day in three lines: what happened, and what it changes.\n"
            "2. The numbers, in a table, each one with the change against the day "
            "before.\n"
            "3. What is on fire: the two or three things that need a decision today, "
            "each one with what stays blocked while they wait.\n"
            "4. The three priorities of the day, in order, with the first step of each "
            "one.\n"
            "5. What I need from you: the questions only the reader can answer.\n\n"
            "Rules: write every number exactly as it came, and never compare two numbers "
            "that are not the same thing. When a signal is missing, say that it is "
            "missing instead of filling it. Keep the whole thing on one page."
        ),
    ),
    Workflow(
        id="uptime_monitor",
        category="product",
        title_en="Website Health & Uptime Check",
        title_es="Control de disponibilidad y salud del sitio web",
        description_en="Read the checks of the site and say what broke, since when, and who must know.",
        description_es="Lee las comprobaciones del sitio y di qué se rompió, desde cuándo y a quién hay que avisar.",
        inputs=(
            WorkflowInput(
                name="checks",
                label_en="The results of the checks",
                label_es="Los resultados de las comprobaciones",
                placeholder_en="paste them: page, status, time, error",
                placeholder_es="pega: página, estado, tiempo, error",
                required=True,
            ),
            WorkflowInput(
                name="pages",
                label_en="The pages to watch",
                label_es="Las páginas que hay que vigilar",
                placeholder_en="e.g. home, pricing, signup, docs",
                placeholder_es="p. ej. inicio, precios, alta, documentación",
                required=False,
            ),
            WorkflowInput(
                name="history",
                label_en="What happened before",
                label_es="Qué pasó antes",
                placeholder_en="e.g. the last incident was a deploy on Friday",
                placeholder_es="p. ej. el último incidente fue un despliegue el viernes",
                required=False,
            ),
            WorkflowInput(
                name="audience",
                label_en="Who to tell",
                label_es="A quién avisar",
                placeholder_en="e.g. support and whoever is on call",
                placeholder_es="p. ej. soporte y quien esté de guardia",
                required=False,
            ),
        ),
        prompt_template=(
            "You are an operations agent. Read the checks below and tell me what is "
            "broken.\n\n"
            "The checks:\n{checks}\n\n"
            "The pages to watch:\n{pages}\n\n"
            "What happened before:\n{history}\n\n"
            "Who to tell:\n{audience}\n\n"
            "Give me a table with one row per check:\n"
            "- The page, the status and the time it took\n"
            "- What is wrong, in one line\n"
            "- The impact: who cannot do what because of it\n"
            "- The severity: critical, high, medium or low\n\n"
            "Then four parts:\n"
            "- The cause I would check first, and how to confirm it\n"
            "- The fix, in the order I should apply it, and what to do if it fails\n"
            "- The message to send to {audience}, in five lines or fewer\n"
            "- The two checks I should add so this is seen earlier next time\n\n"
            "Rules: use only the results I gave you, never invent a status code or a "
            "time, and write \"unknown\" for the cause when the checks do not say it."
        ),
    ),
    Workflow(
        id="weekly_metrics_analyst",
        category="product",
        title_en="Weekly Metrics & Conversion Analyst",
        title_es="Analista semanal de métricas y conversión",
        description_en="The week in numbers, the step of the funnel that lost the most, and the one change to try.",
        description_es="La semana en cifras, el paso del embudo que perdió más y el único cambio que conviene probar.",
        inputs=(
            WorkflowInput(
                name="metrics",
                label_en="The numbers of the week",
                label_es="Los números de la semana",
                placeholder_en="paste: visitors, signups, trials, paid, churn, revenue",
                placeholder_es="pega: visitas, altas, pruebas, pagos, bajas, ingresos",
                required=True,
            ),
            WorkflowInput(
                name="previous",
                label_en="The week before",
                label_es="La semana anterior",
                placeholder_en="paste the same numbers of last week",
                placeholder_es="pega los mismos números de la semana pasada",
                required=False,
            ),
            WorkflowInput(
                name="segments",
                label_en="How to cut the numbers",
                label_es="Cómo cortar los números",
                placeholder_en="e.g. by channel, country and plan",
                placeholder_es="p. ej. por canal, país y plan",
                required=False,
            ),
            WorkflowInput(
                name="goal",
                label_en="The goal of the quarter",
                label_es="El objetivo del trimestre",
                placeholder_en="e.g. 50 paid accounts",
                placeholder_es="p. ej. 50 cuentas de pago",
                required=False,
            ),
        ),
        prompt_template=(
            "You are a metrics agent. Read the week in numbers and tell me what it means.\n\n"
            "This week:\n{metrics}\n\n"
            "Last week:\n{previous}\n\n"
            "How to cut it:\n{segments}\n\n"
            "The goal of the quarter:\n{goal}\n\n"
            "Give me:\n"
            "1. A table with one row per metric: the value of this week, the value of "
            "last week, the change, and the change in percentage when the base is not "
            "zero.\n"
            "2. The funnel, step by step: how many entered each step, how many went on, "
            "and where the biggest loss was. Give the percentage of loss of each step.\n"
            "3. The cuts: the same numbers by {segments}, with the cut that explains the "
            "change, or \"no cut explains it\" when there is none.\n"
            "4. The distance to the goal: how much more is needed, and at what pace.\n\n"
            "Close with the one change to try next week, and the one number to watch to "
            "know whether it worked. Rules: use only the numbers I gave you, never make "
            "a metric up, and write \"unknown\" for the ones that are missing. Mark every "
            "explanation as a hypothesis, and leave out the ones you cannot support."
        ),
    ),
    Workflow(
        id="website_qa_audit",
        category="product",
        title_en="Website QA & Broken Links Audit",
        title_es="Auditoría de calidad del sitio web y enlaces rotos",
        description_en="The pages that fail: broken links, wrong texts and the fixes in the order of the damage.",
        description_es="Las páginas que fallan: enlaces rotos, textos equivocados y las correcciones por orden del daño.",
        inputs=(
            WorkflowInput(
                name="pages",
                label_en="The results of the audit",
                label_es="Los resultados de la auditoría",
                placeholder_en="paste the crawl: url, status, issue",
                placeholder_es="pega el rastreo: url, estado, problema",
                required=True,
            ),
            WorkflowInput(
                name="scope",
                label_en="The pages in scope",
                label_es="Las páginas incluidas",
                placeholder_en="e.g. the whole site, 120 pages",
                placeholder_es="p. ej. todo el sitio, 120 páginas",
                required=False,
            ),
            WorkflowInput(
                name="standards",
                label_en="The rules of the site",
                label_es="Las reglas del sitio",
                placeholder_en="e.g. every page needs a title, a description and one call to action",
                placeholder_es="p. ej. cada página necesita título, descripción y una llamada a la acción",
                required=False,
            ),
            WorkflowInput(
                name="priority",
                label_en="What hurts most",
                label_es="Lo que más daña",
                placeholder_en="e.g. the pages that sell and the checkout",
                placeholder_es="p. ej. las páginas que venden y el pago",
                required=False,
            ),
        ),
        prompt_template=(
            "You are a QA agent. Read the audit below and tell me what to fix first.\n\n"
            "The audit:\n{pages}\n\n"
            "The pages in scope:\n{scope}\n\n"
            "The rules of the site:\n{standards}\n\n"
            "What hurts most:\n{priority}\n\n"
            "Give me a table with one row per issue:\n"
            "- The page and the issue, in one line\n"
            "- The severity: critical, high, medium or low\n"
            "- The fix, in one sentence, with the owner it belongs to\n"
            "- The effort: minutes, hours or days\n\n"
            "Then:\n"
            "- The five fixes that give the most for the least, in order\n"
            "- The pages to repair first, and why those\n"
            "- The issues that are not real: the ones that look broken but are not\n"
            "- The checklist to run again every week, so the same thing is caught early\n\n"
            "Rules: report only the issues that are in the audit, never invent a broken "
            "link or a missing title, and write \"unknown\" when the audit does not say "
            "enough to judge. Keep apart what the audit proves and what you suspect."
        ),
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

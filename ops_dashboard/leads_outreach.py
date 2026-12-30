"""The one-click outreach drafts of the local Mini-CRM (task #290).

A prospect in the pipeline is worth a message, and writing that message
takes the ten minutes that nobody has. So the app writes it: one click
on a lead and a draft is ready — a subject and a body, written for that
lead, in the tone the owner asked for and in the language of the owner.

The draft is written by the brain when a provider key is configured, and
by the templates of this module when there is none. The templates are
the floor, not the exception: an offline machine, a fresh install and a
test suite have to get a good draft right away, without a network and
without a key. They are deterministic — the same lead and the same tone
give the same words every time — and they are grounded in the lead: its
name, its company, its website, its notes and its place in the workflow.

Nothing here sends anything: the draft waits in the panel of the owner,
to be read, edited and copied.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from typing import Any

# The tones of the draft: the owner picks the one that fits the voice.
TONES: tuple[str, ...] = ("concise", "warm", "direct")

# The languages of the draft: the app speaks two of them.
LANGUAGES: tuple[str, ...] = ("en", "es")

DEFAULT_TONE = "concise"
DEFAULT_LANGUAGE = "en"

# The time the brain has to write the draft, in seconds. The panel waits
# for the answer, and a provider that does not answer must not hang the
# page: the templates are there for that.
BRAIN_TIMEOUT = 25.0

# The states of the workflow where a message already went out: the draft
# is then a follow-up, and not a first contact.
FOLLOWUP_STATUSES = ("sent", "replied")

# The longest note that goes into a draft: the first sentence of it, and
# not much more than that.
MAX_NOTES = 160

# The switch of the brain: with "0" (or "off") the drafts are always
# written by the templates, whatever the keys of the machine. The tests
# use it to stay offline and to get the same draft every time.
BRAIN_ENV = "CONDUCTLOOP_OUTREACH_BRAIN"


def _text(value: Any) -> str:
    """A field of a lead as the text that is written."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return ""
    if isinstance(value, (str, int, float)):
        return str(value).strip()
    return ""


def _first_sentence(notes: str) -> str:
    """The first sentence of a note, and not much more than that."""
    text = " ".join(notes.split())
    if not text:
        return ""
    match = re.search(r"^(.+?[.!?])(\s|$)", text)
    sentence = match.group(1) if match else text
    if len(sentence) > MAX_NOTES:
        sentence = sentence[:MAX_NOTES].rstrip() + "…"
    return sentence


def normalize_tone(value: Any) -> str | None:
    """The tone of a draft, or None when the value is not a tone.

    The tones are few and they are written down: a tone that is not one
    of them is a mistake of the caller, not a tone of its own.
    """
    if not isinstance(value, str):
        return None
    tone = value.strip()
    return tone if tone in TONES else None


def normalize_language(value: Any) -> str | None:
    """The language of a draft, or None when the value is not a language."""
    if not isinstance(value, str):
        return None
    language = value.strip()
    return language if language in LANGUAGES else None


def _facts(lead: Mapping[str, Any]) -> dict[str, str]:
    """What the draft knows about the lead.

    The fields of the lead are the only facts of the draft: the name, the
    company, the website, the notes and the place in the workflow.
    """
    name = _text(lead.get("name"))
    status = _text(lead.get("status")).lower()
    return {
        "name": name,
        "first": name.split()[0] if name else "",
        "company": _text(lead.get("company")),
        "website": _text(lead.get("website")),
        "notes": _first_sentence(_text(lead.get("notes"))),
        "fit": _text(lead.get("icp_fit")),
        "status": status,
        "followup": "yes" if status in FOLLOWUP_STATUSES else "no",
    }


def _fill(template: str, values: Mapping[str, str]) -> str:
    """Put the facts of the lead into a sentence of a template.

    The tokens are replaced one by one and not with ``str.format``: the
    notes of a lead can hold anything, braces included, and a note with
    a brace in it must not break the draft.
    """
    text = template
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    text = re.sub(r"\s+,", ",", text)
    return text.strip()


def _subject(text: str) -> str:
    """The subject of the draft, without the comma of a name that is not
    there and without the colon of a name that is not there either."""
    text = re.sub(r",\s*$", "", text.strip())
    text = re.sub(r"^:\s*", "", text)
    return text.strip()


# The words of the templates: the sentences of every tone, in the two
# languages of the app. The placeholders are the facts of the lead.
_TONE_WORDS: dict[str, dict[str, dict[str, str]]] = {
    "en": {
        "concise": {
            "greeting": "Hi {first},",
            "greeting_none": "Hi there,",
            "opener_outreach": "I came across {company} and had one question.",
            "opener_followup": "I wrote a few days ago and wanted to follow up.",
            "ask_outreach": "Worth 15 minutes next week?",
            "ask_followup": "Still worth a short call next week?",
            "sign": "Best,",
            "subject_outreach": "A quick question about {company}",
            "subject_followup": "Following up, {first}",
        },
        "warm": {
            "greeting": "Hi {first},",
            "greeting_none": "Hi there,",
            "opener_outreach": "I hope you are well — I came across {company} and thought I would reach out.",
            "opener_followup": "I hope you are well — I wanted to follow up on my last note.",
            "ask_outreach": "Would a 15-minute call next week be useful?",
            "ask_followup": "If it still makes sense, I would love 15 minutes.",
            "sign": "Best,",
            "subject_outreach": "Worth a quick chat, {first}",
            "subject_followup": "One more note, {first}",
        },
        "direct": {
            "greeting": "Hi {first},",
            "greeting_none": "Hi there,",
            "opener_outreach": "{company} looks like a fit for what I do, so I am writing with one concrete idea.",
            "opener_followup": "Following up on my note — one concrete idea and I will leave it there.",
            "ask_outreach": "Can we do 15 minutes next week?",
            "ask_followup": "Is it worth 15 minutes next week, or should I close this out?",
            "sign": "Thanks,",
            "subject_outreach": "{company}: 15 minutes to talk",
            "subject_followup": "{first}: one last note",
        },
    },
    "es": {
        "concise": {
            "greeting": "Hola {first}:",
            "greeting_none": "Hola:",
            "opener_outreach": "He visto {company} y tenía una pregunta.",
            "opener_followup": "Te escribí hace unos días y quería seguir la conversación.",
            "ask_outreach": "¿Te parece 15 minutos la semana que viene?",
            "ask_followup": "¿Sigue mereciendo la pena una llamada corta?",
            "sign": "Un saludo,",
            "subject_outreach": "Una pregunta sobre {company}",
            "subject_followup": "Te escribo de nuevo, {first}",
        },
        "warm": {
            "greeting": "Hola {first}:",
            "greeting_none": "Hola:",
            "opener_outreach": "Espero que estés bien — he visto {company} y me pareció escribirte.",
            "opener_followup": "Espero que estés bien — quería seguir con mi último mensaje.",
            "ask_outreach": "¿Te serviría una llamada de 15 minutos la semana que viene?",
            "ask_followup": "Si todavía tiene sentido, encantada de hablar 15 minutos.",
            "sign": "Un saludo,",
            "subject_outreach": "Un saludo rápido, {first}",
            "subject_followup": "Un mensaje más, {first}",
        },
        "direct": {
            "greeting": "Hola {first}:",
            "greeting_none": "Hola:",
            "opener_outreach": "{company} encaja con lo que hago, así que te escribo con una idea concreta.",
            "opener_followup": "Sigo con mi mensaje — una idea concreta y no insisto más.",
            "ask_outreach": "¿Podemos hablar 15 minutos la semana que viene?",
            "ask_followup": "¿Merece la pena 15 minutos la semana que viene o lo cierro?",
            "sign": "Gracias,",
            "subject_outreach": "{company}: 15 minutos para hablar",
            "subject_followup": "{first}: un último mensaje",
        },
    },
}

# The sentences that do not depend on the tone: the website of the lead
# and the reason of the message.
_LANGUAGE_WORDS: dict[str, dict[str, str]] = {
    "en": {
        "context_site": "I had a look at {website}.",
        "reason_notes": "Your note says: {notes}.",
        "reason_fit": "You fit what I do: {fit}.",
        "reason_default": "I work with teams that look a lot like yours, and I think there is a good fit here.",
        "company_none": "your team",
    },
    "es": {
        "context_site": "He mirado {website}.",
        "reason_notes": "Tu nota dice: {notes}.",
        "reason_fit": "Encajas con lo que hago: {fit}.",
        "reason_default": "Trabajo con equipos parecidos al tuyo y creo que hay un buen encaje.",
        "company_none": "vuestro equipo",
    },
}


def _template_draft(facts: Mapping[str, str], tone: str, language: str) -> dict[str, str]:
    """The draft of a lead, written by the templates of this module.

    It is the same words for the same lead and the same tone, every
    time: an offline machine and a test suite get the same draft.
    """
    words = _TONE_WORDS[language][tone]
    language_words = _LANGUAGE_WORDS[language]
    followup = facts["followup"] == "yes"
    kind = "followup" if followup else "outreach"
    values = {
        "first": facts["first"],
        "company": facts["company"] or language_words["company_none"],
        "website": facts["website"],
        "notes": facts["notes"].rstrip(".!?"),
        "fit": facts["fit"],
    }
    greeting = words["greeting"] if facts["first"] else words["greeting_none"]
    subject = _subject(_fill(words["subject_" + kind], values))
    parts = [_fill(greeting, values), _fill(words["opener_" + kind], values)]
    if facts["website"]:
        parts.append(_fill(language_words["context_site"], values))
    if facts["notes"]:
        parts.append(_fill(language_words["reason_notes"], values))
    elif facts["fit"]:
        parts.append(_fill(language_words["reason_fit"], values))
    else:
        parts.append(language_words["reason_default"])
    parts.append(_fill(words["ask_" + kind], values))
    parts.append(words["sign"])
    return {"subject": subject, "body": "\n\n".join(parts)}


# The prompt of the brain: the facts of the lead, and the shape of the
# answer. The answer has to be a JSON object, so it can be read without
# guessing.
_TONE_HINTS: dict[str, str] = {
    "concise": "Keep it short: at most 90 words.",
    "warm": "Write it in a warm and personal voice.",
    "direct": "Be direct: one idea and one clear ask.",
}

_LANGUAGE_NAMES: dict[str, str] = {"en": "English", "es": "Spanish"}


def _system_prompt(tone: str, language: str) -> str:
    return (
        "You are the writer of ConductLoop, a local CRM. You write ONE short "
        "email to a prospect: a subject line and a body of plain text, with "
        "short paragraphs separated by a blank line. Answer with a JSON "
        "object and nothing else, with the keys subject and body. Use only "
        "the facts you are given and never invent a fact. Write in "
        + _LANGUAGE_NAMES[language]
        + ". "
        + _TONE_HINTS[tone]
    )


def _user_prompt(facts: Mapping[str, str], tone: str, language: str) -> str:
    lines = [
        "Here is the prospect:",
        "- name: " + (facts["name"] or "(not said)"),
        "- company: " + (facts["company"] or "(not said)"),
        "- website: " + (facts["website"] or "(not said)"),
        "- notes: " + (facts["notes"] or "(none)"),
        "- fit: " + (facts["fit"] or "(not said)"),
        "",
        "The message is a "
        + ("follow-up of a message that already went out."
           if facts["followup"] == "yes" else "first contact."),
        "Write the draft in "
        + _LANGUAGE_NAMES[language]
        + ", with a "
        + tone
        + " tone.",
    ]
    return "\n".join(lines)


def _parse_brain(raw: str) -> dict[str, str] | None:
    """The subject and the body of the answer of the brain.

    The answer is a JSON object, but a model is a model: the object is
    read with a fallback on the two fields when the JSON is broken. An
    answer without a subject and a body is not a draft: None is the
    answer, and the template writes it.
    """
    if not raw:
        return None
    text = raw.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            data = json.loads(text[start:end + 1])
        except ValueError:
            data = None
        if isinstance(data, dict):
            subject = data.get("subject")
            body = data.get("body")
            if isinstance(subject, str) and isinstance(body, str):
                subject = subject.strip()
                body = body.strip()
                if subject and body:
                    return {"subject": subject, "body": body}
    subject = ""
    body = ""
    match = re.search(r'"subject"\s*:\s*"((?:[^"\\]|\\.)*)"', text)
    if match:
        subject = match.group(1)
    match = re.search(r'"body"\s*:\s*"((?:[^"\\]|\\.)*)"', text, re.S)
    if match:
        body = match.group(1)
    subject = subject.replace('\\"', '"').replace("\\n", " ").strip()
    body = body.replace('\\"', '"').replace("\\n", "\n").strip()
    if subject and body:
        return {"subject": subject, "body": body}
    return None


def _brain_enabled() -> bool:
    """Whether the brain may write the drafts of this machine."""
    value = os.environ.get(BRAIN_ENV, "").strip().lower()
    return value not in ("0", "off", "no", "false")


def _provider_with_key() -> str | None:
    """The provider that can write the draft, or None when there is none.

    A key is a key: without one there is nothing to ask, and the
    templates write the draft. The mock provider is not a key: it is a
    floor for the tests of the brain, and a draft written by it would be
    a draft of nothing.
    """
    from . import brain, byok_keys

    if not _brain_enabled():
        return None
    try:
        cfg = brain.get_config()
    except Exception:
        cfg = {}
    for name in byok_keys.PROVIDERS:
        try:
            if byok_keys.get_api_key(name, cfg):
                return name
        except Exception:
            continue
    return None


def _brain_draft(facts: Mapping[str, str], tone: str, language: str) -> dict[str, str] | None:
    """The draft of a lead, written by the brain.

    None when the brain cannot answer: no key, a provider in cooldown,
    a timeout, an answer that is not a draft. The caller writes the
    template then, and the panel never shows an error for a machine
    without a key.
    """
    name = _provider_with_key()
    if name is None:
        return None
    from . import brain

    try:
        provider = brain.resolve_provider(name)
        raw = brain.ask_with_deadline(
            provider,
            _system_prompt(tone, language),
            [{"role": "user", "content": _user_prompt(facts, tone, language)}],
            seconds=BRAIN_TIMEOUT,
        )
    except Exception:
        return None
    return _parse_brain(raw)


def build_draft(lead: Mapping[str, Any], *, tone: str = DEFAULT_TONE,
                language: str = DEFAULT_LANGUAGE) -> dict[str, str]:
    """The draft of a lead: its subject, its body and where it comes from.

    The brain writes it when a key is configured, and the templates of
    this module write it when there is none. The answer says which one
    wrote it, so the page can tell the owner.
    """
    facts = _facts(lead)
    try:
        written = _brain_draft(facts, tone, language)
    except Exception:
        # The brain is not a reason for the page to fail: the templates
        # write the draft.
        written = None
    if written:
        return {"subject": written["subject"], "body": written["body"], "source": "brain"}
    draft = _template_draft(facts, tone, language)
    return {"subject": draft["subject"], "body": draft["body"], "source": "template"}

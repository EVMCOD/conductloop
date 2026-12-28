# TaskFlows — the 1-click playbooks of /workflows

A **workflow** of the catalog is a prompt with a form in front of it: the
person fills the fields, the server writes the prompt, and the person takes
it where they want it.

A **TaskFlow** is the other thing: a playbook that already knows its steps.
One click and the whole sequence starts — research the company, find the
person who decides, write the message, follow up twice, write the proposal.

The library is curated (`ops_dashboard/taskflows.py`): ten playbooks in five
families, each one with its steps in both languages, the connectors it
wants and the prompt the run starts with.

| Family | Playbooks |
|--------|-----------|
| engineering | `code_review_ship`, `incident_response` |
| ops | `morning_health_check`, `release_rollout` |
| sales | `lead_to_proposal`, `pipeline_review` |
| support | `ticket_escalation`, `customer_feedback_loop` |
| executive | `weekly_executive_brief`, `board_meeting_prep` |

## The API

Three endpoints, all of them local only (a remote request gets 403
`local_only`), and none of them ever answers a 500 to a body that a
person wrote wrong.

### GET /api/taskflows/templates

The library, and the five families. `?category=` narrows it to one family
(a family that does not exist is a 400, `bad_category`).

```json
{
  "ok": true,
  "templates": [
    {
      "id": "lead_to_proposal",
      "category": "sales",
      "name": "From a lead to a proposal",
      "name_en": "From a lead to a proposal",
      "name_es": "De un lead a una propuesta",
      "description": "A prospect in the pipeline and nobody has written to them yet...",
      "steps": ["Research the company and find the pain", "..."],
      "steps_es": ["Investiga la empresa y encuentra el dolor", "..."],
      "recommended_connectors": ["hubspot", "gmail", "google_calendar", "slack"],
      "default_prompt": "Take this lead to a proposal...",
      "step_count": 5
    }
  ],
  "categories": ["engineering", "ops", "sales", "support", "executive"]
}
```

### POST /api/taskflows/run

The click. The body is:

```json
{
  "template_id": "lead_to_proposal",
  "project_key": "acme",
  "custom_note": "the EU market"
}
```

The answer is the run that was written:

```json
{
  "ok": true,
  "run_id": 12,
  "template_id": "lead_to_proposal",
  "status": "queued",
  "steps": ["Research the company and find the pain", "..."],
  "project_key": "acme",
  "custom_note": "the EU market",
  "prompt": "Take this lead to a proposal...",
  "created_at": 1790000000
}
```

A body that is not JSON, not an object, without a template, with a field
that is not text or with a project key that is not a key is a **400**; a
template that does not exist is a **404**.

### GET /api/taskflows/runs

The runs of the last while, the newest first (`?limit=`, 20 by default).

## The page

The section of the TaskFlows lives in `/workflows`, under the catalog: the
pills of the five families, a card per playbook with its steps and the one
button that starts it, and the list of the recent runs under the cards.

The page ships no inline code (the strict policy of the server allows
none): the cards are written by `workflows.js` and their look is in
`workflows.css`.

## The runs

The runs live in the table `taskflow_runs` (migration 62): one row per
click, with the template it came from, the project it belongs to, the note
of the person, the state of the run and the steps that were queued.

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

Migration 69 adds the lifecycle of the run to that table: `output_summary`
(what the playbook said), `error_message` (why it could not be executed),
`started_at` and `finished_at`.

## The scheduled TaskFlows (task #285)

A schedule is a playbook that starts by itself: `hourly`, `daily`,
`weekdays` (Monday to Friday) or `weekly`, always at an hour of the UTC
day (`hour_utc`, 0 to 23). The schedules live in the table
`taskflow_schedules` (migration 68).

| Method | Path | What it does |
|--------|------|--------------|
| `GET` | `/api/taskflows/schedules` | The schedules of this machine (local only) |
| `POST` | `/api/taskflows/schedules` | Write a schedule: `{"template_id": "...", "cadence": "daily", "hour_utc": 8}` (local only) |
| `PATCH` | `/api/taskflows/schedules/<id>` | Pause it, resume it, or change its cadence or hour (local only) |
| `DELETE` | `/api/taskflows/schedules/<id>` | Forget it (local only) |

## The executor (task #286)

The loop closes here. A run used to be a record of a click and nothing
more; now the runs are really executed.

**The states of a run** are `queued` → `running` → `completed` or
`failed`. A completed run carries what the playbook said
(`output_summary`); a failed one carries the reason why it could not be
executed (`error_message`). A run that did not happen is never written
down as a run that did: a machine without a provider marks the run as
failed and says what the playbook was going to do, instead of pretending
that the mock provider answered.

**The tick of the scheduler** (`ops_dashboard/scheduler.py`) fires the
schedules that are due and works on the queue, every thirty seconds. A
fault in there is a fault of the chore: the tick never stops because of
it.

**The cadence** of a schedule is a window, and the window is what keeps it
from firing twice: the hour of an hourly one, the day of a daily one, the
week (from Monday, in UTC) of a weekly one. A schedule that already fired
in its window is not due again until the next one, and the claim of the
window is the update of `last_run_at` itself, so two ticks (or two
machines on one database) cannot start the same run twice.

**The executor on demand** — the button of the page, or a script:

| Method | Path | What it does |
|--------|------|--------------|
| `POST` | `/api/taskflows/tick` | One cycle of the executor, right now (local only) |

The body is optional: `{"max_runs": 3}` says how many of the queued runs
are worked on (three by default, twenty at most). The answer says what
the cycle did, and it never answers with a 500: a body that is not JSON is
a 400, and a fault of the machine while the cycle runs is written down in
the answer (`errors`) instead of crashing the server.

```json
{
  "ok": true,
  "fired": 1,
  "executed": 2,
  "runs": [
    {"run_id": 12, "status": "completed", "output_summary": "...", "error_message": ""}
  ],
  "errors": []
}
```

## The inbound webhooks (task #283)

A webhook is a TaskFlow that somebody else starts: GitHub, Stripe, Linear
or Zapier send a POST to an address of the app and the playbook runs.

The door needs a key, because the address is public: the service signs the
body of the delivery with **HMAC-SHA256** and sends the signature in the
header `X-Webhook-Signature-V2` (the header of Hermes Agent 1.0):

```
signature = hex(hmac_sha256(secret, raw_body))
```

The header may carry the algorithm in front of it (`sha256=<hex>`) and may
carry several signatures separated by commas: the delivery is accepted when
one of them is the signature of the body. The comparison is
`hmac.compare_digest`, so the time it takes never says how much of the
signature was right.

The secret is shown **once**, when the webhook is created, and never again:
the list of the webhooks carries no secret, and no error message does
either. The database holds the SHA-256 of the secret and a reference to it
(`secret_ref`); the secret itself lives in the store of secrets of the app
(the keychain of the machine, or the 0600 file of the fallback).

### The endpoints

| Method | Path | What it does |
|--------|------|--------------|
| `GET` | `/api/webhooks/inbound` | The webhooks of this machine (local only) |
| `POST` | `/api/webhooks/inbound` | Write a webhook: `{"name": "...", "taskflow_id": "..."}` (local only) |
| `DELETE` | `/api/webhooks/inbound/<slug>` | Forget a webhook and its secret (local only) |
| `POST` | `/api/webhooks/inbound/<slug>` | The delivery: the signature opens the door |

Writing a webhook answers a **201** with the slug, the address to call and
the secret:

```json
{
  "ok": true,
  "slug": "github-pushes-a1584f",
  "name": "GitHub pushes",
  "taskflow_id": "code_review_ship",
  "url": "http://localhost:7777/api/webhooks/inbound/github-pushes-a1584f",
  "secret": "whsec_...",
  "created_at": 1790000000
}
```

A delivery that is right answers a **200** with the run it started:

```json
{"ok": true, "run_id": 12, "taskflow_id": "code_review_ship"}
```

And a delivery that is wrong is a clean answer, never a 500: a slug that
is not there is a **404** (`not_found`), a signature that is missing or
does not match is a **401** (`invalid_signature`) and a body that is not
JSON is a **400** (`bad_json`). A delivery that is right is counted: the
webhook carries the number of deliveries it had (`hit_count`) and the
moment of the last one (`last_hit_at`).

### The page

The card of the **Inbound Webhooks** lives in `/workflows`, under the
TaskFlows: the form that writes a webhook (a name and the playbook it
runs), the list of them with their address and their number of deliveries,
the button that forgets one, and — the first time — the box with the
one-time secret and the address to copy.

The page ships no inline code (the strict policy of the server allows
none): the list is written by `workflows.js` and its look is in
`workflows.css`.

### The table

The webhooks live in the table `inbound_webhooks` (migration 66): one row
per webhook, with its slug, its name, the playbook it runs, the hash of
its secret, the reference of the secret, whether it is on, how many
deliveries it had, when the last one was and when it was written.

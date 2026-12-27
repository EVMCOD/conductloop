# Project workspaces

A project is not only a group of chats in the sidebar: it is a small
workspace with two texts of its own.

* **Custom instructions** — how the agents of that project work ("answer in
  Spanish", "never promise a date", "ask before spending").
* **Project memory** — what the project already knows ("the launch is on the
  12th", "the client wants a weekly report").

The chat reads the two texts of the project the conversation belongs to and
puts them in the prompt of the turn, so the agent answers with the context
of the project and not only with the words of the person. A conversation
that belongs to no project pays nothing for the feature.

## In the page

The **/chat** page has a picker of the project next to the other controls of
the bar. Choosing a project moves the conversation into it (the sidebar
groups the conversations by project, so the move is visible there too).

Next to the picker there is the button of the **project instructions** (it
appears when a project is chosen). It opens the panel of the workspace with
the two texts, a **Save** button and a confirmation toast. The panel closes
with the × of its header, with a click outside it or with `Escape`.

## The routes

| Route | What it does |
|---|---|
| `GET /api/projects/<project_key>/workspace` | the workspace of the project: `custom_instructions`, `memory_notes`, `updated_at`. A project without one answers with two empty texts. |
| `PATCH /api/projects/<project_key>/workspace` | write one of the two texts (or both) and get the workspace back. |
| `POST /api/chat/threads/<thread_id>/project` | put a conversation in a project (`{"project_key": "mosaic"}`), or take it out of it (`""`). |
| `POST /api/chat/send` | accepts `project_key`: the conversation created by the message starts in that project. |

Every answer of the workspace routes is JSON, and every refusal is a status
of its own: a body that is not JSON, a body that is not an object, a field
that is not text, a text that is too long and a project key that is not a
key are all **400** (`bad_request`). Never a 500: a body that a person (or a
script) wrote wrong is a mistake of the caller, and the app says so in a
clean JSON answer.

## The storage

The table `project_workspaces` (migration 61): one row per project key,
with the two texts and the moment they were last written.

| Column | What it holds |
|---|---|
| `project_key` | the key of the project (the name the registry of the projects uses) |
| `custom_instructions` | the rules of the project (up to 4000 characters) |
| `memory_notes` | what the project knows (up to 8000 characters) |
| `updated_at` | when the texts were last written |

The code lives in `ops_dashboard/project_workspace.py` (the storage and the
block of the prompt) and `ops_dashboard/routes_project_workspace.py` (the
routes). The chat reads it in `ops_dashboard/team_chat.py`.

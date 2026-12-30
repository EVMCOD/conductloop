# Task #301

**The number this task moves:** the commands of `/chat` that a person can
reach with the keyboard, without the mouse: **7** built-in ones (`/new`,
`/remember`, `/canvas`, `/branch`, `/workspace`, `/export`, `/templates`)
plus every enabled skill of the Skill Workshop (`/skill:<slug>`). The task
adds no route, so it adds **0** new 500s.

**The task:** Add an interactive `/` Slash Command & Skill Workshop Picker
in the `/chat` composer.

**What was asked:** Build a keyboard-first `/` Slash Command & Skill
Workshop Picker in the `/chat` composer (`#input` inside `.composer-box`),
inspired by Claude Code, Cursor, OpenClaw 2.0 and Hermes, so typing `/` at
the start of the message box opens a live-filtered, keyboard-navigable
palette of the built-in chat commands AND the enabled Skill Workshop
skills (`GET /api/skills`). Requirements: the palette is a listbox inside
the composer (`#slash-menu`), it closes on `Escape`, on a click outside and
when the word is not a slash any more; `ArrowDown`/`ArrowUp` move the
highlighted `role="option"`, `Tab`/`Enter` choose it (a raw `/new` is never
sent as a message), and the skills of the workshop are expanded on the
server (`ops_dashboard/team_chat.py`) as `[Skill: <name>]` with their
instructions, so the box of the person stays short.

**What was done:** `ops_dashboard/web/chat.html` carries the listbox;
`ops_dashboard/web/chat.js` has the palette (built with `createElement`
and `textContent`, never with markup); `ops_dashboard/web/chat.css` has its
styles (only `--cl-*` tokens, the narrow rule inside the media block that
was already there); `ops_dashboard/web/i18n/chat.{en,es}.json` have the
words of the palette (same keys, same order); `ops_dashboard/team_chat.py`
expands `/skill:<slug>` with the instructions of the enabled skill of the
workshop (the title of the conversation keeps the words of the person).
The checks live in `tests/test_chat_slash_commands.py`.

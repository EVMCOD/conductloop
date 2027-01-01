# Task #304

**The number this task moves:** Connect `/chat` and the `#canvas` spec editor directly to Coding Sessions (`ops_dashboard/code_delegate.py`) with an explicit Zero-500 `POST /api/chat/delegate` endpoint, a 1-Click **Send to Coding…

**The task:** Add 1-Click 'Send to Coding Session' from Canvas & /chat ('/code <task>', POST /api/chat/delegate) + Lock code_delegate.py in mypy-ratchet

**What was asked:** Connect `/chat` and the `#canvas` spec editor directly to Coding Sessions (`ops_dashboard/code_delegate.py`) with an explicit Zero-500 `POST /api/chat/delegate` endpoint, a 1-Click **Send to Coding Session** button in Canvas & assistant messages, and a deterministic `/code <task>` command in the `/` Slash Command palette (inspired by Claude Desktop -> Claude Code handoff and OpenClaw 2.0 Chat -> Background Engineer), plus lock `ops_dashboard/code_delegate.py` into `scripts/mypy-ratchet.txt` with 0 errors! Requirements: 1. Inspect: - `ops_dashboard/code_delegate.py` (`start(message)`,…

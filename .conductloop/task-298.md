# Task #298

**The number this task moves:** Expose local-only Zero-500 endpoints in `ops_dashboard/routes_sessions.py` (following `_origin_ok`, `_is_local` -> `403 local_only`, `_MAX_ID` overflow check, and `limits.redact`):

**The task:** Add 1-Click Session .patch Export & Safe Session Checkpoints / Rewind (Migration 72) + /sessions UI

**What was asked:** Add 1-Click Session `.patch` Export and Safe Session Checkpoints / Rewind (inspired by Claude Code `/rewind`, Cursor Checkpoints, and Codex/Devin `.patch` export) so users can download any coding session's changes as a standard unified `.patch` file or save/rewind worktree checkpoints in `/sessions` without ever losing work. Requirements: 1. Inspect `ops_dashboard/migrations.py` (currently at migration 71), `ops_dashboard/sessions/livediff.py`, `ops_dashboard/sessions/worktrees.py` (pay close attention to `_ALLOWED_GIT` and the rule that `main` is never touched and work is never lost!),…

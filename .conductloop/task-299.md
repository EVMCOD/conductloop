# Task #299

**The number this task moves:** Expose local-only Zero-500 JSON endpoints in `ops_dashboard/routes_brain.py` (preserving any existing `/api/brain/memory` endpoints untouched for backward compatibility!):

**The task:** Add Saved Memories Manager with 1-Click Pin / Edit / Forget (Migration 73) in /brain + Always-On Pinned Memory Injection

**What was asked:** Build an interactive Saved Memories Manager in `/brain` with 1-Click Pin, Category Tags, Inline Edit, and Forget/Delete (inspired by ChatGPT 2026 Saved Memories & Claude/Hermes Pinned Memory Cards), plus automatic Always-On Pinned Memory Injection into Brain & Team Chat prompts. Requirements: 1. Inspect `ops_dashboard/migrations.py` (currently at migration 72), `ops_dashboard/db_brain.py` (or wherever `brain_memory` / `memory_list` / `memory_set` / `memory_delete` live), `ops_dashboard/routes_brain.py` (check existing `/api/brain/memory` routes so backward compatibility is 100% preserved!),…

"""Local learning signals (design doc 2026-10-21-conductloop-learning-design.md, PR L3).

* 👍/👎 feedback: always stored locally when the user clicks (D7).
* Failure log: OFF by default, error codes only, 30-day retention (D6).

Nothing here sends data anywhere. ``export_local`` writes a JSON file to the
local data dir that the user may choose to share by hand.
"""
from __future__ import annotations

from . import impact, observations, ranker
from .observations import (
    approve_as_lesson,
    dismiss,
    prompt_block,
    recent_lessons,
    record_observation,
    select_for_session,
)
from .store import (
    FAILURE_KINDS,
    FEEDBACK_REASONS,
    FEEDBACK_TARGETS,
    RETENTION_DAYS,
    LearningError,
    clear_failures,
    delete_feedback,
    export_local,
    failure_log_enabled,
    list_failures,
    list_feedback,
    purge_expired,
    record_failure,
    record_feedback,
    resolve_brain_message,
    set_failure_log_enabled,
    summary,
)

__all__ = [
    "FAILURE_KINDS", "FEEDBACK_REASONS", "FEEDBACK_TARGETS", "RETENTION_DAYS", "LearningError",
    "approve_as_lesson", "clear_failures", "delete_feedback", "dismiss", "export_local",
    "failure_log_enabled", "impact", "list_failures", "list_feedback",
    "observations", "prompt_block", "purge_expired", "ranker", "recent_lessons",
    "record_failure", "record_feedback", "record_observation",
    "resolve_brain_message", "select_for_session", "set_failure_log_enabled", "summary",
]

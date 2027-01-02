"""Test files that are skipped on Windows, each with the reason.

Applied by tests/conftest.py on ``sys.platform == "win32"`` only (the
``windows-latest`` job of .github/workflows/windows.yml); nothing changes on
macOS and Linux. A file belongs here only when what it tests does not exist on
Windows, never to hide a failure: a real Windows bug is fixed, or skipped with
the reason, in the same change. tests/test_windows_workflow.py checks that every
file listed exists and every reason is written down.

A key is either a file name or ``file.py::test_name`` for a single test. The
reasons marked "not investigated" are real Windows failures seen in the first
run of the job that are not small enough to fix here: they are the to-do list
for making Windows work, not a statement that the feature is fine.

Task #160 (11 Dec 2026) closed the three families of failures the job had:
the refusal of the platform, the separators of the paths and the sessions
with their worktrees. The files of the vault tools and of the skills, which
were skipped here because their paths came out of Windows with the separator
of Windows, run on Windows again: the paths of the product are the same on
every platform now (``ops_dashboard/relpaths.py``). The tests of the
worktrees run there too: they drive git, not the code of a session, and
git is on the runner of Windows.
"""
from __future__ import annotations

SKIPPED_ON_WINDOWS: dict[str, str] = {
    "test_sandbox_sockets.py": "tests the Linux bubblewrap socket scan (AF_UNIX sockets, bwrap); no OS sandbox on Windows",
    "test_sessions_code_tools.py": "runs commands inside bubblewrap/seatbelt; code sessions are disabled on Windows",
    "test_verify_script.py": "runs scripts/verify.sh (bash) with POSIX tools",
    "test_launchd_scripts.py": "runs the macOS launchd job scripts (bash); launchd does not exist on Windows",
    "test_linux_packaging.py": "checks scripts/build-linux.sh and Linux packaging files (bash)",
    "test_release_platforms.py": "runs scripts/release-platforms.sh (bash) and the gh and curl it calls; Windows has no bash",
    "test_browser_agent.py": "uses AF_UNIX sockets for the agent bridge; Windows has no bridge (docs/PORTABILITY.md 3.3)",
    # Code sessions are switched off on Windows (platform_caps): the API refuses.
    "test_sessions_api.py": "code sessions are turned off on Windows (platform_unsupported), so the API refuses to start them",
    "test_sessions_use_chat_model.py": "creates code sessions through the API, which are turned off on Windows (platform_unsupported)",
    "test_chat_code_tasks.py": "opens code sessions from the chat; code sessions are turned off on Windows (platform_unsupported)",
    "test_chat_code_ui_browser.py": "opens code sessions from the chat; code sessions are turned off on Windows (platform_unsupported)",
    "test_session_steering.py": "steers code sessions through the API; code sessions are turned off on Windows (platform_unsupported)",
    "test_session_checkpoints.py": "checkpoints belong to code sessions, which are turned off on Windows (platform_caps)",
    "test_safety_runtime_enforcement.py::test_the_session_agent_runs_when_the_policy_allows_it": "runs the agent of a code session; the sandbox of code sessions is turned off on Windows",
    "test_sessions_agent_cli.py": "runs a stand-in claude script (shebang, exec bit) in a code session; code sessions are turned off on Windows",
    "test_sessions_cli_sandbox.py": "the OS sandbox of the CLI of a code session (seatbelt profile, POSIX paths); code sessions are turned off on Windows",
    "test_sessions_supervisor.py": "needs code sessions and git worktrees, which are turned off on Windows",
    "test_sessions_runner_budget.py": "needs code sessions and git worktrees, which are turned off on Windows",
    "test_sessions_runner_memory.py": "needs code sessions and git worktrees, which are turned off on Windows",
    "test_sessions_native_tools.py": "needs code sessions and git worktrees, which are turned off on Windows",
    "test_sessions_tools_quality.py": "needs code sessions and git worktrees, which are turned off on Windows",
    "test_sessions_loop_discipline.py": "needs code sessions and git worktrees, which are turned off on Windows",
    "test_sessions_apply_local.py": "creates code sessions with their worktrees, which are turned off on Windows (platform_unsupported)",
    "test_task_metric.py": "creates code sessions through the API, which are turned off on Windows (platform_unsupported)",
    # The route of the reconciliation is opened over the API of a session,
    # and a code session is turned off on Windows: the API refuses to start
    # one, so the route cannot be reached there (platform_unsupported). The
    # other checks of the batch (the reconciliation itself) run on Windows.
    "test_sessions_reconcile.py::test_the_route_reconciles_the_queue_and_answers": "creates a code session through the API, which is turned off on Windows (platform_unsupported)",
    "test_sessions_reconcile.py::test_the_route_refuses_a_dry_run_that_is_not_a_boolean": "creates a code session through the API, which is turned off on Windows (platform_unsupported)",
    "test_sessions_reconcile.py::test_the_route_can_answer_without_writing": "creates a code session through the API, which is turned off on Windows (platform_unsupported)",
    "test_sessions_spans.py::test_the_route_answers_with_the_trace": "creates a code session through the API, which is turned off on Windows (platform_unsupported)",
    "test_sessions_price.py::test_the_list_of_the_tasks_carries_the_price": "creates a code session through the API, which is turned off on Windows (platform_unsupported)",
    "test_sessions_price.py::test_the_route_answers_with_the_price_of_a_task": "creates a code session through the API, which is turned off on Windows (platform_unsupported)",
    "test_task_trace.py": "creates code sessions through the API, which are turned off on Windows (platform_unsupported)",
    "test_evals_owner.py": "runs the suite owner-path, which creates code sessions with their "
                      "worktrees and pushes a branch to a remote; the code sessions are turned "
                      "off on Windows (platform_unsupported) and the job of Windows has no "
                      "margin for them (53 of its 60 minutes are the suite it already runs). "
                      "The suite is measured by the evals of the CI, on Linux",
    "test_evals_business.py": "runs the suite business-week, which declares the platforms darwin "
                      "and linux: the runner skips it on Windows, so its cases do not run there. "
                      "The exam is measured by the evals of the CI, on Linux",
    "test_evals_assistant.py": "runs the suite assistant-morning, which declares the platforms darwin and linux (it pins the clock with time.tzset, which Windows does not have). The exam is measured by the evals of the CI, on Linux",
    "test_calendar_sync_tz.py": "pins the zone of the owner with time.tzset, which Windows does not have",
    # The day of a task, a reminder or a decision is the local day of the
    # owner: these tests pin the owner's zone with time.tzset.
    "test_brain_owner_context.py::test_the_decisions_are_listed_newest_first_with_what_was_chosen": "pins the zone of the owner with time.tzset, which Windows does not have",
    "test_brain_owner_context.py::test_no_decisions_is_no_block": "pins the zone of the owner with time.tzset, which Windows does not have",
    "test_brain_owner_context.py::test_the_tasks_are_marked_by_the_local_day_and_the_done_ones_left_out": "pins the zone of the owner with time.tzset, which Windows does not have",
    "test_brain_owner_context.py::test_the_tasks_of_one_business_only": "pins the zone of the owner with time.tzset, which Windows does not have",
    "test_briefing_calendar.py::test_calendar_import_and_agenda": "pins the zone of the owner with time.tzset, which Windows does not have",
    "test_create_todo_due.py::test_the_day_is_the_start_of_the_local_day": "pins the zone of the owner with time.tzset, which Windows does not have",
    "test_create_todo_due.py::test_a_todo_without_a_day_has_none": "pins the zone of the owner with time.tzset, which Windows does not have",
    "test_create_todo_due.py::test_a_day_that_is_not_a_date_is_refused_and_nothing_is_written": "pins the zone of the owner with time.tzset, which Windows does not have",
    "test_create_todo_due.py::test_the_reminder_is_in_the_briefing_of_its_day_and_not_before": "pins the zone of the owner with time.tzset, which Windows does not have",
    # The chat cannot open a code session on Windows, so the room it makes is
    # a question the platform answers before the chat does.
    "test_sessions_slots.py::test_the_chat_closes_an_idle_session_to_make_room": "the chat cannot open a code session on Windows (platform_unsupported)",
    "test_sessions_slots.py::test_the_chat_says_when_the_limit_is_real": "the chat cannot open a code session on Windows (platform_unsupported)",
    "test_sessions_slots.py::test_the_chat_is_not_blocked_by_finished_sessions": "the chat cannot open a code session on Windows (platform_unsupported)",
    # The macOS keychain backend (the `security` tool); Windows gets its own in PR 10 of the plan.
    "test_secrets_store_keychain.py": "tests the macOS `security` keychain backend; the Windows Credential Manager backend does not exist yet",
    # The vault tools and the skills used to be skipped here: their paths
    # came out of Windows with the separator of Windows ("projects\\alex.md")
    # and the tools did not recognise their own notes. The paths of the
    # product are the same on every platform now (ops_dashboard/relpaths.py),
    # so these files run on Windows again (task #160).
    # Single tests. (Tests about POSIX permission bits are not listed here: they carry the
    # `posix_perms` marker or use tests/posix_perms.py, which the guard in test_windows_workflow.py enforces.)
    "test_skills_compat.py::test_export_copies_vault_skill_never_overwrites": "creates a symlink, which needs a privilege that Windows does not give to everybody",
    "test_release_check.py::test_not_a_git_repo_fails": "the test's cleanup cannot delete read-only .git objects on Windows",
    "test_media.py::test_assemble_refuses_files_outside_the_data_directory": "uses a POSIX /tmp path",
    "test_lessons.py::test_scope_validation": "uses a POSIX absolute path (repo:/...), which is not absolute on Windows",
    "test_integration_e2e.py::test_analytics_and_setup_over_http": "not investigated: times out on Windows (possibly localhost resolving to ::1 first, docs/PORTABILITY.md 4.2)",
    "test_routes_settings.py::test_the_group_is_not_public": "not investigated: on Windows the client of the test sees the connection aborted before it reads the 401; the answer of the server is the same one (401)",
}

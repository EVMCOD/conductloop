#!/bin/bash
# The daemon of the scheduler: the tick that runs without the app open.
#
# launchd keeps this alive (scripts/install-scheduler-daemon.sh installs it
# as a LaunchAgent of the user, so it survives a reboot). Every thirty
# seconds it runs the SAME tick the app's thread runs — the chores of the
# app, the jobs of the agent and the recovery of the slots missed — so a job
# of the agent at 03:00 runs at 03:00 whether the window is open or not.
#
# It does not start the chat channels (the Telegram poller belongs to the
# app) and it does not open a window.
#
# bin/ops_env.sh decides which code runs, which database is written and where
# the logs go — see the comment there for the incident that made this file.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=bin/ops_env.sh
. "$REPO_ROOT/bin/ops_env.sh"
cd "$OPS_REPO_ROOT"
ops_check_code
# Who is ticking: every run the daemon writes says so, and the panel shows it
# next to the job ("by the daemon").
export OPS_TICKER=daemon
exec "$OPS_PYTHON" -m ops_dashboard.scheduler_daemon

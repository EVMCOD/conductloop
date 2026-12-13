#!/bin/bash
# Install the daemon of the scheduler as a LaunchAgent of the user.
#
# The daemon runs the SAME tick the app runs (ops_dashboard/scheduler.py),
# in a process of its own, every thirty seconds — so a job of the agent at
# 03:00 runs at 03:00 whether the window of the app is open or not.
#
# It is a LaunchAgent and not a LaunchDaemon: it runs as the person who
# owns the notes (the same database, the same keychain), and launchd loads
# it again after a reboot.
#
# The plist is rendered with the paths of this machine: the checkout that
# holds the code, and the folder the logs go to.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LABEL="com.opsdashboard.scheduler"
AGENT_DIR="$HOME/Library/LaunchAgents"
PLIST="$AGENT_DIR/$LABEL.plist"
USER_GUI="gui/$(id -u)"

# The environment of the scripts of the machine: which code runs, which
# database is written and where the logs go.
# shellcheck source=bin/ops_env.sh
. "$REPO_ROOT/bin/ops_env.sh"

mkdir -p "$AGENT_DIR" "$OPS_LOG_DIR"

sed -e "s|__REPO_ROOT__|$REPO_ROOT|g" -e "s|__LOG_DIR__|$OPS_LOG_DIR|g" \
    "$REPO_ROOT/scripts/$LABEL.plist" > "$PLIST"
echo "wrote $PLIST"

# Bootout first (the "not loaded" error is not a failure here).
launchctl bootout "$USER_GUI/$LABEL" 2>/dev/null || true
if launchctl bootstrap "$USER_GUI" "$PLIST" 2>/dev/null; then
    echo "loaded $LABEL"
else
    echo "FAILED $LABEL (will try load -w fallback)"
    launchctl load -w "$PLIST" 2>/dev/null && echo "  loaded via legacy load" \
        || echo "  legacy load also failed"
fi

echo ""
echo "=== The daemon ==="
launchctl list | grep "$LABEL" || echo "(the daemon is not listed)"
echo ""
echo "Its logs: $OPS_LOG_DIR/scheduler-daemon.log"
echo "Its runs: the panel of the jobs (/jobs) says who ticked."

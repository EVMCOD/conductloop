#!/bin/bash
# Install (or re-install) the ops-dashboard LaunchAgents into launchd.
# Uses modern `launchctl bootstrap` syntax (macOS 13+) instead of deprecated
# `launchctl load`. The deprecated syntax caused "Input/output error" failures
# for several agents (revenue, ga, digest) which silently never started.
set -e
OPS_HOME="$HOME/ops-dashboard"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
AGENT_DIR="$HOME/Library/LaunchAgents"
USER_GUI="gui/$(id -u)"

# The daemon of the scheduler (task #175) is a LaunchAgent whose plist is
# rendered with the paths of this machine, so it has its own installer. It
# is installed here too: the person who installs the jobs of the machine
# wants the tick that runs without the app open.
if [ ! -f "$AGENT_DIR/com.opsdashboard.scheduler.plist" ]; then
  "$REPO_ROOT/scripts/install-scheduler-daemon.sh" || \
      echo "the daemon of the scheduler could not be installed (run scripts/install-scheduler-daemon.sh by hand)"
fi

# Patterns to (re)load — one plist per agent
PLISTS=(
  com.opsdashboard.urlwatch.plist
  com.opsdashboard.revenue.plist
  com.opsdashboard.ga.plist
  com.opsdashboard.digest.plist
  com.opsdashboard.logrotate.plist
  com.opsdashboard.watchdog.plist
  # The daemon of the scheduler (task #175): the tick that runs without the
  # app open. Installed by scripts/install-scheduler-daemon.sh, which writes
  # the plist with the paths of this machine.
  com.opsdashboard.scheduler.plist
)

for plist in "${PLISTS[@]}"; do
  src="$AGENT_DIR/$plist"
  if [ ! -f "$src" ]; then
    echo "skip $plist (file not found)"
    continue
  fi
  label="${plist%.plist}"
  # Bootout first (ignore "not loaded" errors)
  launchctl bootout "$USER_GUI/$label" 2>/dev/null || true
  # Then bootstrap fresh
  if launchctl bootstrap "$USER_GUI" "$src" 2>/dev/null; then
    echo "loaded $label"
  else
    echo "FAILED $label (will try load -w fallback)"
    launchctl load -w "$src" 2>/dev/null && echo "  loaded via legacy load" || echo "  legacy load also failed"
  fi
done

echo ""
echo "=== Final status ==="
launchctl list | grep -i opsdashboard || echo "(no opsdashboard agents listed)"

#!/bin/bash
# Remove the ops-dashboard LaunchAgents this script knows about.

set -euo pipefail
USER_GUI="gui/$(id -u)"

for PLIST_NAME in com.opsdashboard.daily com.opsdashboard.scheduler; do
    PLIST_PATH="$HOME/Library/LaunchAgents/${PLIST_NAME}.plist"
    if launchctl list | grep -q "$PLIST_NAME"; then
        launchctl bootout "$USER_GUI/$PLIST_NAME" 2>/dev/null || true
        launchctl unload "$PLIST_PATH" 2>/dev/null || true
    fi
    rm -f "$PLIST_PATH"
    echo "✓ Removed $PLIST_NAME"
done

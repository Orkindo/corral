#!/bin/bash
# Runs on every entry, so a box that has been up for days still gets the latest
# Claude Code. Never fatal: offline or slow, you keep the current version.
set -uo pipefail
TIMEOUT="${CLAUDE_UPDATE_TIMEOUT:-90}"
timeout "$TIMEOUT" claude update
status=$?
if [ "$status" -ne 0 ]; then
    [ "$status" -eq 124 ] && reason="timed out after ${TIMEOUT}s" || reason="exited $status"
    echo "WARN: 'claude update' $reason; continuing with $(claude --version 2>/dev/null)" >&2
fi
exit 0

#!/bin/bash
# Runs as `node` when the box is created: agent defaults, browser tools, SSH key
# and git. Everything lands in volumes, so each step is idempotent. A failing
# step warns and never keeps you out of the box.
set -uo pipefail
cd /workspace || exit 1
BOX=/opt/corral

warn() { echo "WARN: $*" >&2; }

if [ ! -f "$HOME/.ssh/id_ed25519" ]; then
    ssh-keygen -t ed25519 -N '' -f "$HOME/.ssh/id_ed25519" -C corral -q || warn "could not create an SSH key"
fi

node "$BOX/claude-settings.cjs" || warn "could not apply the Claude Code defaults"
python3 "$BOX/codex-settings.py" || warn "could not apply the Codex defaults; check ~/.codex/config.toml"

# A browser for both agents. An entry of the same name you made is kept.
claude mcp get playwright >/dev/null 2>&1 \
    || claude mcp add --scope user playwright -- corral-playwright-mcp >/dev/null \
    || warn "could not register the browser tools with Claude Code"
codex mcp get playwright >/dev/null 2>&1 \
    || codex mcp add playwright -- corral-playwright-mcp >/dev/null \
    || warn "could not register the browser tools with Codex"

# Trust the mounted workspace even when its owner's uid differs from node's.
git config --global --get-all safe.directory 2>/dev/null | grep -qx /workspace \
    || git config --global --add safe.directory /workspace
[ -n "${GIT_AUTHOR_NAME:-}" ] && git config --global user.name "$GIT_AUTHOR_NAME"
[ -n "${GIT_AUTHOR_EMAIL:-}" ] && git config --global user.email "$GIT_AUTHOR_EMAIL"
# A gh login made in an earlier box is still in its volume; ~/.gitconfig is not.
if gh auth status >/dev/null 2>&1; then
    gh auth setup-git || warn "'gh auth setup-git' failed"
fi
exit 0

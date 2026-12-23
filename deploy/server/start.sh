#!/bin/sh
# Runs inside the container before Toolbox.
set -eu
umask 077
mkdir -p "$HOME" "$TOOLBOX_DATA" "$TOOLBOX_AGENT_DIR"
# Copied at every start, so an update can also tighten what the agent may do.
cp /app/deploy/AGENTS.md.example "$TOOLBOX_AGENT_DIR/AGENTS.md"
if [ -n "${LLM_URL:-}" ]; then
  cp /app/deploy/opencode.jsonc.example "$TOOLBOX_AGENT_DIR/opencode.jsonc"
else
  rm -f "$TOOLBOX_AGENT_DIR/opencode.jsonc" # no model, so the agent is off
fi
exec "$@"

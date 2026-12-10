#!/bin/sh
# Convenience entry point for this Cloud workspace; run from a target Git worktree.
set -eu
export AGENT_STATE_DIR=/workspace/shared/agent-collab-state
exec python /workspace/agent-collab/agentctl.py "$@"

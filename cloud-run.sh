#!/bin/sh
# Run from the target worktree. Keep existing cloud self-test reports reachable.
set -eu
tool_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
if [ -z "${AGENT_STATE_DIR:-}" ] && [ "$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null || :)" = /workspace/agent-collab/.git ]; then
    export AGENT_STATE_DIR=/workspace/shared/agent-collab-state
fi
exec python "$tool_dir/agentctl.py" "$@"

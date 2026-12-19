---
name: agent-collab
description: Coordinate Git project work with AgentCollab task cards, checkpoints, verification, diff review and handoff. Use for substantial tasks, resumed work or collaboration across sessions.
---

# AgentCollab

Follow the user and target project rules first. Work from the target Git worktree using `agentctl` or `python PATH/TO/agentctl.py`. Do not discard existing changes, commit, publish or install tools without authorization.

## Start

Read the project rules and relevant documentation. Run `git status --short` and `agentctl brief`; examine staged, unstaged and untracked changes before editing. Preserve changes whose origin is unknown.

For substantial or handoff work, choose a unique ID and define the goal, allowed paths, acceptance checks and owner. Run `agentctl checkpoint start ID --watch PATH` for relevant small files, repeating `--watch` as needed. Fill in the generated task card. The checkpoint records the starting state, not permission to overwrite it.

## Review and verify

Stay within scope. Before handoff inspect `git status --short`, `git diff`, `git diff --cached`, untracked files and watched files. Review additions, deletions, renames, binary and formatting changes as well as behavior. A status or snapshot is not a full diff. Investigate unexpected or overlapping changes; never reset them automatically.

Use `agentctl scope --allow PATH` (repeat for each allowed file or directory) as a read-only path check. It includes pre-existing status and checks both sides of renames; it does not inspect content, ignored files or commits, and is not a substitute for reviewing diffs.

Select configured profiles appropriate to the change, for example `agentctl verify --task ID standard PROFILE`. Inspect the report and exit status. Record commands, results, skipped or manual checks and limitations; do not call an incomplete or failed check passed. Compare diagnostics only to a compatible baseline.

## Handoff and resume

Record completed work, evidence, risks and the next step in the card, then run `agentctl checkpoint handoff ID` and check its output. On resume, run `agentctl brief --task ID --resume`, read the card and handoff, and compare the actual branch, HEAD, index, worktree and watched files before editing. If the state differs or handoff is missing, reconcile it instead of assuming the snapshot is current.

Update project documentation when behavior changes. If multiple agents are used, give them non-overlapping scopes and explicit outputs, then integrate and review independently. These are agent-guided steps, not automatic hooks; they do not replace project-specific tests or authorization. See the AgentCollab README for configuration and recovery details.

If the user asks to resume without an ID, resolve the state directory from the project rules and inspect candidate task cards and handoff metadata read-only. Ask which task if the target is ambiguous; do not infer intent from recency unless the user requested the latest. Once identified, use its ID in the CLI. Report a completed task rather than silently reopening it.

Treat a nonzero or incomplete resume comparison, including a missing comparable HEAD, as unresolved evidence. Inspect and report the limitation; watched hashes or status alone do not prove that the entire workspace is unchanged.

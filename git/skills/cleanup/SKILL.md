---
name: cleanup
description: Clean up git worktrees and branches. Use when the user asks to clean up worktrees, delete merged branches, prune stale branches, or tidy local and origin branches in a repo. Finds every worktree, local branch and origin branch, removes only what is proven merged into the default branch or a named target (including squash merges, detected through gh), and labels every kept item with why it was kept. Dry run by default.
---

# Cleanup Command

Find every worktree, local branch and origin branch in the current repository, remove what is proven merged, and label everything that is kept.

## The script

All the work is done by one script. Run it from inside the repository:

```bash
uv run "${CLAUDE_PLUGIN_ROOT}/scripts/cleanup.py" [--target BRANCH]... [--apply [--remote]]
```

- `${CLAUDE_PLUGIN_ROOT}` is this plugin's install root, typically `~/.claude/plugins/cache/estack/git/<version>/`. If Claude Code does not pre-substitute the variable when you read this file, resolve it yourself: locate the directory containing this SKILL.md and walk up two levels (`skills/cleanup/` to plugin root), then use that absolute path. Do **not** use a path relative to the user's project; `cleanup.py` lives inside the installed plugin, not the target repo.
- The script is **stdlib-only**, so `uv run` needs no setup; if `uv` is unavailable, fall back to `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/cleanup.py" ...`.
- It needs `git` and an authenticated `gh` on every run. A failed precondition exits 2 with a message naming the problem and changes nothing. Exit 1 means an action failed during `--apply`.

## Steps

1. Run the script with no `--apply` (a dry run). Add `--target BRANCH` for each extra branch the user wants merges checked against, beyond the default branch.
2. Show the table to the user verbatim. Explain the hints on kept rows (for example "PR #n closed unmerged", "upstream gone", "idle Nd") so the user can see why each was kept. A hint "PR #n merged into <base>" means the PR was merged into a branch that is not a target; if that base should count, rerun with `--target <base>`.
   Items kept as "active within 24h" include origin branches whose tip commit is under a day old. An item shown as "could not classify" hit a git error and was left alone.
3. Ask the user whether to delete what the table marks for removal, and tell them that removing a worktree also deletes its ignored files (such as `.env`, `HANDOFF.md`, machine-local config and build output). Only on a yes, run the same command again with `--apply`.
4. Origin branches are separate. Ask again, as its own question, before adding `--remote`.

Never pass `--force`, and never delete a worktree or branch by hand: removal goes through the script, which re-checks each item before it deletes it.

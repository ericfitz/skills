---
name: handoff
description: Use when asked to /handoff, "update the handoff", "write the handoff", or "checkpoint", when the session ends, or when the user says they are stopping, going to sleep, or ending the session. Not after each task, decision or merge. Rewrites HANDOFF.md with current state only, routes long-lived knowledge out, and reports everything not yet landed. It never commits, pushes or deploys.
---

# /handoff

End (or checkpoint) the session so the next one can start with `/session:go`. HANDOFF.md
holds only current state: it is replaced, never appended. Long-lived knowledge moves to
where it belongs. Nothing that hasn't landed goes unreported.

## Bundled Script Location

This skill uses `repo-state.sh`, bundled inside its plugin at `scripts/repo-state.sh`.
When you see `${CLAUDE_PLUGIN_ROOT}` below, it refers to this plugin's
install root. If Claude Code does not pre-substitute the variable when you read this file,
resolve it yourself: locate the directory containing this SKILL.md, walk up to the plugin
root, and use that absolute path.

## Where HANDOFF.md lives

Check `<git rev-parse --show-toplevel>/HANDOFF.md` first. If it is absent, use the main
checkout root, the parent of `git rev-parse --path-format=absolute --git-common-dir`, but only in a
real linked worktree (`--git-dir` differs from the common dir) whose common dir is named `.git` or is a
bare repository; a submodule or `--separate-git-dir` checkout uses its own top level only. With no work
tree (`git rev-parse --is-inside-work-tree` is not `true`: inside `.git/` or a bare repository), stop and
say "no work tree here; run from a checkout". (A worktree session shares the main checkout's handoff.)
Write to the file you found. If neither exists, create it at that root (the main checkout root in a
linked worktree, else the top level), so worktree sessions share one handoff. Say which path you wrote.

## Steps

0. **Skip if unchanged:** if this session already ran `/handoff` and since then has made no
   commits, file changes, task updates or decisions, and learned no facts, say
   "HANDOFF.md unchanged", run step 6 (go quiet), and stop. A session woken after its
   end-of-session handoff (for example by an inter-agent message it only read) does not rewrite
   the file.

1. **Collect:** run `bash ${CLAUDE_PLUGIN_ROOT}/scripts/repo-state.sh` from inside the repo. Read the
   current HANDOFF.md (location above), if any. Review this session for: what was done, what is
   in flight, what is blocked, decisions the user made, and facts learned. If you see
   `GITHUB: unavailable`, `MAIN CI: unavailable`, `STATE-CHECKS: FAILED|TIMEOUT|not configured`,
   or `UPSTREAM: none`, treat the dependent facts (merged, deployed, pushed) as unverified: do
   not drop work on their strength, and mark DEPLOYED values `carried over, unverified`.

2. **Sort every item** from the old file and from the session into one of three bins:
   - **Current state** -> the new HANDOFF.md.
   - **Finished work** -> dropped, but only when the facts prove it landed: pushed (`ahead 0`),
     merged (PR closed as merged), or deployed (DEPLOYED line shows the version). Anything else
     stays in IN FLIGHT.
   - **Long-lived knowledge** -> the routing list, using this table:
     | Kind | Destination |
     |---|---|
     | applies to every session in this repo | project CLAUDE.md |
     | situational fact, tool quirk, benign noise | the project's memory store in an inter-agent communication mechanism (such as agentbus or agentmesh), when one is connected; otherwise the project CLAUDE.md (the closest row), and the report says so |
     | `DEFAULTS I CHOSE` line from an earlier session, not ruled on by the user | appended to `docs/DECISIONS-UNRATIFIED.md` (create it if missing; skip a line already there) |
     | human decision, including a default the user confirmed or overruled (delete its line from `docs/DECISIONS-UNRATIFIED.md`) | ADR in `docs/adr/`, plus a one-line "see ADR-NNNN" in the project CLAUDE.md if it keeps coming up |

3. **Route.** Make every move on the routing list. The moves are easy to undo:
   - Tracked files (CLAUDE.md, ADRs, `docs/DECISIONS-UNRATIFIED.md`) are edited but **not committed**.
   - Memories go to the mechanism's project memory store, following that mechanism's usage
     skill (using-agentbus or using-agentmesh).
   Nothing is moved silently: every move appears in the "routed" table in step 7.

4. **Rewrite HANDOFF.md** from this template. Aim for 40 lines or fewer; going over means
   something should be routed out in step 3.
   ```markdown
   # HANDOFF (machine-local, never commit)

   STATE: <commit> on <branch>; clean|dirty (<n> files); upstream ahead/behind; worktrees; open PRs.
   DEPLOYED: <site>: <version> (verified <date> | carried over, unverified)
   IN FLIGHT:
   - <branch/worktree/PR>: <what's left>
   WAITING ON USER:
   - <why>: `<exact command, absolute paths, no redundant cd>`
   - <production gate>: send "Approve: <exact action and target>"
   DEFAULTS I CHOSE:
   - <default or limit picked instead of asking>: <reason> (<YYYY-MM-DD>)
   NEXT:
   1. <ordered next steps>
   ```
   The production-gate line is the message the user sends to clear a permission-classifier
   block on a production action (production deploy, protected infrastructure apply): the
   message must name the exact action and target, for example
   `Approve: terraform apply in infra/environments/prod for #123`. An approval
   recorded in an earlier HANDOFF does not count; it has to be sent in the session that acts.
   DEPLOYED values not re-verified this session are marked `carried over, unverified`.
   DEFAULTS I CHOSE lists each conservative default or limit this session chose instead of asking
   the user, one line each with its reason and the date it was chosen; process steps and things
   the user already decided do not go in. Never carry over a line an earlier session wrote:
   route it (step 2). With no lines, write `DEFAULTS I CHOSE: none`.

5. **Keep it untracked:** if `git -C <dir containing HANDOFF.md> check-ignore -q HANDOFF.md` fails
   (use the directory where the file lives, not the cwd, which may be a worktree), append
   `HANDOFF.md` to that directory's `.gitignore` and say so. Do not commit the `.gitignore` change.

6. **Go quiet (session end only):** for each inter-agent communication mechanism this
   session is connected to (such as agentbus or agentmesh), set your status to idle with a short note
   such as "handoff written", so other agents stop seeing your last working status. Then
   switch to that mechanism's lowest-attention mode, in which only messages addressed directly
   to you wake the session, or nothing does on a mechanism without direct messages (both call
   this parking), following that mechanism's usage skill (using-agentbus or using-agentmesh).
   Decide which mechanisms to park from what this session is registered on, not from which
   binaries are installed. Do this last on each mechanism, after every message, memory write
   and status update there. A mechanism reporting that this session has nothing to park is not
   an error; any other park failure goes in the step 7 report.
   Skip this step for a mid-session handoff.

7. **End with a report** of what was routed and what is not landed:
   - **Routed:** a table (item, destination, file path or memory id) of every move made in
     step 3, so the user can revert any of them. Omit it if nothing was routed.
   - **Not landed:** everything uncommitted, unpushed, unmerged or undeployed, each with the
     command that would land it (absolute paths), for example
     `git -C /path/to/repo push origin feat/x`, `gh pr merge 123 --squash`.
   - **Park failures:** each step 6 park failure other than "nothing to park", with the
     mechanism and its error. Omit it if there were none.

## Rules

- `/handoff` never commits, pushes or deploys. It only writes HANDOFF.md, makes routing
  edits, goes quiet on each connected inter-agent communication mechanism at session end (step 6), and
  reports.
- `/handoff` never prompts the user or stops for approval, including for routing moves and
  memory writes. If an item's destination is unclear, pick the closest row of the routing
  table and say so in the report.
- History is dropped by design. The record of finished work is git log, merged PRs and closed
  issues.
- Mid-session, run only when asked, with the same steps.
  Per-task progress lives in git, PRs and inter-agent task lists, not in repeated handoffs.

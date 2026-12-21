# git:cleanup: clean up worktrees and branches from any agent harness

Status: approved by Eric 2026-12-20
Requested by: agentmesh-workflow (AgentBus dm/skills seq 10394), on Eric's behalf

## Intent

Parallel agent sessions (Claude Code, Codex in `~/.codex/worktrees/*`, Antigravity) leave
worktrees and branches behind. agentmesh has 98 worktrees and 70 local branches; one local
branch is merged into `main` and 33 into `part-2`. Eric wants one command that finds every
worktree and branch in a repo, removes the ones that are done, and labels the rest so he can
sort them at a glance, wherever they live and whatever they are named. First run: a dry run on
agentmesh.

Success: a dry run on agentmesh gives a table Eric can trust at a glance; `--apply` removes
what the table says; nothing with unique work is ever lost.

## Use case

Eric, alone, running it locally on his own GitHub-hosted repos with `gh` authenticated. Tens to
about a hundred worktrees and branches per repo. Not exposed to anyone else.

## Goals

- Discover every worktree (`git worktree list --porcelain -z`), every local branch, and every
  branch on `origin`. No assumption about worktree location or branch naming.
- Classify each item as remove/delete or keep, and print the evidence or the reason.
- For kept unmerged work, print hints that help Eric decide by hand (closed PR, upstream gone,
  idle days).
- Dry run by default; `--apply` acts on local items; `--remote` (only with `--apply`) also
  deletes remote branches.
- Work in any repo, from any of its worktrees.

## Non-goals

- Remotes other than `origin`; hosts other than GitHub (the script requires `gh`).
- Deleting unmerged work, even when it looks abandoned (Eric's decision: label, don't delete).
- Cleaning stashes, tags, or reflogs.
- Interactive per-item prompting (the dry-run table is the review step).

## Anti-goals (failure even if it "works")

- Removing a worktree or branch that holds work found nowhere else: uncommitted, untracked or
  staged changes, an operation in progress, or commits not on a target.
- Removing a worktree a live agent session just created (clean, on `main`, nothing committed
  yet).
- Touching the remote without the explicit `--remote` flag.

## Off-the-shelf options

`git-trim`, `git-delete-merged-branches` and `git-sweep` delete merged branches, but none
handles worktrees, none checks that a merged PR's head equals the branch tip, and none knows
about patch-id merges into a non-default target. `gh` has no cleanup command. Recommendation:
build.

## Approaches

1. **Stdlib Python script run with `uv run` (picked, Claude's call).** Matches most of this
   repo; the classification is several pieces of evidence per item, which is easy to test
   against real fixture repositories.
2. **Bash script.** Matches `session/scripts/*.sh`, but per-item evidence, PR JSON and patch-id
   comparison are hard to test and to keep bash/zsh safe.
3. **Adopt git-trim.** Covers branches only; worktrees and the PR-head check would still need
   building.

## Decided by Eric

- Home: a new `git` plugin with one skill, `cleanup` (`/git:cleanup`). (2026-12-19)
- Dry run by default, `--apply`, separate `--remote` flag; `git branch -d` except where the
  report names stronger evidence (from the request Eric approved).
- Unmerged work is always kept, with review hints; never deleted by the tool. (2026-12-20)
- PR evidence requires a target base: a merged PR counts only when its base branch is a target; fail closed. (2026-12-20)

## Design

### Command

```
uv run ${CLAUDE_PLUGIN_ROOT}/scripts/cleanup.py [--target BRANCH]... [--apply [--remote]]
```

The SKILL.md runs the dry run, shows the table, and asks the user before re-running with
`--apply`, and separately before adding `--remote`. The script resolves the repository from the
current directory and works from any worktree.

### Preconditions (fail fast, name the offender, exit 2, change nothing)

- Inside a git work tree.
- `gh` is installed and authenticated (`gh auth status`); `origin` exists and is a GitHub repo.
- `refs/remotes/origin/HEAD` resolves to the default branch; otherwise fail with
  "run `git remote set-head origin --auto`".
- Every `--target` exists on `origin` after the fetch.
- `--remote` needs `--apply`.

### Fetch

Every run (dry run included) starts with `git fetch --prune origin`, so the dry run and the
apply that follows it classify against the same view of `origin`. The fetch updates only
remote-tracking refs; the dry run changes no branch, worktree or remote.

### Targets

The default branch plus each `--target`. A commit is "on a target" when it is reachable from
`origin/<target>` or from the local branch of that name.

### Evidence that a tip is merged (first match wins, reported)

1. `ancestor of <target>`: `git merge-base --is-ancestor <tip> <target-ref>`.
2. `PR #n merged into <base>`: a merged PR whose head branch is this branch, whose `headRefOid`
   equals the current tip, and whose base branch is a target. A PR merged into a non-target base
   is no evidence; the row is kept with the hint `PR #n merged into <base>`. A tip that moved after the merge is not merged. Covers squash merges.
3. `patch-id on <target>`: no merge commit in `<target-ref>..<tip>` (`git cherry` skips merges) and
   every line of `git cherry <target-ref> <tip>` starts with `-`. Covers rebase merges and single-commit squashes.

PR data comes from one `gh pr list --state all --limit 1000 --json
number,state,headRefName,headRefOid,baseRefName` per run (`shortcut: 1000 PRs, paginate if a repo
exceeds it`; the script warns when it hits the limit).

### Keep rules (checked first; the first that applies is the reason)

Worktrees:
- the main worktree; the worktree the script runs from;
- locked;
- an operation in progress in that worktree's git dir (`rebase-merge`, `rebase-apply`,
  `MERGE_HEAD`, `CHERRY_PICK_HEAD`, `REVERT_HEAD`, `BISECT_LOG`);
- any change in `git status --porcelain --untracked-files=normal` (read without the optional index lock, so the check neither rewrites the index nor depends on `status.showUntrackedFiles`) (staged, unstaged, untracked; ignored files do not
  count, and `git worktree remove` deletes them with the worktree);
- active within 24h (age guard);
- HEAD not merged by the evidence above.

A worktree whose directory is gone (`prunable`) is pruned. A worktree on a branch is removed
only when that branch is also deleted or its HEAD is merged; a detached worktree is removed when
its HEAD is merged.

Local branches:
- the default branch, any `--target`, a branch checked out in a kept worktree;
- an open PR with this head;
- active within 24h;
- not merged.

Remote branches (`origin/*`):
- `HEAD`, the default branch, any `--target`;
- protected on GitHub (`gh api --paginate repos/{owner}/{repo}/branches?protected=true`);
- an open PR with this head;
- a kept local branch of the same name;
- tip committed under 24h ago (age guard; **human decision, Eric, 2026-12-20, #197**: remote rows
  get the same guard as worktrees and local branches);
- not merged.

Remote branches are always classified and shown; they are deleted only with
`--apply --remote`.

### Review hints for kept, unmerged items

Appended to the reason, all that apply: `PR #n merged into <base>` (non-target base), `PR #n closed unmerged`, `upstream gone` (local branch
whose configured upstream no longer exists), `idle <N>d` (days since last activity). No
thresholds: the hints sort, they never delete.

### Could not classify

A git, value or OS error while classifying one item keeps that item with the reason
`could not classify: git <subcommand> failed` (or the error class name); the run goes on and
nothing is deleted for it.

### Age guard

A worktree, local branch or remote branch whose last activity is under 24 hours old is kept with reason
`active within 24h`. Last activity: for a worktree, the newest of its `HEAD` reflog entry and
its index file's modification time; for a branch, its newest reflog entry, else its tip's
committer date; for a remote branch, its tip's committer date. This protects a worktree a live agent just created. The limit is a constant
(`shortcut: fixed 24h guard, add --min-age if a run needs a different window`).

### Actions (only with `--apply`)

Order: worktrees, then `git worktree prune`, then local branches, then remote branches.

- Worktree: re-read its HEAD; if it changed since classification, skip it (`changed during
  run`). Otherwise `git worktree remove <path>` (never `--force`). If git refuses (submodules, a
  change made since classification), the item is reported `failed` with git's message and the
  run continues.
- Local branch: re-read the tip; if it changed since classification, skip it (`changed during
  run`). Otherwise `git branch -d` when git's own merged check passes (ancestor of HEAD or of the
  upstream); for the other verified evidence (ancestor of a different target, PR merged,
  patch-id), `git branch -D`, and the row names the evidence.
- Remote branch: `git push --force-with-lease=refs/heads/<b>:<sha> origin :refs/heads/<b>`, so
  the delete fails if the branch moved since classification.

Every failure is reported, the run continues, and the exit status is 1 if anything failed, 0
otherwise.

### Output

A table, one row per item: kind (`worktree`/`local`/`remote`), name or path, action
(`remove`, `prune`, `delete -d`, `delete -D`, `delete remote`, `keep`), and reason or evidence
with hints. Then a count per kind and action. With `--apply`, each row also shows the outcome
(`done`, `failed: <git message>`, `skipped: changed during run`).

### Persistent state

- Second run: idempotent; removed items are gone, so the table shows only what is left.
- Overlapping runs: git's ref and worktree locks serialize the writes; a loser's command fails
  and is reported `failed`. The tip re-read and the lease make a stale classification safe.
- A failed run's leftovers: a half-removed worktree shows as `prunable` and is pruned on the
  next run.

### Plugin files

New plugin `git` (category `development`) per the CLAUDE.md "Derived artifacts" checklist:
`plugin.json` (version `0.1.0`), marketplace entry, `PLUGINS` and `SCRIPTS` in
`verify-marketplace.sh` (no `runfiles.py`: the script writes no files), Codex manifests, README
section and plugin count, `requirements.json` (git and gh required, plus the gh auth session).
It hands nothing to another plugin, so `docs/ARCHITECTURE.md` is unchanged. The skill stays
model-invocable so an agent can run the dry run; its SKILL.md requires the user's explicit yes
before `--apply` and again before `--remote`.

### Tests

pytest against real repositories built in `tmp_path` with a bare `origin`, and a fake `gh` on
`PATH` that replays recorded JSON: merge, squash (PR merged), a tip moved after its PR merged,
rebase (patch-id), merged into a second target only, a dirty worktree (staged, unstaged,
untracked each), a locked worktree, a worktree mid-rebase, a detached HEAD on a target, a
prunable worktree, an under-24h worktree, an open PR, a protected remote branch, review hints,
a tip moved between classification and action, and a second run.

## Left to the builder

Table formatting; internal module layout.

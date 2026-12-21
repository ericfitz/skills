---
name: bump
description: Update dependencies safely across Go, Python, and Node ecosystems. Use when the user asks to bump, update, or upgrade dependencies, packages, or deps; run a dependency bump/upgrade; fix Dependabot or security advisories; or refresh outdated packages. Triggers on phrasings like 'bump the deps', 'bump dependencies on <branch>', 'update packages on main', or 'run a dep upgrade'. Auto-detects ecosystems (Go/Python/Node), applies safe patch and minor updates with build, test, and lint validation, bisects failures to isolate bad packages, and surfaces a prioritized plan for major or held packages that need manual review.
---

# Bump Command

Analyze dependencies across all ecosystems, check for security vulnerabilities, auto-update safe packages, and produce a plan for packages that need manual attention.

## Architecture

This skill is a **thin orchestrator**. All provider mechanics — detecting ecosystems, listing outdated packages, running audits, querying GitHub, applying updates, validating, and driving PRs — live in the `bumplib` CLI and its adapters. The skill's job is the parts that require judgment and git-generic flow control: branch management, categorization display, changelog research, bisect strategy, the prioritized plan, and the final report.

**The CLI.** Every provider call goes through one command:

```bash
uv run "${CLAUDE_PLUGIN_ROOT}/scripts/bump.py" <axis> <name> <verb> [args...]
```

- `${CLAUDE_PLUGIN_ROOT}` is this plugin's install root — typically `~/.claude/plugins/cache/estack/dependencies/<version>/`. If Claude Code does not pre-substitute the variable when you read this file, resolve it yourself: locate the directory containing this SKILL.md and walk up two levels (`skills/bump/` → plugin root), then use that absolute path. Do **not** use a path relative to the user's project — `bump.py` lives inside the installed plugin, not the target repo.
- The scripts are **stdlib-only**, so `uv run` needs no setup; if `uv` is unavailable, fall back to `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/bump.py" ...`. Below this is written as `bump.py` for brevity.
- **Axes:** `ecosystem` (`go`|`python`|`node`), `codeHost` (`github`|`none`), `issueTracker` (`github`|`none`).
- Each verb prints **exactly one JSON value** to stdout. Output shapes are defined in `reference/contracts.md` — read it to know what each verb returns. For `audit`, `alerts`, `prs` and `issues`, adapters **degrade gracefully**: a missing tool (`gh`, `govulncheck`, `pip-audit`, …) yields the empty contract shape (`[]`, empty `Context`) rather than an error, and prints a `warning: <tool> not found; <what> skipped` line on stderr, where `<what>` is `go audit`, `node audit`, `python audit`, `alerts`, `prs` or `issues`; a tool that ran and failed is an error, never empty (`bump.py` exits 1), and so is one that printed nothing or output of the wrong shape. `outdated` also returns `[]` when its tool is missing or fails, and prints a `warning: ` line saying which (see Error Handling).
- The special `none` adapter is a no-op returning fixed empty shapes; use it whenever an axis resolves to `none`.

Save each verb's JSON to a temp file as you gather it, so later phases can re-read it without re-running the command.

## Usage

```bash
/bump              # Auto-detect ecosystems, process all
/bump go           # Go ecosystem only
/bump python       # Python ecosystem only
/bump node         # Node.js ecosystem only
```

Aliases: `py` → python; `npm`/`pnpm`/`js`/`ts` → node.

- First positional arg: ecosystem name. If omitted, auto-detect all present ecosystems.
- If a specified ecosystem is not present in the project, display what was detected and exit.

## Process

### Phase 0: Parse Arguments and Detect Ecosystems

1. Parse the user's request for an ecosystem hint:
   - `go` → Go only. `python`/`py`/`pip`/`uv` → Python only. `node`/`npm`/`pnpm`/`js`/`ts` → Node only.
   - If invoked via the `/bump` wrapper, the user's arguments are the skill's args — parse them the same way.
   - No hint → auto-detect all ecosystems.
   - Run from a subdirectory, `bump.py` still covers the whole repository: the ecosystem verbs and `categorize` work from the git top level (the working directory only outside a repository).

2. Detect each candidate ecosystem via the CLI:
   ```bash
   bump.py ecosystem go detect
   bump.py ecosystem python detect
   bump.py ecosystem node detect
   ```
   Keep every ecosystem whose `detect` returns `present: true`. The dict also carries `packageManager` (e.g. `uv`/`pip`, `pnpm`/`npm`; empty for Go) and, for Go, `workspace` (true when `go.work` exists). It also carries `projects`: `[{"dir": <repo-relative dir, "." for the root>, "members": [<dirs whose manifests belong to it>]}]`, the independently locked units this run covers (Python/uv: one per tracked `uv.lock`, so a nested uv project such as `writing/skills/boring` is its own project; Go and Node: the root plus its workspace directories). Keep every ecosystem's `projects` for Phase 5. If an explicit ecosystem arg was given, run only that one.

3. If an argument was given but that ecosystem's `detect` reports `present: false`:
   - Display which ecosystems WERE detected, then: `Ecosystem "<arg>" not detected in this project.` and exit.

4. If multiple ecosystems detected and no argument given, display and process all:
   ```
   Detected ecosystems:
     Go (go.mod)
     Python/uv (pyproject.toml + uv.lock)
       projects: ., writing/skills/boring
     Node/pnpm (pnpm-lock.yaml)

   Processing all ecosystems.
   ```

### Phase 1: Resolve Axes (code host + issue tracker)

Determine which non-ecosystem adapters to use. This mirrors `config.resolve_adapter`:

1. Read `.bump-config.json` from the project root if present.
2. Get the remote: `git remote get-url origin 2>/dev/null`.
3. For each of `codeHost` and `issueTracker`:
   - If `.bump-config.json` sets the axis explicitly (e.g. `"codeHost": "github"`), use that value.
   - Else if the remote URL contains `github.com`, use `github`.
   - Else use `none`.

Record `HOST` (codeHost adapter) and `TRACKER` (issueTracker adapter) for later phases. `none` on either axis means the corresponding gather calls return empty shapes — no special-casing needed.

Then resolve `BASE_BRANCH`, the repo's default branch. It is never assumed to be `main`.
- `HOST` is `github`: `bump.py codeHost github default-branch` returns `{"ok": true, "branch": ..., "source": ...}`. It tries the `origin/HEAD` symbolic ref (minus `origin/`), then `gh repo view --json defaultBranchRef`.
- Otherwise: read the `origin/HEAD` symbolic ref with `git symbolic-ref --short refs/remotes/origin/HEAD` and remove the `origin/` prefix.
- If unresolved (`ok` is false, or the command fails): report the `output` verbatim (it names every attempt), ask the user which branch is the base, and do not continue until answered. Never fall back to `main` silently.

Record `BASE_BRANCH` for Phases 2, 8, 9, and 11.

### Phase 2: Branch Management

This phase decides **where** the bump happens and sets a mode later phases depend on:

- **`MODE=pr`** — work on a fresh bump branch off `$BASE_BRANCH`, integrated via a pull request (Phase 9). Used whenever the effective working base is `$BASE_BRANCH` **and** `HOST` is `github`.
- **`MODE=direct`** — work committed directly to the current branch, no pull request.

Record the chosen mode; Phases 7, 9, and 11 read it.

1. Current branch: `git rev-parse --abbrev-ref HEAD`.

2. If current branch is NOT `$BASE_BRANCH`:
   - Display: `Current branch: <branch-name>`.
   - Ask: "You're not on <BASE_BRANCH>. Would you like to switch to <BASE_BRANCH> before bumping dependencies?"
   - **No** → set `MODE=direct`, continue on the current branch (no bump branch, no PR; commits land here).
   - **Yes**:
     a. Check uncommitted changes: `git status --porcelain`.
     b. If any: `git stash push -m "bump-auto-stash"`; record `STASH_APPLIED=true`.
     c. `git checkout "$BASE_BRANCH" && git pull`.
     d. Record `ORIGINAL_BRANCH=<branch-name>` for cleanup in Phase 11.
     e. Effective base is now `$BASE_BRANCH` — fall through to step 3.

3. If on `$BASE_BRANCH` (started there or just switched):
   - `git pull` to bring `$BASE_BRANCH` up to date.
   - **If `HOST` is `github`** (from Phase 1): set `MODE=pr`. Create a dedicated bump branch so `$BASE_BRANCH` is never modified directly:
     ```bash
     BUMP_BRANCH="chore/bump-deps-$(date +%Y%m%d-%H%M%S)"
     git checkout -b "$BUMP_BRANCH"
     ```
     Record `BUMP_BRANCH` for Phases 9 and 11. Display: `Working on bump branch: <BUMP_BRANCH> (will open a PR into <BASE_BRANCH>)`.
   - **If `HOST` is not `github`:** a PR cannot be opened. Display: `Remote is not GitHub -- cannot open a pull request. Committing directly to <BASE_BRANCH> instead.` Set `MODE=direct`, continue on `$BASE_BRANCH`.

### Phase 3: Cache Refresh

For each detected ecosystem, clear stale package metadata so checks hit the latest versions:

```bash
bump.py ecosystem <eco> cache-clear
```

For Node this runs `pnpm store prune`, deletes the `metadata*` directories in pnpm's cache dir (the registry metadata `pnpm outdated` reads `latest` from), and runs `npm cache clean --force`. Returns `{"warnings": [...]}` (no-op for Go). **Config override:** if `.bump-config.json` sets `ecosystems.<eco>.cacheClear` to a non-empty string, run that shell command **instead** of the CLI call (the CLI only runs the adapter default).

Display: `Cache refreshed for: <list of ecosystems>`.

### Phase 4: Gather

Collect data from every source. Save each JSON payload to a temp file.

**Per ecosystem:**
```bash
bump.py ecosystem <eco> outdated    # -> [UpdateRecord, ...]
bump.py ecosystem <eco> audit       # -> [Advisory, ...]
```

Both cover **every** project `detect` listed. Python/uv `outdated` reads each project's `uv.lock` (`uv tree --outdated --frozen --all-groups`, no venv needed) and sets each record's `location` to that project's lockfile and `kind` to `direct` (declared by the project) or `transitive` (reached through another package); `audit` sets each advisory's `location` the same way.

**Once, shared across ecosystems** (using `HOST`/`TRACKER` from Phase 1):
```bash
bump.py codeHost   <HOST>    alerts   # -> [Advisory, ...]  (Dependabot; [] if gh missing, with a warning, or none)
bump.py codeHost   <HOST>    prs      # -> Context(pullRequests=[...])
bump.py issueTracker <TRACKER> issues # -> Context(issues=[...])
```

If `HOST`/`TRACKER` is `none`, these return empty shapes — no error, nothing to skip.

**Merge advisories:** the full advisory set = (union of every ecosystem's `audit`) ∪ (`codeHost alerts`). Pass them all to `categorize` unmerged: it merges advisories per package itself (highest fixed version, first known current version, every id) and keeps an advisory from a project this run does not cover separate from the covered ones. It also keeps an advisory with no fixed version, an advisory marked `meta.needsPlan` that has a fix, and the plain fixed advisories apart from one another (three ways), so no one hides another. Keep the issues/PRs context for the plan and to flag complications in Phase 5.

**Warnings:** each call may also print `warning: ` lines on stderr. Keep every one verbatim for the Warnings section of the Phase 11 report. A `warning: ... skipped` line means that source was not checked; its advisories or context are unknown, not empty (see Error Handling).

### Phase 5: Categorize and Display

Gather the exclusion/skip inputs the way the original skill did, then let the CLI categorize:

1. **Exclusions & holds** — the CLI's categorize path already merges `## Bump Exclusions` bullets from `CLAUDE.md` (root or `.claude/CLAUDE.md`) and `exclude`/`hold` from `.bump-config.json` (via `config.merged_exclusions`). You do **not** need to pass those; they are read from disk.
2. **Pinned packages** — scan manifests for pin comments and collect the package names:
   - `go.mod`: `// pinned:` after a require entry.
   - `package.json`: `"//pinned"` keys / comments adjacent to a version.
   - `pyproject.toml` / `requirements.txt`: `# pinned:` after a dependency.
   Pass these names in the payload's `exclude` list (they merge with the disk exclusions).
3. **Go replace targets** — read each `go.mod` and collect the module paths that are targets of `replace` directives. Pass them as `replaceTargets`, each `{"project": "<detect project's dir (the workspace root for a go.work member)>", "name": "<module path>"}`, so a replace in one project does not skip the module in another; the categorizer routes them to **Skipped** (never updated); an advisory on one is reported in Needs Plan as a replaced module.

Build a single payload combining all ecosystems and pipe it to the categorize path:

```bash
echo '{
  "updates":        [ ...every ecosystem'\''s outdated records... ],
  "advisories":     [ ...merged advisories from Phase 4... ],
  "exclude":        [ ...pinned package names... ],
  "replaceTargets": [ ...{project, name} per go replace target... ],
  "projects":       [ ...every ecosystem'\''s detect.projects, merged by dir... ]
}' | bump.py categorize
```

`projects` is optional (default: the root project alone, which treats a manifest in any subdirectory as a separate project this run does not cover). Categorize matches each advisory to the update record of its **own** project, so two projects locking one package at different versions are judged separately, and adds a `project` key to every item; Phase 7 groups on it.

`bump.py categorize` reads the payload JSON from stdin (optional `--root DIR`, default the git top level), merges disk exclusions/holds, and prints a `Categories` value with four buckets: `securityFixes`, `safe`, `needsPlan`, `skipped` (each an UpdateRecord with an added `reason`, and `advisory` when one applies). See `reference/contracts.md`.

**Categorization rules.** The rules below marked *(CLI)* are mechanically enforced by `bump.py categorize` from bump level, exclude globs, holds, replace targets, and pins. Rules marked *(judgment)* are not implemented by the categorizer — they are applied by you, the skill, when reading gathered issues/Dependabot context/changelogs, and should route a package into Needs Plan manually even though the CLI would otherwise call it safe:
- **Security Fix** (auto-apply) *(CLI)*: patch/minor bump that resolves an advisory, not excluded/held/pinned. Major security fixes go to Needs Plan. Rule: an advisory with no fixed version beside an update leaves the update a plain update (Safe, or Needs Plan by its own rules) and the advisory goes to Needs Plan as its own item, so a package can appear twice; the same holds for an advisory carrying `meta.needsPlan`. An advisory on a package with no update record (a transitive dependency) becomes a `kind: "transitive"` record from the advisory's current and fixed versions and is bucketed by the same rules.
- **Advisories the CLI cannot act on** *(CLI)*: no fixed version (the reason is the advisory's `fixNote` when it has one, for example npm's `fix available; npm audit does not name the version`), no known current version (Dependabot does not report one; `bump` is `"unknown"`), a manifest in a directory no detected project covers (a separate project this run does not cover, named in the reason), a Go toolchain advisory (standard library or `toolchain`: raise the `go` or `toolchain` directive), or an advisory whose current and fixed versions are different strings that `categorize` ranks equal (for example `1.0` and `1.0.0`; `cannot order <current> and fix <fixed>`) all go to Needs Plan. `categorize` orders two versions of one release by their pre-release, so an update record from one pseudo-version or pre-release to a newer one is a real update and is not skipped, and an advisory whose current is below its fix in that order (two pseudo-versions, `2.0.0rc1` against `2.0.0`) is a Security Fix. A record whose `latest` is below the advisory's fix is a plain update and the advisory is placed on its own, since the record does not fix it. An advisory on an up-to-date record goes through the advisory rules: Security Fix or Needs Plan when the installed version is below the fix, Skipped as already fixed when it is at or above it. No advisory is dropped. A Go advisory carries `advisory.meta.level` (`symbol`: the vulnerable code is called; `package`: imported but not called; `module`: required only) and an npm advisory may carry `advisory.meta.fixVia` (`name@version`, the direct dependency npm proposes to change, which can be a downgrade): name both in the plan.
- **Safe Update** (auto-apply) *(CLI)*: patch or minor bump, not excluded/held/pinned, not a major, not a replace target.
- **Renamed Go module** (Needs Plan) *(CLI)*: `ecosystem go outdated` reads each outdated module's target `go.mod` and marks a record whose `module` line differs from the requested path (`meta.renamedTo`, plus `meta.lastVersionWithPath`, the last version still under the old path or `""`). Go cannot fetch the new versions under the old path, so the record goes to Needs Plan, whatever its bump level, security advisory attached. The reason names the old path, new path and latest version; offer `lastVersionWithPath` as an attainable target and the new import path as the manual migration. Never auto-apply it.
- **Needs Plan** (never auto-apply): major bumps, excluded/held/pinned packages, and major security fixes are routed here by the CLI *(CLI)*; additionally, treat a package as Needs Plan yourself *(judgment)* when GitHub issues or Dependabot context indicate complications the categorizer can't see.
- **Skipped** *(CLI)*: replace-directive targets (an advisory on one is reported in Needs Plan as a replaced module, with `; advisory not applied` in its reason, and is never a Security Fix), up-to-date packages, and advisories whose current version is already at or past the fix.

**Display** the four categories per ecosystem using the original table formats:

```
=== Go Ecosystem Analysis ===

Security Vulnerabilities:
-----------------------------------------
Severity   Package                          Current    Fix        CVE
-----------------------------------------
CRITICAL   github.com/foo/bar               v1.2.3     v1.2.5     CVE-2024-XXXXX
-----------------------------------------
Total: 1 package

Safe Updates (will be applied):
-----------------------------------------
Package                          Current    Target     Type
-----------------------------------------
github.com/gin-gonic/gin         v1.10.0    v1.11.0    minor
golang.org/x/text                v0.21.0    v0.21.1    patch
-----------------------------------------
Total: 2 packages

Needs Plan (will NOT be auto-applied):
-----------------------------------------
Package                          Current    Latest     Reason
-----------------------------------------
github.com/jackc/pgx/v4          v4.18.3    v5.8.0     Major (v4 -> v5)
-----------------------------------------
Total: 1 package

Skipped: 2 replace directives
```

Repeat per ecosystem (Node's format additionally distinguishes override updates and security fixes — keep those sub-tables when the data has them). If no exclusions were found from any source, note `No exclusion rules found.`

**Note on transitive/override updates:** a transitive security fix in Security Fixes is applied like any other spec (`name==X.Y.Z`, `name@X.Y.Z`, `module@vX.Y.Z`); each adapter's `apply` moves a transitive package through the lockfile, within the range its dependents declare (uv moves it as far as its constraints allow). Every ecosystem's `apply` reads the result back and returns a fix that did not land (typically one outside the dependents' range, which for uv is a package left `below target`) in `notApplied` instead of `applied`; see Phase 7. Node override entries and other version pins are surfaced in the display and Phase 10 manual plan; they are not auto-applied.

### Phase 6: Changelog Research (Needs-Plan majors)

For each Needs-Plan **major** update, attempt to fetch changelog context — **GitHub releases only**, no web searches. Extract `owner/repo` from the module path (Go `github.com/foo/bar` → `foo/bar`) or registry metadata, then:

```bash
gh api repos/OWNER/REPO/releases/latest --jq '.tag_name + ": " + .body' 2>/dev/null
```

If the fetch fails or the package is not on GitHub, skip gracefully — this is supplementary, used to enrich the Phase 10 plan.

### Phase 7: Apply, Validate, and Bisect

Apply the auto-apply buckets (security fixes first, then safe updates) per ecosystem, then validate. Build **fully-qualified specs** for `apply`:

- **Go:** `module@vX.Y.Z` (e.g. `github.com/foo/bar@v1.2.5`)
- **Node:** `name@X.Y.Z` (scoped: `@scope/name@X.Y.Z`)
- **Python (uv):** `name==X.Y.Z` (pip variant accepts the same spec form)

**Group by ecosystem and item `project`.** Each (ecosystem, project) pair is one apply/validate unit: pass `--project <dir>` with the items' `project` value (`.` for the root; Python/uv is the only ecosystem with other values, Go and Node accept only `.`). A bump never mixes projects in one `apply`, and each unit is validated and bisected on its own.

**Preflight, before the first apply.** A bump writes only the paths an `apply` result can list in `filesModified`: each detected project's manifest and lockfile (Go `go.mod` and `go.sum`; the Node manifest, workspace member manifests and lockfile; Python `pyproject.toml` and `uv.lock`, or `requirements.txt`), and for Go also `go.work`, `go.work.sum`, each in-repository member's `go.mod` and `go.sum`, and `vendor/`. Run `git status --porcelain --untracked-files=all -- <those paths>` once, over every detected project. If any path is modified, staged or untracked, **stop the run before any apply**: touch nothing, name each path, and say "commit or stash these first". Unrelated dirty files are allowed; the run neither resets nor commits them. This is the only protection for a user's own edit to a file the bump writes, so a reset can never discard it and a commit can never carry it. It also covers the leftovers of a killed run: a lockfile, a manifest or a `vendor/` change left behind makes the next run stop here, in `MODE=direct` and in `MODE=pr` started on the base branch alike (Phase 2 stashes only on the branch-switch path, which stashes tracked changes but not untracked files); the user commits or discards them and runs again.

**Reset this unit's files.** Every reset below means this unit's `filesModified` (the list its latest `apply` result returned, including an `error` result), one entry at a time, never the whole tree. The preflight guarantees none of these paths held the user's work:
1. When git tracks the entry (`git ls-files --error-unmatch -- <entry>` exits 0; a directory holding tracked files counts): `git checkout -- <entry>`.
2. Then `git clean -fdq -- <entry>` removes what the step created (a new lockfile, new files under `vendor/`).

Run the two steps per entry; never pass several entries to one `git checkout`: one untracked entry makes it exit 1 and restore nothing. Run nothing when the list is empty. A reset never names a path from another unit's `filesModified`.

**Apply all at once, then validate:**
```bash
bump.py ecosystem <eco> apply --project <dir> <spec> <spec> ...   # -> {"applied":[...], "filesModified":[...]}  (paths repo-relative; every ecosystem also returns "notApplied" on success)
bump.py ecosystem <eco> validate --project <dir>                   # -> {"build":"pass"/"fail", "build_output":..., "test":..., "lint":...}
```
`validate` returns per-step `pass`/`fail` plus truncated `_output` (Go/Node run build+test+lint; Python runs test+lint only — no build step). Python/uv runs only what the project declares: a step whose tool the project's `pyproject.toml` does not name (pytest, ruff) comes back `"skipped"` with `<step>_output` saying none is declared. `"skipped"` is neither a pass nor a failure: report it, never bisect on it. **Config override:** if `.bump-config.json` sets `ecosystems.<eco>.{build,test,lint}` commands, run those shell commands directly instead of `validate` (the CLI's `validate` uses only the adapter defaults).

**If `apply` returns an `error` field:** nothing was durably applied (the tree may hold partial changes). Reset this unit's `filesModified` (the `error` result lists it), record every spec in the batch as problematic with the error tail, and fall through to the one-at-a-time re-apply below to isolate which spec (if any) can land — a spec whose solo `apply` also errors is recorded with its error and skipped. Never proceed to validate or commit on an `error` result. If the Go result carries `renamed` (`[{"required": old, "declared": new}]`), the failure is a module rename that `outdated` did not catch: record that package as Renamed (Needs Plan) with both paths instead of re-applying it alone.

**If a result carries a non-empty `notApplied`** (`[{"spec", "installed", "reason"}]`; every ecosystem returns it): the command succeeded but the result does not hold that spec's target (`below target`, `not installed`, `installed versions unreadable`, or Go's `replaced`). The spec did not land: leave it out of the commit message and the "Successfully applied" count, and record it as Needs Plan with its installed versions and reason. The remedy depends on the ecosystem and reason:
- **Node `below target`:** a transitive security fix needs a manual override (`overrides` in `pnpm-workspace.yaml` or `package.json`) because its fixed version is outside what its dependents allow; put that in the Phase 10 plan.
- **Go `below target`:** two causes. (1) A later spec in the same batch pulled the module down: put in the Phase 10 plan that it can be retried alone, or the batch reordered, in a later run. (2) `go mod tidy` dropped the requirement because nothing imports the module (this can happen in a single-spec batch, and retrying alone fails the same way): the module is not needed, so drop it from the plan.
- **Go `replaced`:** a `replace` directive overrides the module, so no `go get` can move it; record it as Needs Plan naming the replace directive (its path or version is in `installed`).
- **Python `below target`:** uv moved the package as far as its constraints allow (a target outside them is not an `error`); name the constraint that caps it (a dependent's requirement or a pin in `pyproject.toml`); lifting it is a manual change for the Phase 10 plan.
- **`not installed` or `installed versions unreadable`, any ecosystem:** record the reason as given; nothing can be inferred about the tree.

The specs in `applied` proceed as usual. A uv spec whose target the lock already held is in neither list; it needs no entry, is not a failure, and triggers no reset. If `applied` is empty, reset this unit's `filesModified` before going on: the lockfile may still hold partial movement (a package moved within range but short of its target), and nothing in it is worth committing. When some specs did apply, keep the tree as is: any partial movement of a `notApplied` package stays inside its dependents' declared range and is committed with the batch. Never re-apply a `notApplied` spec during bisection.

**If neither build nor test is `fail`:** proceed to Phase 8 (Commit). (A lint-only failure does **not** trigger bisect — see below; a `skipped` step is not a failure.)

**If build or test is `fail` — bisect (that project only):**
1. Reset this unit's `filesModified` (from the batch's `apply` result).
2. Re-apply updates ONE AT A TIME in priority order (security fixes, then patch, then minor). For each single spec:
   ```bash
   bump.py ecosystem <eco> apply --project <dir> <one spec>
   bump.py ecosystem <eco> validate --project <dir>
   ```
   - If neither build nor test is `fail`: **keep** it, move on.
   - If either fails: **revert that spec** (reset this unit's `filesModified` from that spec's solo `apply` result, then re-apply the kept set, or re-apply the good subset), record it as problematic, move on.
3. Report:
   ```
   Bisection Results:
     Successfully applied: 11 packages
     Caused failures: 2 packages
       - github.com/foo/bar v1.5.0: build error: cannot use X as Y
       - eslint v9.39.0: test failure: 3 tests in lint.spec.ts
   ```
4. Run `validate` once more on the final kept set. **A lint failure is reported but never reverts updates** — lint failures are usually pre-existing and unrelated to the bump.

### Phase 8: Commit

Commits to the **current working branch** — the bump branch when `MODE=pr`, the user's branch when `MODE=direct`.

**No-change guard:** if no surviving `apply` result has a non-empty `filesModified` (nothing was applied, or bisection reverted everything):
- `MODE=pr`: do not create an empty PR. `git checkout "$BASE_BRANCH" && git branch -D "$BUMP_BRANCH"`; record that no PR was opened; skip Phase 9; continue to Phases 10/11.
- `MODE=direct`: report nothing to update; continue to Phases 10/11.

Otherwise a unit with an empty `filesModified` is left out of the commit message: it changed nothing, and its `applied` specs are reported as having changed no tracked file (uv: the lock already held the target; pip: it installs into the environment and edits no file, so a pip bump is never committed). One commit per run, limited to the passing units' paths so a user's own staged work is never committed.

1. **Stage** manifests + lockfiles using the `filesModified` lists from successful `apply` results, across every project (these are git-verified and repo-relative, e.g. `writing/skills/boring/uv.lock`; a directory entry such as `vendor/` stages the whole directory; an `apply` that returned `error` contributes nothing). Collect them as `<paths>` and run `git add -- <paths>`; do not glob manifest names, which would miss or over-reach in a nested project. If `git diff --cached --quiet -- <paths>` exits 0, nothing of the bump is staged: treat it as the guard above (no empty commit or PR) and report "nothing to commit". A path outside `<paths>` that the user staged stays staged and uncommitted.
2. **Compose** a detailed message listing every updated package grouped by ecosystem, security fixes called out with CVE/severity, and a "Reverted (caused build/test failures)" section if bisect dropped any:
   ```
   chore(deps): bump dependencies

   Go:
   - github.com/gin-gonic/gin v1.10.0 -> v1.11.0

   Node/pnpm:
   - eslint 9.38.0 -> 9.39.2

   Security fixes:
   - qs 6.14.1 -> 6.14.2 (HIGH severity)

   Reverted (caused build/test failures):
   - github.com/baz/qux v2.0.0 (build error)
   ```
3. `git commit -m "<message>" -- <paths>` (the same `<paths>`; the pathspec keeps a user's own staged work out of the commit).

### Phase 9: Pull Request Flow (MODE=pr only)

**Skip entirely when `MODE=direct`** — the Phase 8 commit is the final integration step; go to Phase 10.

When `MODE=pr` and a commit was produced:

**Step 1 — Push the bump branch:**
```bash
git push -u origin "$BUMP_BRANCH"
```
If the push fails because of an inaccessible SSH key (e.g. a required physical touch was not provided), **do not work around it** — report the failure, leave the branch and commit intact locally, and stop the PR flow. The user can push and open the PR manually.

**Step 2 — Open the PR** (reuse the Phase 8 commit body as the PR body):
```bash
bump.py codeHost <HOST> open-pr "$BUMP_BRANCH" "$BASE_BRANCH" "chore(deps): bump dependencies" "<commit message body>"
```
Returns `{"ok": bool, "output": str}`. On failure `output` carries `gh`'s own error (stderr is appended only on the failure path). If `ok` is false: report `output` verbatim, leave the committed bump branch in place, and stop the PR flow (skip merge/cleanup). Choose the remedy from the message — a transient API error (HTTP 5xx) is worth one retry of `open-pr`; "already exists" means reuse the PR it names; suggest `gh auth login` only when the message indicates an auth problem or `gh` is missing. On success, capture the PR number/URL from `output` and display `Opened PR #<number>: <url>`.

**Step 3 — Monitor until ready:**
```bash
bump.py codeHost <HOST> pr-status <number>   # -> {"state","mergeable","mergeStateStatus","reviewDecision"} or {"error": ...}
```
Poll until checks settle. The PR is **ready** when `mergeable` is `MERGEABLE` and `mergeStateStatus` is `CLEAN` (or `UNSTABLE` only due to non-required checks). It is **not ready** on failing checks, `mergeStateStatus` of `DIRTY`/`BLOCKED`/`BEHIND`, `reviewDecision` of `REVIEW_REQUIRED`, or an `{"error": ...}` response. Treat "no checks configured" as nothing to wait on, not a failure.

**Step 4 — Not ready → stop and report (do NOT merge):**
If checks fail, never complete, or the PR is otherwise not mergeable, **stop**. Do not merge, do not delete anything. Leave the branch and open PR in place:
```
PR #<number> is not ready to merge -- stopping.
  Reason: <failing check(s) / merge conflict / review required>
  PR: <url>
The bump branch and PR have been left in place for manual resolution.
```
Skip Steps 5–6, proceed to Phase 10. In Phase 11, because the PR is still open, do **not** delete the bump branch; just restore the user's original branch/stash.

**Step 5 — Ready → merge automatically (squash), no confirmation:**
```bash
bump.py codeHost <HOST> merge-pr <number>   # -> {"ok": bool, "output": str}; gh pr merge --squash --delete-branch
```
If `ok` is false, report the error, leave the PR open and the branch in place, and stop (do not delete the branch). On success: `Merged PR #<number> (squash) and deleted remote branch.` Run from the repo, `gh pr merge --delete-branch` usually also checks out `$BASE_BRANCH`, pulls, and deletes the local bump branch, so Step 6 must tolerate that work being done already.

**Step 6 — Local cleanup:**
```bash
git checkout "$BASE_BRANCH" && git pull
if git rev-parse --verify --quiet "refs/heads/$BUMP_BRANCH" >/dev/null; then
  git branch -D "$BUMP_BRANCH"
fi
```
`git pull` fast-forwards `$BASE_BRANCH` to include the squash-merged commit (a no-op when `merge-pr` already pulled). The local branch is deleted only if `merge-pr` left it; `-D` is required because the squash leaves the branch's individual commits unreachable. Record that the PR was merged for Phase 11.

### Phase 10: Plan for Remaining Updates

For all Needs-Plan packages, produce a prioritized action plan (enrich with the Phase 6 changelogs where available):

**Priority 1 — Security updates requiring major version changes** (most urgent):
```
1. github.com/jackc/pgx/v4 v4.18.3 -> v5.8.0
   MAJOR version change (v4 -> v5) -- contains fix for CVE-2024-XXXXX (HIGH)
   Changelog: <summary from GitHub releases>
   Breaking changes: <from changelog>
   Recommendation: feature branch, update import paths, test thoroughly
```

**Priority 2 — Ecosystem-coordinated updates** (packages to update together, e.g. Angular):
```
2. Angular ecosystem (update together):
   @angular/core 20.2.0 -> 21.0.0
   @angular/router 20.2.0 -> 21.0.0
   Recommendation: `ng update` on a feature branch; review https://angular.dev/update-guide
```

**Priority 3 — Major version updates (no security implications).**

**Priority 4 — Held packages** (explicit hold reasons from `.bump-config.json`).

Note where no changelog was available.

### Phase 11: Cleanup and Final Report

**Step 1 — Reconcile the bump branch (MODE=pr only).** By now the branch was already handled:
- **PR merged** (Phase 9 Step 6): branch already deleted locally+remotely, `$BASE_BRANCH` fast-forwarded, current branch is `$BASE_BRANCH`.
- **PR left open** (Phase 9 Step 4): branch and PR remain on purpose — do **not** delete.
- **No commit** (Phase 8 no-change guard): empty bump branch already deleted, current branch is `$BASE_BRANCH`.

In `MODE=direct` there is no bump branch to reconcile.

**Step 2 — Restore branch state.** If `ORIGINAL_BRANCH` is set: `git checkout "$ORIGINAL_BRANCH"`. This MUST happen **before** the stash pop (`git stash pop` applies to the current branch).

**Step 3 — Restore stashed changes.** If `STASH_APPLIED=true`: `git stash pop`.

**Step 4 — Final summary:**
```
=== Bump Complete ===

Updates Applied:
  Go: 12 packages updated (2 security fixes)
  Node/pnpm: 15 packages updated (1 security fix)
  Total: 27 packages updated

Commit: abc1234 chore(deps): bump dependencies
Pull Request: #42 merged (squash) -- branch chore/bump-deps-20260623-101500 deleted

Reverted During Bisection: 2 packages
  - github.com/foo/bar v1.5.0: build error
  - eslint v9.39.0: test failure

Remaining (needs manual attention): 6 packages
  2 security-related major updates (Priority 1)
  1 ecosystem-coordinated update group (Priority 2)
  2 major version updates (Priority 3)
  1 held package (Priority 4)

Warnings (every `warning: ` line from Phase 4, verbatim; `none` when there were none):
  warning: govulncheck not found; go audit skipped
  warning: pip-audit skipped internal-lib: Dependency not found on PyPI and could not be audited: internal-lib (1.0.0)

Build: PASSED
Tests: PASSED
Lint: PASSED
```

The `Pull Request:` line reflects the actual outcome:
- `#<n> merged (squash) -- branch <name> deleted` when merged.
- `#<n> OPEN -- not ready to merge (<reason>); branch <name> left in place` when Phase 9 stopped.
- `none (committed directly to <branch>)` in `MODE=direct`.
- Omit the line entirely if no changes were committed.

## Error Handling

- **Network/registry errors:** a transient failure of `outdated` returns `[]` with a `warning: ` line on stderr (`warning: `pip list --outdated` failed; no records (exit N)`, or `warning: <mgr> not found; node outdated skipped`); re-run that single call once before treating the result as empty, then continue (never fail the whole run for one flaky check). An `audit` or `alerts` failure that exits 1 is not empty (see below).
- **Empty `outdated` beside non-empty `audit`:** an ecosystem whose `audit` lists advisories while its `outdated` is `[]` is inconsistent — the environment query was probably vacuous. Re-run that `outdated` once; if still empty, surface the discrepancy in the report (list the advisories as un-actioned) instead of reporting a clean run.
- **Optional tool not installed** (`govulncheck`, `pip-audit`, `gh`, or the Node package manager): `audit`, `alerts`, `prs` and `issues` return the empty contract shape (`[]`, empty `Context`) and print `warning: <tool> not found; <what> skipped` on stderr (for example `warning: govulncheck not found; go audit skipped`). The check did not run: report it as `<source> skipped: <tool> not installed; advisories unknown` (source is `Go audit`, `Node audit`, `Python audit` or `Dependabot alerts`; for `prs` and `issues` write `PR context skipped` or `Issue context skipped`), never as "none found", copy the warning into the Warnings section of the final report (see the `warning: ` bullet below), and continue. Never fail the whole run because one optional tool is missing.
- **An `audit` or `alerts` call exits 1** (Go: `govulncheck failed with no findings (exit N)`, or unusable output, including no output or output that is not govulncheck's at exit 0; Node: an `npm audit` or `pnpm audit` that printed nothing or an error object, or unreadable output (pnpm's own error message is reported); Python: a failed `uv export`, and unusable `pip-audit` output on either path (the uv path and the direct path), including a report whose `vulns` is not a list of objects; alerts: a failed `gh api` (non-zero exit, including a failure on a later page), no output at exit 0, a malformed page, not a list or an element that is not an object): whatever the source, re-run it once. If it fails again, continue with updates and write `<source> failed: <error>; advisories unknown` in the final report, where source is `Go audit`, `Node audit`, `Python audit` or `Dependabot alerts` (for example `Go audit failed: <error>; advisories unknown`). Never report "no advisories" for that source, and never let it block updates. An `audit` or `alerts` call that returns empty with no `warning: ` line is reported as none found: no failed run returns empty, so empty without a warning means the tool ran and found nothing. Empty with a `warning: <tool> not found; ... skipped` line is a skipped check and is never reported as none found.
- **A `warning: ` line on stderr from any verb** (a skipped audit because a tool is missing, `govulncheck` exiting non-zero after reporting findings, a failed `uv tree --outdated`, `pip list --outdated`, `npm outdated` or `go list -mod=readonly -m -u all`, an unusable `go list` stream, a missing `gh`, `warning: pip-audit skipped <name>: <reason>` for a Python dependency pip-audit could not audit; above 3 such dependencies one line names the count and the first 3): copy it verbatim into the Warnings section of the final report beside its source and never read it as success. The verb's stdout is unchanged, so the warning is the only sign that part of the check did not run.
- **A `prs` or `issues` call exits 1** (a failed `gh pr list` or `gh issue list`, for example `gh` not signed in or Issues turned off, or no output at exit 0): it is not "no PRs" or "no issues". Re-run it once. If it fails again, continue with updates and write `PR context unknown: <error>` or `Issue context unknown: <error>` in the final report; never let it block updates.
- **Audit exits 1 with a run-files error**: the `audit` could not open its run (the run directory is unusable). That is an error to fix and re-run, not an empty result; never read it as "no advisories".
- **`apply` exits 1** (not an `error` result): `git status` could not verify which candidate files changed, so the tree may already hold the package manager's edits and nothing was reported. The message names the git failure, the candidate files and, when a step had failed, that step's own error. Run `git status` yourself, reset exactly the listed candidate files one entry at a time (as in "Reset this unit's files"), fix the git problem (for example `safe.directory`), and re-run `apply`; never validate or commit on this exit. A `git rev-parse` failure other than "not a git repository" fails the same way.
- **Non-GitHub remote**: `HOST`/`TRACKER` resolve to `none`; gather calls return empty shapes. Skip GitHub-specific behavior gracefully — not an error.
- **Build/test fails after apply**: enter bisect (Phase 7). Never leave the project broken.
- **ALL packages fail during bisection**: revert everything, report that no updates could be safely applied, still display the Phase 10 plan.
- **Git operations fail** (stash, checkout): report and stop. Do not continue with uncertain git state.
- **Lint fails**: report it but do **not** revert updates — lint failures are usually pre-existing and unrelated.
- **`git push` fails (e.g. inaccessible SSH key)**: do not work around it. Leave the local bump branch and commit intact, report, and stop the PR flow so the user can push manually.
- **`gh` missing / not authenticated / PR command failed** (`open-pr`/`merge-pr` return `ok:false`, `pr-status` returns `{"error": ...}`): the PR flow cannot run. Report the returned `output`/`error` verbatim (it carries `gh`'s reason), leave the committed bump branch in place, stop the PR flow (skip merge/cleanup). Suggest `gh auth login` only when the message points at auth or a missing `gh`; retry once on a transient HTTP 5xx.
- **PR checks fail / never complete / PR not mergeable** (conflicts, required review): stop and report (Phase 9 Step 4). Never merge a not-ready PR; leave the branch and open PR for manual resolution.
- **`merge-pr` fails** (`ok:false`): report, leave the PR open and branch in place, stop. Do not delete the branch when the merge did not succeed.

## Implementation Notes

1. **Transitive dependencies**: Python/uv `outdated` lists transitive packages too (`kind: "transitive"`, applied as a lockfile refresh within their dependents' constraints; a target outside them lands in `notApplied` as `below target`); for the other ecosystems `outdated` lists direct dependencies and transitive vulnerabilities surface through `audit`/`alerts`, and `categorize` turns each into a `transitive` record (see Phase 5). The Python/uv audit exports every extra and dependency group, so a package reached only through an optional extra is audited too. For Node, transitive versions can also be pinned via overrides.
2. **Lockfiles**: `go.sum`, `pnpm-lock.yaml`, `package-lock.json`, `uv.lock` (one per Python project) change as a result of `apply` (see `filesModified`, which also lists `vendor/` for a vendored Go module: the adapter runs `go mod vendor`, or `go work vendor` in a workspace) and must be committed.
3. **Go replace directives**: always skipped — pass replace targets as `replaceTargets` (`{project, name}` each) so the categorizer routes them to Skipped; an advisory on one is reported in Needs Plan as a replaced module. Never auto-modify them.
4. **Go workspaces**: when `detect` reports `workspace: true` (`go.work`), the Go adapter's `outdated`/`audit`/`apply` operate across the workspace.
5. **Coordinated ecosystem updates**: some packages must move together (e.g. Angular core + router). Group them in the Phase 10 plan (identified via exclusion patterns).
6. **Dual entries / override selectors** (Node): packages that appear both as a direct dependency and an override must update together; overrides using the `package@version` selector form target specific transitive paths and need manual analysis — leave them for the plan.
7. **Python dependency formats**: the Python adapter adapts to `pyproject.toml`/`uv.lock` (uv) or `requirements.txt` (pip); `apply` uses `name==X.Y.Z` specs and reports the files it changed.
8. **Commit message**: lists every updated package with old→new versions, grouped by ecosystem; security fixes called out separately with CVE identifiers.
9. **Branch restore order**: always checkout `ORIGINAL_BRANCH` **first**, then `git stash pop`, so stashed changes land on the correct branch.
10. **The default branch is never bumped directly (on GitHub repos)**: when the base is `$BASE_BRANCH` (the repo's resolved default branch, never assumed to be `main`) and `HOST` is `github`, the bump runs on `chore/bump-deps-<timestamp>` and integrates only via PR. `$BASE_BRANCH` changes solely by merging that PR. Only a non-GitHub remote (no PR mechanism) preserves the direct-to-default-branch path.
11. **Squash merge + force delete**: the PR is squash-merged; the branch's original commits become unreachable, so local deletion needs `git branch -D` (`-d` would refuse).
12. **Automatic merge, conservative on failure**: a ready PR is squash-merged without confirmation; a not-ready PR is never merged — branch and PR are left in place and the user is told why.

## Reference

- **`reference/contracts.md`** — the JSON shape every adapter verb emits (UpdateRecord, Advisory, Context, Categories) and the full verb→shape table per axis. Consult it whenever you parse a CLI result.
- **`reference/adding-adapters.md`** — how the adapters are structured and the subprocess-safety rules they follow.

---

Now execute this process.

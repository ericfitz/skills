# ADR-0004: one run-id scheme for every file a skill writes or hands on

Partly replaced by [ADR-0005](0005-run-contracts-in-sqlite.md): where a run's contracts live, how long they are kept
and how they are read (calls 1 and 3, and the consequences about pruning and reboots).

Status: accepted (human decision, Eric Fitzgerald, 2026-12-05, #156). The section "Human decision" is
Eric's; the section "Calls made by the design agent" applies it under his instruction to stop asking per-step
questions (rationale for each call: `docs/superpowers/specs/2026-12-06-run-files-design.md`).

## Context
File handoffs between skills grew one rule at a time. Today a file is found by a path a caller passes (`--synthesis`,
`--resilience`, `--exposure`, `--journeys`, `--run-dir`, `--work-dir`, `--out`, positional file arguments), by lying
beside another file, or by a fixed name in a run dir keyed on a hash of repository path and commit
(`discover/scripts/depscanlib/run.py:97`). Pairs are checked three different ways: a SHA-256 of the synthesis file
(`resilience.inputs.synthesis_sha256`, #154), a ref comparison against `<run_dir>/depscan.json`
(`exposure.py` `_require_scan_ref`, #154), and target/ref comparisons (`depgraph`, `resilience_evidence`,
`chaos_plan`). Work dirs come from `mktemp -d` in skill prose, from the session scratchpad, or from the cwd.

## Human decision (Eric Fitzgerald, 2026-12-05; his words, condensed)
> I want to be consistent about handing file references between skills. I want to place all working files in a
> well-known location; we can use some kind of per-run uniqueness in file names to link all files for a particular run
> together; we don't use hashes in some cases and IDs in another case. If we need run ids, then we generate run ids and
> embed them in the name (and possibly content) of every file generated during that run; then we can easily identify
> all the files for a particular run. We should not use paths relative to cwd; we should always use a path in tmp or
> equivalent, OR a relative path from the project root. We should not allow users or agents to influence where to put
> the files or get the files. I want these characteristics for all file handling (and we can increase scope to fix
> related skills if needed). I don't want to make per-step decisions anymore; I want this to be a universal
> characteristic.

## Calls made by the design agent
The decision applied as one scheme. None of these is Eric's wording; each is a design call he can overrule.

1. **Well-known locations.** Everything an analysis generates lives in a run directory
   `<system temp dir>/estack-<uid>/runs/<run_id>/`. Generated files that are edited or queried long after their run live
   at a fixed place under the project root: chaos plans in `.local/chaos/`, fuzzing results in `.local/cats/results/`.
   Two documents are published at fixed names: `docs/journeys.md` and `docs/dependencies.md`. Nothing is resolved from
   the cwd; the default target is the git top level, not the cwd.
2. **Run ids.** A run id is `YYYYMMDDTHHMMSSZ-<6 hex>` (UTC), made unique by creating the run directory exclusively.
   It is in the name of the run directory and of every generated file (`<stem>.<run_id>.<ext>`), and in the content
   (`run_id`) of every JSON document whose format a plugin owns. Exempt from the name rule: trees a tool names
   (commit snapshots, `graphify-out/`), one skill's private scratch (`work/<skill>/`), and the two published
   documents, which carry the id in content. A file under its final name is complete; work in progress has a draft
   name.
3. **One pairing rule, two classes of file.** Run-scoped files (everything in a run directory): a consumer reads an
   input only from the path its resolver derives for its own run, and rejects a file whose `run_id` is not that
   run's. Provenance files (the two published documents, chaos plans, fuzzing results) are read by later runs by
   design: at their fixed path, or by a named id or the newest id in their `.local/` directory; their id records
   which run wrote them and is never compared. No digest, no ref or target comparison, no "beside" lookup.
4. **No caller-chosen paths.** A skill or script takes the target path and, optionally, `--run <id>` or
   `--run latest`. It takes no path to a generated file, a contract, a report or an output directory. A skill invoking
   another hands it the run id, never a path. `--run` is checked against the id format before any path is built.
5. **Universal.** The rule binds all eleven plugins. Each plugin that generates files carries a byte-identical copy of
   one resolver module; nothing else may compose such a path.
6. **Boundary.** The rule covers what skills generate. The target project's own tracked files that a skill reads or
   edits in place (OpenAPI spec, Arazzo document, false-positive rules, locale files, manifests) stay where the
   project keeps them, found from the project root or from `.local/` or `.claude/` config.
7. **Commit snapshots are shared.** A `--ref` snapshot is extracted once per commit into
   `<system temp dir>/estack-<uid>/snapshots/<commit>/` and read by every run of that commit. It is a copy of the
   target, keyed by git's commit id, not something a run generates.
8. **Three landings.** The handoff chain (discover, test-integration, report, test-api-workflows, with the resolver)
   lands as one change; test-api-fuzzing and then localization with environment follow as their own.
9. **Journeys precedence stays as it was** (controller ruling after the landing 1 branch review). Exposure reads the
   person-confirmed `docs/journeys.md` when it exists and otherwise the run's sealed `journeys.json`: the plan's
   reversal of that order would have discarded a person's trims whenever a run already held candidates.

## Supersedes
- **ADR 0001**, where they conflict: the run dir is no longer keyed on repository and commit, a later run never
  replaces an earlier run's file, and `chaos-plan` no longer passes `--synthesis`. ADR 0001's core stands: `synthesize`
  always saves its contract and replies with the path and a summary, never the contract text.
- **#154 Decision 2** (`inputs.synthesis_sha256`; `chaos_plan.py` `require_same_analysis` and `resilience_check.py`
  digest checks) and **#154 Decision 3** (`exposure.py` `_require_scan_ref`), both replaced by rule 3. #154 Decision 1
  (each discovery skill saves its own envelope) stands under the new names.
- **`chaos-plan` step 2's ask-for-the-analyzed-synthesis clause** and its "beside the resilience file" lookup.
- The open handoff items of **#155** (exposure ref refusal branch, digest pattern, exposure digest pinning,
  `_require_scan_ref` target comparison): moot under rule 3.

## Flags and arguments removed
- discover skills: `--out` (`exposure`, `resilience`, `dependency-report`, `dependency-model`), `--synthesis` and
  `--exposure` (`resilience`).
- discover scripts: `depscan.py --write`; `exposure.py resolve --root --synthesis --run-dir --journeys`, `link --out`
  and every positional file of `link`, `review`, `enrich`; `exposure_report.py --out`; `resilience_evidence.py`,
  `resilience_check.py` and `resilience_report.py` positional files, `--synthesis`, `--depscan`, `--exposure`,
  `--out`; `docs_fanout.py --ranked --work-dir --out --root`; `validate.py <file>`, `--personas`, `--journeys`;
  `idmap.py TOPOLOGY.json`; `depgraph.py ENVELOPE.json... --topology`; `health.py DEPGRAPH_OUT.json`;
  `pkglifecycle.py --syft-json`.
- test-integration: `chaos-plan --resilience --synthesis --exposure --out`, and `--profile <file>` (it becomes
  `--profile <name>`, selecting `.local/chaos/profiles/<name>.json`);
  `chaos_plan.py generate --resilience --synthesis --exposure --profile --out`, `check PLAN.json`;
  `chaos_report.py PLAN.json --out`.
- report: `project --input --schema --openapi --out`, `profile --out`;
  `project_report.py --input --schema --openapi --summaries --out`.
- test-api-workflows: `arazzo [journeys-doc-path]`; `arazzo_lint.py --arazzo --openapi --report --out`.
- test-api-fuzzing: `init --results-dir` and the `results_dir` config key; `--db <path>` (the `latest` keyword and a
  run id remain); `report --out`; `parse --report <dir>`.
- localization: `find_duplicate_localizations.py --output/-o` and `--config`; `check-i18n.py --config`; `backfill`'s
  `dedupe_plan_file` parameter.

What remains: the target path, `--ref`, `--run <id>|latest`, names that are not paths (`--profile <name>`), non-path
options (`--title`, `--open`, `--budget`, `--accept-proposed`, `--force`), and arguments naming the project's own
files under the boundary (`cats_tool.py init --spec --rules`, the localization scripts' locale-file arguments).

## Consequences
- Every analysis is a new run. A re-run on the same tree or commit never overwrites; old runs are pruned (the five
  newest per target are kept; nothing touched in the last 24 hours is deleted).
- Reuse is explicit: `--run <id>` or `--run latest`. Without it a skill that can produce its inputs starts a new run.
- Reports are always written in the run and their path is printed. A user who wants a report elsewhere copies it.
  `docs/resilience.html` is no longer written into the target.
- `chaos-plan` now writes inside the target, under `.local/chaos/` only: the plan is executed and filled in after its
  run, so it cannot live where a reboot or pruning deletes it. Its "nothing is written inside the repository" promise
  becomes "nothing outside `.local/chaos/`".
- A published document is left untouched when only its run id would change, so its id names the last run that
  changed it.
- **Given up:** the digest detected a synthesis file whose bytes changed after resilience analyzed it. Run-id pairing
  proves two files belong to one run, not that a file is unchanged. The scheme narrows the gap (a re-analysis is a new
  run; a script refuses to replace a file once a contract derived from it exists) but an agent that rewrites a frozen
  file with a file tool is not detected.
- Breaking for existing users: `.local/cats/config.yaml` files carrying `results_dir` are rejected with a message
  naming the new fixed directory (`.local/cats/results/`); earlier results must be moved there once.
- Saved contracts gain an optional `run_id`; no contract or plugin version moves (project rule).
- Run directories live in the system temp dir: a reboot, or a later session with a different `TMPDIR`, makes earlier
  runs unreachable, and the skill starts a new run. Chaos plans, fuzzing results and published documents are not
  affected.

## Landing 2 addendum (2026-12-06)

Calls made by the planning agent under the no-questions rule; all 12 confirmed by Eric (2026-12-21).

1. The flag is `--run <id>|latest` on every reader, not `--db`.
2. Two table rows are added: `cats-report.html` (the rendering `report` writes) and `cats-report.raw` (the raw CATS
   report directory).
3. The raw CATS report stays in `.local/cats/results/`, tied to its database through `keep_runs`, not in run scratch.
4. `parse --run <id>` is a new run with a new id and database; it never writes into the source run.
5. `classify --dry-run` opens the database read-only instead of copying it into the temp dir.
6. `classify --rules <file>` is replaced by `classify --dry-run --draft`, which reads draft rules from standard input.
7. The config is found by the resolver's rule (the git top level, else the main checkout's `.local/`), not by walking
   up from the cwd.
8. A leftover `results_dir` is rejected with the one-time move command; nothing is moved for the user.
9. Legacy databases (`cats-results-<timestamp>.db`) stay usable: `--run`, `latest.db`, `report` and pruning.
10. A database's completion marker stays `run_meta.finished_at` plus `latest.db`.
11. A database's `run_meta.run_id` must equal the id in its file name.
12. `init` no longer offers to edit `.gitignore`; `init` and `run` print a note when the results directory is not
    ignored.

Flags that left this plugin beyond the list under "Flags and arguments removed": `--db` became `--run <id>|latest`; `parse --report`
became `parse --run <id>`; `classify --rules` became `--draft` on standard input.

## Landing 3 addendum (2026-12-06)

Calls made by the planning agent and the controller under the no-questions rule. Calls 1-6 and 8-16 confirmed by
Eric (2026-12-21); call 7 is superseded by the #161 human decision below.

1. One ladder for process-private temp use: remove the file; else a sibling of the file it replaces; else run scratch.
   A resolver copy is added only where scratch is needed.
2. `dependencies` gets a resolver copy and `audit` opens one run per call, with each project's export under
   `work/bump/<n>/`.
3. `issues` gets no copy: the cache is staged beside itself under a random dot-name.
4. `session` keeps all its private directories under `${XDG_STATE_HOME:-$HOME/.local/state}/session-plugin/scratch/`,
   created exclusively, not in a run.
5. The prose detector matches `--out` as a whole flag.
6. `environment` gets no copy; `env_check.py` asks git for the top level, and outside a repository reports a
   `scope: repo` config as not found.
7. `env_check.py` does not apply the main-checkout fallback for `.local/`. `issues` and `test-ui` readers do not fall
   back either; the readers and the check should move together (follow-up issue #161).
8. Localization scratch is per skill (`work/analyze/`, `work/backfill/`, `work/update-json/`).
9. Both localization scripts open their own run when not handed `--run`; `--run` takes an id, never `latest`;
   `--dry-run` opens nothing.
10. Originals are copied, not moved, and the first copy in a run wins.
11. Locale-file arguments and `locales_dir` are relative to the git top level and kept inside it.
12. The i18n config is read only at `<top level>/.claude/i18n.config.json`; there is no walk-up.
13. `dedupe_plan_file` is rejected by name with the remedy; other unknown config keys stay accepted.
14. The dedupe script gains `--force`, and the table gains `dedupe-plan.yaml`.
15. `update-json`'s backup moves to run scratch; its `<file_path>.tmp` rename stays.
16. The pending tables of `tests/runfiles_structure.py` are deleted, not left empty, and the classes `generated` and
    `target-cwd` are removed, so no row of either kind can be added.

Departures from the spec's text: the scratch name is per skill, not `work/localization/` (call 8); a table row is added
for `--format yaml` (call 14); seven plugins carry a copy of the resolver, not six (`dependencies`, call 2); outside a
repository `env_check.py` reports a repo-scope config as not found instead of reading the cwd (call 6); `CLAUDE.md`
is not edited.

Changed beyond "Flags and arguments removed": `check-i18n.py` and `find_duplicate_localizations.py` gain `--run`, and
the latter `--force`; their config and file arguments are relative to the git top level (breaking for an invocation
from a subdirectory with subdirectory-relative paths); a config carrying `dedupe_plan_file` is rejected; `update-json`
no longer leaves `<file>.bak` beside a locale file.

## #161 addendum (2026-12-06)

### Human decision (Eric Fitzgerald, 2026-12-06)

One rule for every `.local/` reader: if the target's git top level has no `.local/` directory and the target is in a
linked worktree, use the main checkout's `.local/`. The fallback is for the whole directory, exactly what
`scripts/runfiles.py` `local_dir` does. It applies to `environment:check` (`env_check.py`), the `issues` scripts,
`test-ui`, and every other `.local/` reader. Prefer a central fix over per-plugin copies; plugins still never reach
into another plugin's directory by path.

This supersedes call 7 of the landing 3 addendum (`env_check.py`, `issues` and `test-ui` not falling back).

### Calls made by the design agent applying it; confirmed by Eric (2026-12-21), with the Task 10 controller ruling

Rationale for each: `docs/superpowers/specs/2026-12-06-backlog-157-162-design.md`, section "#161".

1. The resolver's `local_dir` stays the single definition and is not changed. `environment` and `issues` get no
   resolver copy (calls 3 and 6 of the landing 3 addendum stand): `env_check.py` and `refresh_gh_projects.py` carry
   the same few lines with their own bounded git calls.
2. One conformance test (`tests/test_local_dir_rule.py`) drives every reader through one fixture matrix and compares
   each with `runfiles.local_dir`; a structural test fails on a script or skill that names `.local/` and is in
   neither the reader table nor the list of non-readers.
3. A skill that must itself open or create a `.local/` path carries one lookup snippet, identical wherever it
   appears. A skill that only says where a script looks carries the landing 2 phrase ("at the git top level; the
   main checkout's in a linked worktree that has none").
   **Controller ruling (agent; confirmed by Eric 2026-12-21), Task 10 review:** the snippet is shipped as a subshell that prints the
   path, and later steps use the printed path literally as `<local>`; the three `test-api-workflows` skills add
   `cd "<path>" || exit 1` as the subshell's first line, so the inner lookup is identical everywhere and the wrapper
   has two fixed forms. `tests/test_local_dir_rule.py` pins both. `repo-state.sh` carries the same logic as a function of its own. The
   conformance test holds all three.
4. `session/scripts/repo-state.sh` moves from a per-file fallback for `.local/state-checks.sh` to the
   whole-directory rule: a worktree with its own `.local/` and no script reports "not configured".
5. `issues:create-issue` and `test-ui:vrt` no longer say "walk up from `pwd`"; a `.local/` in a subdirectory or
   above the repository is not found. `vrt` matches the project by the git top level or the main checkout's path.
6. The `test-api-workflows` prose (`init` reads and its write, `api-workflows`, the `arazzo` preflight) follows the
   rule, and `test-api-fuzzing:init` and `chaos-plan` no longer say "the repository's top level" or "the project
   root". Writers follow it because a `.local/` created inside a linked worktree hides the main checkout's.

## #179 addendum (2026-12-07)

### Human decisions (Eric Fitzgerald, 2026-12-07)

These are human decisions, recorded as given.

- **Decision 5:** #179/#180: fall back to the main checkout only for a real linked worktree (--git-dir != --git-common-dir and the common dir's basename is .git); otherwise <toplevel>/.local; with no work tree (cwd in .git/ or a bare repository) refuse with an actionable error; snippet and resolver agree.
- **Decision 5a:** Keep the bare-repository fallback: a linked worktree whose common dir is a bare repo (core.bare=true) falls back as #161 pinned. Submodules and separate-git-dir never fall back.

This refines the #161 rule above: its fallback now applies only where these decisions allow.

### The rule

For a target directory:

1. `git rev-parse --is-inside-work-tree` does not print `true`. If `git rev-parse --git-dir` succeeds, refuse (no
   work tree here; run from a checkout). If it fails (no repository, or no git), the answer is `<target>/.local`.
2. Otherwise `<top level>/.local`, when it is a directory, is the answer.
3. Otherwise `<parent of the common dir>/.local` is the answer only when the git dir and the common dir differ, the
   common dir's basename is `.git` or the common dir is itself a bare repository, and that directory exists.
4. Otherwise `<top level>/.local`. The choice is for the whole directory.

A submodule and a `--separate-git-dir` checkout, and their linked worktrees, use their own top level's `.local`. A
linked worktree of a normal checkout and of a bare repository (whatever the bare directory is named) fall back as
before.

### What remains

A linked worktree of a `--separate-git-dir` store whose directory is itself named `.git` still falls back to that
directory's parent: the conditions cannot tell it from a main checkout. Accepted.

### Calls made by the design agent applying it; 1, 2 and 4 confirmed by Eric (2026-12-21), 3 superseded by #188

1. A bare common dir is recognized with `git --git-dir=<common dir> rev-parse --is-bare-repository` printing `true`;
   that command reads `core.bare` wherever git keeps it (including `config.worktree`), and a failure counts as not
   bare.
2. In the resolver only `local_dir` refuses (`RunFilesError`), not `resolve_target`; the snippet exits 1; `repo-state.sh`
   exits 2; `env_check.py` reports the detail `no work tree here`; the refresher prints the message under `--verbose`
   and exits 0.
3. The `HANDOFF.md` lookups (`session:go`, `session:handoff`, `handoff-hint.sh`) take the parent of the common git
   dir and are not changed here; a follow-up issue tracks them. **Superseded (2026-12-21):** #188 applies the rule
   above to all three lookups.
4. #180 widened the conformance matrix (subdirectories, a plain repository, the no-work-tree refusals) and the
   phrase test.

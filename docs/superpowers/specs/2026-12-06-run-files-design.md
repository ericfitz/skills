# Run files: one run-id scheme for all file handling (#156) — design

Date: 2026-12-06. Issue: #156 (supersedes the open handoff items of #155). ADR: draft in
`.superpowers/sdd/backlog/156-adr-draft.md`. Lands as `docs/superpowers/specs/2026-12-06-run-files-design.md`.

## Intent

Replace the per-skill rules for where files go and how they are found with one scheme: every file a skill generates
lives at a well-known location, carries a run id in its name and content, and is found by run id. No user, agent or
invoking skill passes a path to such a file. One check pairs files: same run id.

## Goals

- Well-known locations only: the temp dir for analysis files, fixed paths under the project root for what must last.
- One id format, generated one way, in every file name and in every plugin-owned JSON document.
- One pairing check, replacing the #154 digest, the exposure ref check and the target/ref comparisons.
- No caller-chosen path to a working file, contract, report or output directory, in any skill or script.
- The rule holds for all eleven plugins, enforced by a shared resolver and tests rather than by prose.

## Non-goals

- No plugin or contract version bumps (project rule). `run_id` is an optional schema property.
- No detection of working-tree drift inside a run. A working-tree run describes the tree as it was when each file was
  produced, as today. `--ref` gives a pinned analysis.
- No sharing of generated files between runs (graphs, scans, contracts). Reuse means joining a run. The one shared
  input is the commit snapshot, which is a copy of the target, not an output of a run (answer 6).
- No migration of files from old run dirs (`dependency-model-<hash>`); they are left to temp cleanup.
- The target project's own tracked files are outside the scheme (see "Scope boundary").

## Anti-goals

- A second lookup or pairing mechanism "just for this skill".
- A guard that switches off silently: a missing or foreign input is an error, never a skip.
- An override (flag or `ESTACK_*` environment variable) for where files go.

## Inventory (what exists today)

Evidence is `file:line` on branch `153-spectral-ruleset` at 4bd18f7. Rows for test-api-workflows must be re-verified
after #153 lands; that tree is being edited.

### A. Dependency chain (discover)

| Producer | File | Written today | Read by, and how it is found | Pairing today |
|---|---|---|---|---|
| `depscan.py --write` | `depscan.json` | `<tmp>/dependency-model-<sha256(repo, commit or "worktree")[:12]>/` (`depscanlib/run.py:97-98`) | six discovery skills, `synthesize`, `resilience` scripts, `exposure.py`: run dir handed in prose, or recovered by re-running `depscan.py --write` | target/ref vs synthesis (`resiliencelib/evidence.py:141-144`) |
| `depscanlib/run.py` | `snapshot/`, `refused.json` | same run dir, `--ref` only; reused by a later run on that commit (`run.py:102-106`) | every skill, via `scan_root` read from `depscan.json` content | none |
| `discover:package` | `syft.json` | run dir | `pkglifecycle.py --syft-json <file>` | none |
| `discover:topology`, `discover:stack` | `topology.json`, `stack.json` | run dir when handed one; else reply or "session scratchpad" (`topology/SKILL.md:32-34`, `stack/SKILL.md:32-33`) | `idmap.py <file>`, `depgraph.py --topology <file>`, report | none |
| `idmap.py --write` | `ids.json` | beside the topology file | six discovery skills, fixed name in run dir | none |
| six discovery skills | `<category>.json` | run dir (#154 Decision 1) | `depgraph.py <files...>` | target/ref set equality (`depgraphlib/merge.py:52-54`) |
| any discovery skill | scratch | `<run_dir>/work/<skill>/` | that skill only | none |
| `discover:synthesize` | `synthesis.json` | run dir (ADR 0001) | `exposure`, `resilience`, `dependency-report`, `chaos-plan`: path from the reply, or `--synthesis <file>` | digest in resilience (below) |
| `exposure.py resolve` | `exposure.resolution.json`, `graph.calls.json`, `graphify-out/` | `--run-dir` (`exposure.py:312`) | `exposure.py link <file>`; graph paths read from the resolution's content (`exposure.py:242-244`) | `_require_scan_ref`: depscan ref vs synthesis ref (`exposure.py:142-166`) |
| `exposure.py link`, `review` | `exposure.json`, `exposure.review.json` | beside the resolution, or `--out` (`exposure.py:231`) | `chaos-plan --exposure <file>`, report | target/ref vs resilience (`chaoslib/inputs.py:462-473`) |
| `exposure.py enrich` | `synthesis.exposure.json` | beside the synthesis file (`exposure.py:285`) | `resilience --exposure <file>` | target/ref vs synthesis (`evidence.py:145-151`) |
| `exposure_report.py` | `exposure.html` | beside the contract, or `--out` | user | none |
| `resilience_evidence.py` | `worklist.json` | stdout redirected to `<run_dir>/work/resilience/` | `discover:resilience` | records `inputs.synthesis_sha256` |
| `discover:resilience` | `resilience.json` | run dir | `resilience_check.py`, `chaos-plan --resilience <file>`, report | digest of synthesis bytes (`resiliencelib/check.py:253-256`, `chaoslib/inputs.py:474-479`) |
| `resilience_report.py` | `resilience.html` | `docs/` of the target when it exists, else run dir, or `--out` (`resilience/SKILL.md:124-128`) | user | none |
| `discover:dependency-report` | `dependencies.md`; `fence.mmd`, `/tmp/dependencies-graph.svg` | `docs/dependencies.md`; run dir for `--ref`; or `--out` (`dependency-report/SKILL.md:137-157`) | user | none |

### B. Project discovery and test-integration

| Producer | File | Written today | Read by, and how it is found | Pairing today |
|---|---|---|---|---|
| `docs`, `personas`, `journeys`, `access-matrix` | `<name>.json` | run dir when handed one; else `mktemp -d` (`docs/SKILL.md:40-41`) or reply/scratchpad | each other, `validate.py --personas/--journeys <file>`, report: paths handed | none |
| `docs_fanout.py` | `ranked.json`, `plan.json`, `extract-<id>.json` | `--work-dir` from `mktemp -d` under `<run_dir>/work/docs/` | `docs_fanout.py merge --work-dir --out` | none |
| `conventions`, `critique`, `state` | `<name>.json` | run dir when handed one; else reply/scratchpad | `integration-test-plan` | none |
| `integration-test-plan` | `scenarios.json` and the above | `mktemp -d "${TMPDIR:-/tmp}/integration-test-plan-XXXXXX"` (`SKILL.md:40`) | `report:project`, handed paths | none |
| `chaos-plan` | `chaos-plan.json`, `chaos-plan.html`, `profile.json` | `--out`, else beside the resilience file when outside the repo, else `mktemp -d` (`chaos-plan/SKILL.md:45-46`) | `chaos_plan.py check <file>`, `chaos_report.py <file>`, `report:project`; and a later executing agent, which fills `restore_state` and `result` in the plan and refreshes the report (`chaos-plan/SKILL.md:125-128`, "The run protocol") | digest and target/ref (above) |
| dev owner | environment profile | anywhere; `--profile <file>` | `chaos_plan.py` | none |

### C. Reports

| Producer | File | Written today | Read by, and how it is found | Pairing today |
|---|---|---|---|---|
| `report:profile` | six contracts | `mktemp -d "${TMPDIR:-/tmp}/report-profile-XXXXXX"` | `report:project` | none |
| `report:project` | `run-report.html`, `summaries.json` | `--out`, else handed run dir, else `mktemp -d` (`project/SKILL.md:57-60`) | user; inputs are `--input <file> --schema <file>` pairs and `--openapi <file>`, kinds recognized by file name (`runreport/inputs.py:328-360`) | none |

### D. Files at fixed project paths

| File | Writer | Reader | Resolved from |
|---|---|---|---|
| `docs/journeys.md` | `integration-test-plan` (after its gate) | `exposure` (`<scan_root>/docs/journeys.md`, `exposurelib/journeys.py:105`), `arazzo`, report | the target: complies, except `arazzo [journeys-doc-path]` |
| `docs/dependencies.md` | `dependency-report` | user | the target: complies, except `--out` |
| `.local/openapi/config.yaml` | `test-api-workflows:init` | `arazzo` | repo root: complies |
| Arazzo document (`arazzo_spec`, default `arazzo.yaml`) | `arazzo` | `arazzo_lint.py --arazzo`, report | path from config, passed as a flag |
| `.local/cats/config.yaml`, rules file | `test-api-fuzzing:init` | `run`, `fp` | `init` uses the cwd as repo root (`cats_tool.py:214`): does not comply; readers walk up to `.local/` (`catslib/config.py:121-130`): comply |
| `.claude/i18n.config.json` | user | localization scripts | walk up from the cwd: complies, except the `--config <path>` override (`check-i18n.py:371-374`) |
| `.bump-config.json` | user | `dependencies:bump` | project root: complies |
| `.local/repos.json`, `.local/gh-projects.json` | provisioned out of band | `issues`, `test-ui` | walk up to the repo root: complies |
| `HANDOFF.md` | `session:handoff` | `session:go` | `git rev-parse --show-toplevel`, then the main checkout: complies |

### E. Verdict for every plugin

| Plugin | Verdict | Deviations |
|---|---|---|
| discover | changes | every row of A and B |
| test-integration | changes | every row of B |
| report | changes | every row of C |
| test-api-workflows | changes | `arazzo [journeys-doc-path]`; `arazzo_lint.py --arazzo --openapi --report --out`; `find_specs.py` defaults to `.` |
| test-api-fuzzing | changes | `init` treats the cwd as repo root; `results_dir` is user-chosen (`--results-dir`, config key); `--db <path>`; `report --out`; `parse --report <dir>`; run id is second-resolution with no uniqueness suffix (`catslib/runner.py:259-261`) |
| localization | changes | plan file `localization_dedup_plan.txt` in the cwd, `-o` override (`find_duplicate_localizations.py:365-369`); backups in `/tmp/i18n-dedup-backups` (`backfill/SKILL.md:55`) and `$TMPDIR/old-<basename>` (`check-i18n.py:274-278`); `--config <path>` |
| environment | changes (one line) | config-file checks resolve from the cwd (`env_check.py:413`) |
| session | complies | state under `${XDG_STATE_HOME:-~/.local/state}/session-plugin/`, keyed by the harness session id; no path flags |
| issues | complies | reads `.local/` from the repo root; `refresh_gh_projects.py --cwd` names where to start looking, not a file |
| test-ui | complies | reads Playwright's own output and `.local/repos.json`; writes nothing |
| dependencies | complies | `bump.py` takes its payload on stdin and `--root` (the target); edits project manifests in place |

The standalone `writing-style` skill (not a plugin) writes no files.

Process-private temp use in the four complying plugins, which carry no resolver copy:
`dependencies/scripts/bumplib/ecosystems/python.py:147` (`TemporaryDirectory`),
`issues/scripts/refresh_gh_projects.py:206` (`mkstemp` beside the file it replaces atomically) and `mktemp` in the
session shell scripts (`repo-state.sh:216,257`, `handoff-hint.sh:43`, `apply-title.sh:65`, `idle-handoff.sh:366`,
all but the first in `--self-test` code). None is handed to another process. See call 27.

## Scope boundary

The scheme governs every file a skill or script **generates**: working files, contracts, indexes, reports, plans,
results. It does not govern the target project's own tracked files that a skill reads or edits in place: the OpenAPI
spec, the Arazzo document, the false-positive rules file, locale files, manifests and lockfiles. Where those live is a
fact about the project, discovered from the tree or recorded in `.local/` or `.claude/` config, and always resolved
from the project root. Arguments that name them (`cats_tool.py init --spec --rules`, `check-i18n.py file --diff`,
`find_duplicate_localizations.py --file`) are target arguments and stay.

## The scheme

### 1. Location, layout, run id

**Three homes**, each from Eric's sentence ("a path in tmp or equivalent, OR a relative path from the project root"):

| Home | Path | Holds |
|---|---|---|
| Run directory | `<tempfile.gettempdir()>/estack-<uid>/runs/<run_id>/` | everything an analysis produces: manifest, contracts, indexes, reports, graph, scratch |
| Project data | `<project root>/.local/<area>/` | generated files that are edited or queried long after their run: chaos plans (`.local/chaos/`), fuzzing results (`.local/cats/results/`) |
| Published documents | `<project root>/docs/journeys.md`, `docs/dependencies.md` | the two documents meant to be committed |

The project root is the run's target. `.local/` is looked up at the target's git top level, then at the main checkout
(a linked worktree has no `.local/`; the rule `session/scripts/repo-state.sh:8-9` already uses), and created at the
top level when neither exists. A skill never edits `.gitignore`; it says so when `.local/` is not ignored.

**Root.** `estack-<uid>` under the temp dir, created mode 0700. The resolver refuses a root that is a symlink, is not
a directory, is not owned by the current user, or lies inside the target. No flag and no estack-specific environment
variable moves it; `TMPDIR` is the platform's definition of the temp dir and is honored as today.

**Root layout.**

    <root>/
      runs/<run_id>/
        run.<run_id>.json                 manifest (written once, at open)
        plugin.<plugin>.<run_id>.json     one per plugin that took part
        <stem>.<run_id>.<ext>             a sealed contract, index, report or intermediate handed between skills
        <stem>.<run_id>.draft.<ext>       the same file while its producer is still writing it
        graphify-out/                     graphify's own tree
        work/<skill>/                     one skill's private scratch; never read by another skill
      snapshots/<commit>/                 git archive of one commit, shared by the --ref runs of that commit (answer 6)

`runs/` is flat: no per-target level and no hash-derived names. Project-data files use the same
`<stem>.<run_id>.<ext>` names in their `.local/<area>/` directory.

**Draft and sealed.** A file under its final name is complete; that is the only completion marker. A script writes
to a temporary name and renames. An agent-written contract is written under the draft name, which the resolver
creates exclusively (a claim: a second producer of that stem in that run is refused), and is renamed to the final
name by `seal` once it parses, carries the run's `run_id`, and has passed its producer's validator where one exists.
Readers, `latest` and `report:project` see only final names. The manifest is never updated after `open`, so six
skills working in one run never contend for a shared file.

**Run id.** `YYYYMMDDTHHMMSSZ-<6 lowercase hex>` in UTC, for example `20261206T141503Z-3fa9c1`; regex
`^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}$`. Generated only by the resolver, from the clock and `secrets.token_hex(3)`.
Uniqueness comes from creating the run directory with an exclusive `mkdir`; on a collision the resolver draws again.
Ids sort by name in start order, which is how "latest" is found.

**Where the id appears.**
- In the name of the run directory and of every generated file outside those subtrees:
  `synthesis.20261206T141503Z-3fa9c1.json`, `synthesis.exposure.<run_id>.json`, `chaos-plan.<run_id>.html`.
- In the content, as top-level `run_id`, of every JSON document whose format a plugin owns: the manifest, plugin
  records, every contract, `depscan`, `ids`, `exposure.resolution`, `exposure.review`, `profile`,
  `summaries`, lint findings.
- Tool-format files (`syft`, `graph.calls`, HTML, Markdown, the fuzzing database's existing `run_meta.run_id`) carry
  it in the name; HTML and Markdown reports also print it in their footer or header.
- `graphify-out/` is named by graphify and `work/<skill>/` is private to one skill. Their files cannot or need not
  carry the id; they are identified by the run directory they are in. A snapshot is named by its commit id, which
  the manifest of every run that uses it records.
- The two published documents keep their fixed names and carry the id in content (see "Principle tension").

**Manifest.** `run.<run_id>.json`: `layout` (1), `run_id`, `target` (resolved absolute path), `ref` (`null`, or
`name` and `commit`), `started_at`, `opened_by` (`plugin:skill`). A run whose manifest is missing, unreadable, of
another `layout`, or disagrees with the directory name is skipped by `latest`; named explicitly, it is an error telling
the user to update the plugin or start a new run.

**Stem table.** The resolver holds one table of every permitted file: stem, extension, home, kind (contract, index,
rendering), pairing class (run-scoped or provenance, answer 5), owning skill, schema name, and the stems it is
derived from. A path can be obtained only for a row of the table. The table is the inventory above in code; adding
a handed file means adding a row. It is written complete in the first landing, so later landings add copies of the
module, not rows.

### 2. One resolver, copied

Plugins cannot share code. The canonical module is `scripts/runfiles.py` at the repo root (not shipped), standard
library only because skills document a `python3` fallback. A generator, `scripts/gen_runfiles.py`, writes a
byte-identical copy to `<plugin>/scripts/runfiles.py` for discover, test-integration, report, test-api-workflows,
test-api-fuzzing and localization. A pytest (`tests/test_runfiles_copies.py`) fails when any copy differs from the
canonical bytes, or when a plugin script composes a run path or declares the id format itself; the existing
`uv run pytest -q` gate covers it and CI gains no sixth step. CLAUDE.md's "Derived artifacts" list gains the
generator. A copy learns its plugin's name from the plugin manifest one level above `scripts/`, so copies stay
identical.

The module is a library for the plugin's scripts and a small CLI for skills, because agents write most contracts
with a file tool:

- `open <target> [--ref <ref>] --skill <plugin:skill>`: create a run, prune, print `run_id`, the run directory, the
  target, the ref and the scan root as JSON.
- `join <target> --run <id|latest> [--need <stem>]... [--lacks <stem>]`: find a run for this target (and ref), print
  the same JSON.
- `path <target> --run <id> <stem>`: print the absolute path of one permitted file (the draft name for a contract
  the caller is about to write; this claims it).
- `seal <target> --run <id> <stem>`: check the draft and rename it to its final name.

Everything that reads or writes a generated file goes through the module: it builds the name and checks `run_id` in
the content on read. It also provides the atomic writer and the scratch directory, so no other script in the six
plugins imports `tempfile` or reads the cwd.

**`--run` is validated before any path is built.** The value must be the literal `latest` or match the id regex in
full; anything else exits 2 before the resolver touches the filesystem or joins a path. Stems and `--profile` names
are checked the same way against the table and their regex. Test:
`tests/test_runfiles_run_arg.py::test_run_value_is_validated_before_any_path_is_built`, parametrized over `../x`,
an absolute path, the empty string, an id with a trailing newline and an id in upper case, asserting exit 2 and
that nothing was created or read under a redirected root.

### 3. Finding a run; flags

- **Target.** `[path]` stays: it names what to analyze. Its default changes from the cwd to the git top level that
  contains the cwd (the cwd itself only when it is in no repository). The resolved path is the manifest's `target`.
- **Invoked by another skill.** The invoking skill passes `--run <id>` and the target. The invoked skill uses what the
  run holds, produces what it needs and the run lacks (by invoking the producer by name with the same `--run`), and
  refuses when its own contract already exists there.
- **Standalone, no `--run`.** A skill that can produce its inputs opens a new run, as a standalone consumer does
  today. A skill that cannot (`report:project`; the chaos executor steps; test-api-fuzzing `report`, `analyze`, `fp`)
  uses `latest`.
- **`--run <id>`.** That exact run. Its manifest target must be the target given and its ref the `--ref` given, when
  one is given; otherwise exit 2.
- **`--run latest`.** The newest run for this target and ref that holds a sealed file for every stem the skill needs
  and holds neither a sealed file nor a draft of the skill's own contract. When there is none, a skill that can
  produce its inputs says so and opens a new run; one that cannot exits 2 naming what is missing.
- **A run another session is still working in** is, for a given skill, a run that lacks a sealed file the skill
  needs: `latest` passes over it until the file is sealed. Once the inputs are sealed the run may be joined while its
  opener continues; the two sessions write different stems, and the draft claim stops both producing the same one. A
  run has no end marker, because later skills keep adding to it; completeness is always asked per needed stem.
- **Renderings are exempt** from "refuses when its own output exists" and from `latest`'s "lacks its own" filter:
  `report:project`, the HTML reports and `summaries` are regenerated in place.
- **Project data outlives its run.** A chaos plan or a fuzzing result is found from the target and the id alone
  (`<project root>/.local/<area>/<stem>.<run_id>.<ext>`), whether or not the temp run still exists. `latest` there is
  the newest id in that directory (test-api-fuzzing keeps `latest.db`, its pointer to the last complete run).
- **Scripts** take `--run <id>` (and the target where a file may outlive its run) and no path. Target, ref and scan
  root come from the manifest (the scan root is the target, or the commit's snapshot for a `--ref` run). No file's
  content
  carries the path of a generated file: `depscan`'s `run_dir` and `scan_root`, and the resolution's `root`, `graph`
  and `calls_graph`, are removed, and the synthesis `target` is no longer resolved against the synthesis file's
  directory (`exposure.py:99-113`).

Every path-taking argument, classified:

| Class | Arguments | After |
|---|---|---|
| Target | skill `[path]`; `depscan.py path`, `profile_inventory.py path`, `find_specs.py root`, `exposure.py --root`, `docs_fanout.py --root`, `pkglifecycle.py path`, `bump.py --root`, `refresh_gh_projects.py --cwd`, `env_check.py --root` | kept where it opens a run or inspects a tree; scripts that work in a run take it from the manifest |
| Project file | `cats_tool.py init --spec --rules`; `check-i18n.py file --diff`; `find_duplicate_localizations.py --file` | kept (scope boundary) |
| Generated file | every flag and positional in the ADR's "removed" list | derived from `--run` |
| Script intermediates | `health.py DEPGRAPH_OUT.json`, `docs_fanout.py --ranked`, the resilience worklist | fixed names under `work/<skill>/`, chosen by the script |
| External input | chaos `--profile <file>`; report `--openapi`, `--schema`; `arazzo_lint.py --arazzo --openapi`; localization `--config` | Local config and plugin records, below |

External inputs, without path flags:
- **Environment profile.** Profiles are per environment (`name`, `cloud`, `addressing`, `do_not_touch`,
  `chaos-plan/SKILL.md:89-94`), so one fixed file is not enough. `--profile <name>` selects
  `.local/chaos/profiles/<name>.json` (the name is checked against `^[a-z0-9][a-z0-9-]*$`, never a path); with none
  the skill asks, as today. The profile merged with the user's answers is the run file `profile.<run_id>.json`.
- **OpenAPI spec and Arazzo document.** `report:project` and `arazzo_lint.py` read `openapi_spec` and `arazzo_spec`
  from `.local/openapi/config.yaml` themselves. This adds a Local-config edge from `report` to that file.
- **i18n config.** Always `.claude/i18n.config.json` at the project root; `--config` is removed.
- **Schemas.** The first time a plugin's resolver opens or joins a run it writes `plugin.<plugin>.<run_id>.json`
  recording that plugin's contracts directory. `report:project` maps each stem to its owning plugin and schema name
  through the stem table and reads the schema from the recorded directory. Skills stop asking each other for schema
  paths. A contract whose plugin left no record is rendered "not validated", as a file without a schema is today.
- **Inputs of `report:project`.** It renders every recognized contract of the run (and the run's chaos plan in
  `.local/chaos/`), plus `docs/journeys.md` and the configured Arazzo and OpenAPI files. Kind recognition strips
  `.<run_id>` from the name.

**User-facing deliverables.**
- Reports are run files: `exposure.<run_id>.html`, `resilience.<run_id>.html`, `run-report.<run_id>.html`,
  `dependencies.<run_id>.md`. The skill prints the path; `--open` still opens it. `docs/resilience.html` is no longer
  written into the target.
- **The chaos plan is project data.** A separate agent executes it later, fills `restore_state` and `result` in it,
  and refreshes its report, and the skill tells the user to keep a plan that holds results as a record. It cannot live
  where a reboot or pruning deletes it. `chaos-plan.<run_id>.json` and `chaos-plan.<run_id>.html` are written to
  `<project root>/.local/chaos/`. The executor runs `chaos_plan.py check` and `chaos_report.py --force` with the
  target and `--run <id>` (default latest), which need only the plan. This replaces the skill's "nothing is written
  inside the repository" with "writes only under `.local/chaos/`".
- **Published documents.** The skill writes the run file first; the resolver then copies it to `docs/journeys.md` or
  `docs/dependencies.md` under the manifest's target. A `--ref` run never publishes (the checked-out tree is not the
  one described).
- The Arazzo document stays at the `arazzo_spec` path from config (scope boundary).

### 4. Reruns, retention, overlap, leftovers

- **A rerun is a new run**, on the same working tree or the same commit. Nothing is overwritten.
- **One of each.** A run holds one file per stem. A producer invoked in a run that already holds its contract refuses;
  the remedy is a new run.
- **Edits in place** are the ones the workflow defines: a producer's fix-and-validate loop (`--force` keeps that
  meaning), `synthesize` reconciling ids in the envelopes, `journeys` amending personas, `exposure.py review`, the
  executor filling a plan's `restore_state` and `result`.
- **Freeze rule.** Once a contract derived from a file exists in the run, every script write to that file is refused,
  naming the derived files; the remedy is a new run. Renderings freeze nothing.
- **Retention (run directories only).** `open` prunes after creating the run. For the new run's target, runs beyond
  the five newest are deleted. A directory under the root whose manifest is absent or unparseable is deleted too; a
  parseable manifest of another `layout` belongs to another resolver version and is never touched. Nothing whose
  top-level files were modified in the last 24 hours is deleted, so another session's live run is safe. Pruning never
  fails an `open`; it reports what it could not delete. The constants are not configurable.
- **Snapshots.** A snapshot is deleted when no remaining run's manifest names its commit. The manifest is written
  before the snapshot is extracted, so a snapshot in use always has a run that names it.
- **Project data is never pruned by the resolver.** Chaos plans are kept until the user deletes them; fuzzing results
  keep their existing `keep_runs` pruning.
- **Second run of a script inside one run.** Writes are atomic (temporary file, rename). Without `--force` an existing
  output is an error.
- **A stale draft** (its producer died) blocks that stem in that run; the remedy is a new run.
- **Overlapping runs** have different directories and do not interact. Two skills writing one stem in one run: the
  second fails on the existing file. The six discovery skills write six different stems.
- **A failed run's leftovers** stay until pruned and are never picked up implicitly. Joined by id, the run's valid
  files are used and its missing ones produced; a truncated agent-written file fails its consumer's read with the
  file named, and the remedy is a new run.

### 5. Pairing

One rule: **a consumer working in run R reads input X only from the path the resolver derives for (R, X), and rejects
it unless the content's `run_id` is R.** The resolver's reader does both; no script opens a generated file any other
way. Tool-format inputs are paired by location and name alone.

It replaces:
- `inputs.synthesis_sha256`: recorded by `resilience_evidence.py`, checked by `resilience_check.py`,
  `resilience_report.py` and `chaos_plan.py` (`require_same_analysis`, `read_resilience`).
- `exposure.py` `_require_scan_ref` and its `<run_dir>/depscan.json` requirement.
- target/ref comparisons used as pairing: `depgraphlib/merge.py:52-54`, `resiliencelib/evidence.py:141-151`,
  `chaoslib/inputs.py:462-473`. `target` and `ref` stay in the contracts as facts, filled from the manifest.

**Two pairing classes**, recorded per stem in the table:

| Class | Stems | Check on read |
|---|---|---|
| Run-scoped | everything in a run directory: the manifest, plugin records, `depscan`, `syft`, `ids`, `stack`, `docs`, `topology`, `personas`, `journeys`, `access-matrix`, the six category envelopes, `synthesis`, `exposure.resolution`, `graph.calls`, `exposure`, `exposure.review`, `synthesis.exposure`, `resilience`, `conventions`, `critique`, `state`, `scenarios`, `profile`, `summaries`, lint findings, `dedupe-plan`, and the reports (`exposure`, `resilience` and `run-report` HTML, `dependencies` and the journeys document as run files) | the rule above: content `run_id` must be the reader's run |
| Provenance | `docs/journeys.md`, `docs/dependencies.md`; `.local/chaos/chaos-plan.<run_id>.json` and `.html`; everything in `.local/cats/results/` | the id says which run wrote the file; it is never compared with the reader's run |

A later run reads a provenance-class file in one of two ways, and no other:
- a published document at its fixed path under the project root (`exposure` and `arazzo` read `docs/journeys.md`
  written by an earlier `integration-test-plan` run);
- a project-data file by the id the user names, or the newest by id in its `.local/<area>/` directory (the chaos
  executor and `report:project` for plans; test-api-fuzzing `report`, `analyze` and `fp` for results, through
  `latest.db`). The resolver still requires the id in the name and the `run_id` in the content to agree.

A published document is not rewritten when only its id would change: `publish` compares the new document with the
existing one with `run_id` values set aside and leaves the file alone when nothing else differs. The id in a
published document therefore names the last run that changed it.

Hashes that remain, and why they are not pairing: the Content-Security-Policy `sha256-` sources in generated HTML
(`reportlib/page.py:32`, `runreport/page.py:13`, `chaoslib/markup.py:39`) are browser syntax for inline style and
script. The SHA-256 a report prints for each input file (`resiliencelib/render.py:291,318`,
`runreport/frame.py:82`) identifies a file; it is replaced by the run id so that one question has one answer.
`PINNED_FULL_SHA256` is a test's pin of rendered bytes and stays as a test technique.

### 6. `--ref` runs

`open --ref` resolves the ref to a commit and records `name` and `commit` in the manifest. `depscan.py --run <id>`
extracts `git archive <commit>` into `<root>/snapshots/<commit>/` when it is absent (the existing staging-directory
extraction and rename, `depscanlib/run.py:68-91`; a second extractor that loses the rename uses the winner's tree),
makes the tree read-only, and keeps the refused-links list beside it. The run's own record of refused links is the
scan's `unsafe_links` (`depscanlib/report.py:76`), so there is no `refused` run file.

**Shared per commit, not per run.** Measured on this repository: `git archive HEAD` is 6,973,440 bytes for 582
tracked files. Per-run snapshots under a 24-hour prune floor would cost one such copy per rerun, growing with
repository size times reruns, and the floor exists precisely so that nothing is deleted under a live session, so
"delete the superseded run's snapshot at once" is not safe: a second session may be reading it. Sharing bounds the
cost at one copy per distinct commit among retained runs, however many reruns there are, and keeps today's behavior
(`run.py:102-106` reuses the snapshot of a commit).

It is keyed by the commit id git reports, not by a hash this code computes, and it does not weaken the pairing
rule: a snapshot is the target at that commit, an input in the same position the working tree has in a working-tree
run, and a commit id names its content exactly. Nothing a run generates is shared.

`--run latest --ref <name>` matches on the resolved commit, so a moved branch finds no run and starts a new one.

### 7. Contracts and what is superseded

- **Optional top-level `run_id` (string)** is added to sixteen schemas: discover `stack`, `docs`, `topology`,
  `personas`, `journeys`, `access-matrix`, `discovery`, `synthesis`, `exposure`, `resilience`; test-integration
  `conventions`, `critique`, `state`, `scenario`, `chaos-plan`; report `summaries`. Optional in the schema, required
  by every reader (the #154 precedent). #155 records that the repo's validators have no `pattern` support, so the
  format is checked by the resolver, not the schema.
- **`resilience.inputs.synthesis_sha256` is removed** from the schema, producer, checker, consumers and example. It
  shipped on 2026-12-05 as optional, and no file carrying it is reachable under the new scheme.
- The per-category schemas and `dependency-core` are unchanged. No `contract_version` and no plugin version moves.
- The manifest and plugin record are defined by the resolver module, which every participant holds a copy of, and are
  documented in ARCHITECTURE.md. `layout` lets an older copy reject a newer run with an actionable message.
- Superseded: ADR 0001 where it conflicts, #154 Decisions 2 and 3, chaos-plan's ask-for-the-synthesis clause; listed
  in the ADR.

### 8. Rollout

Three landings, each with its own plan, done gate, review and push to `main`.

| Landing | Contents | Why it stands alone |
|---|---|---|
| 1 | resolver, generator, identity test, structural test; discover, test-integration, report, test-api-workflows | one handoff chain: every file one of the four writes is read by another of the four, so it is atomic |
| 2 | test-api-fuzzing | its files are read only inside the plugin |
| 3 | localization, environment | no file of theirs is read by another plugin |

The split was checked against the inventory's reader column and an `rg` for cross-plugin readers. The only reader
outside these plugins is `test-api-workflows:init`, which reads the `spec` key of `.local/cats/config.yaml`
(`test-api-workflows/skills/init/SKILL.md:38`); landing 2 removes only `results_dir`. `environment:check` reads
`requirements.json` files, which no landing moves. `main` is consistent after each landing; the rule is universal
after the third.

Inside a landing the plan keeps the done gate (the five exit checks) green at every task boundary. Tasks are
vertical slices: a script, the fixtures and tests of everything that reads its output, and the prose of the skills
that run it, change together. Within landing 1, plugins install from `main`, and a producer writing new names with a
consumer reading old ones fails closed but fails, so nothing is pushed before its last task. Order in landing 1:
resolver and tests; the dependency chain from producers to consumers (depscan, discovery skills, synthesize, exposure,
resilience, dependency-report, chaos-plan); project discovery, integration-test-plan and report; test-api-workflows
(after #153 is merged into the branch).

## Calls made (design agent, under Eric's instruction), with rationale

1. **Temp dir for run directories, not `.local/`.** A run dir inside the target would be scanned by depscan, syft and
   graphify, would put a `--ref` snapshot of the repo inside the repo, and breaks the read-only rule for discovery.
   The temp dir is where runs live today under both harnesses.
2. **Flat root, id-named run dirs, no hash key.** The manifest carries target and ref; "latest" is a scan of a few
   manifests. No hash appears anywhere in lookup.
3. **Id in the directory name and in each file name.** Eric asked for it in every file name; a file copied out of
   its run still says which run it came from. The directory groups the tool-named trees.
4. **Subtree exemption** (`graphify-out/`, `work/<skill>/`, and the snapshot tree). Git and graphify choose those
   names; scratch is never handed on. Literal compliance is impossible for the tool-named trees.
5. **Published documents keep fixed names** with the id in content. See "Principle tension".
6. **Timestamp-plus-random id.** Sortable for "latest", readable in `ls`, unique without a counter file, and a strict
   extension of the id test-api-fuzzing already uses.
7. **New run by default; reuse only by `--run`.** Matches today (a standalone consumer bootstraps unless handed a
   file) and avoids silently analyzing a stale tree. `latest` is the short form of "the run I just made".
8. **Every producer always saves in a run** and replies with the path, the run id and a summary (small contracts may
   also be shown). Drops the three-way rule "handed a run dir, else reply, else session scratchpad"; the scratchpad is
   a location the harness chooses.
9. **Freeze rule instead of a digest.** Keeps one mechanism. What it does not catch is stated in the ADR.
10. **Snapshot shared per commit**, keyed by the commit id, in `<root>/snapshots/`. Answer 6, with the measurement.
11. **Schemas through plugin records; specs and profiles through `.local/`.** Removes `--schema`, `--openapi` and
    the profile path without a skill reaching into another plugin's directory. The plugin record holds the one path
    stored in content; it points at read-only plugin files and is written by the resolver about itself.
12. **Chaos plans in `.local/chaos/`.** The plan is executed and edited after its run; temp storage with pruning
    would delete an unexecuted plan or a record of results. Today's default is also a temp dir, but `--out` let a user
    keep the plan elsewhere, and `--out` goes.
13. **Profiles by name, not one fixed file.** A project can have several test environments.
14. **Reports only in the run; `docs/resilience.html` dropped.** One rule for the reports. A "write into docs/ when it
    exists" branch is the kind of per-skill rule being removed.
15. **Displayed input hashes replaced by run ids**; CSP hashes kept. Answer 5.
16. **Generator plus a pytest identity test**, not a sixth CI check.
17. **`run_id` optional in schemas, required by readers.** Additive under the no-bump rule; examples stay valid.
18. **test-api-fuzzing results fixed at `.local/cats/results/`.** `results_dir` is a user-chosen location, so it goes.
    Results are durable history (`keep_runs`), so they are project data, and `.local/` is already git-ignored where
    the plugin is set up. New files use the universal id and name form; lookups and pruning also recognize the legacy
    `cats-results-<YYYYMMDDTHHMMSSZ>.db` form so history stays usable. `init` resolves the repo root from git.
19. **localization** `backfill` opens a run; the plan is `dedupe-plan.<run_id>.txt` and locale backups go to
    `work/localization/`. `-o`, `dedupe_plan_file` and `--config` go.
20. **environment** resolves config-file checks from the git top level.
21. **Default target is the git top level**, not the cwd.
22. **Scope boundary at the project's own tracked files.** Their location belongs to the project; forcing one would
    break existing repositories and is not file handling between skills. This is a boundary of the rule, stated once,
    not an exception per skill.
23. **`.local/` falls back to the main checkout in a linked worktree**, the rule the session plugin already uses.
24. **Pruning constants** (five runs per target, 24-hour floor) are fixed, not configuration.
25. **Completion is the final file name**, reached by `seal`, not a marker in the manifest. A manifest updated by
    six concurrent skills needs a lock; a rename does not. The draft name doubles as the claim that stops two
    sessions producing one stem in one run.
26. **Two pairing classes** rather than one rule with exceptions: files in a run directory are paired; files that
    later runs read by design carry the id as provenance. The class is a column of the stem table.
27. **The structural test keeps one list, shrunk to empty.** A pending list of existing violations that tasks
    remove by the end of landing 3, with no permanent exemptions. Controller ruling (2026-12-06): Eric said all
    file handling and that scope may grow, so landing 3 also moves the process-private temp use in dependencies
    (`bumplib` `python.py`), issues (`refresh_gh_projects.py`) and session (`mktemp`) onto the scheme: three small
    tasks.
28. **Three landings.** Answer 8.

## Principle tension (one; resolved by call 5, flagged for Eric)

"Embed the run id in the name of every file generated during that run" and "a relative path from the project root"
pull apart for `docs/journeys.md` and `docs/dependencies.md`. A run id in those names would add a new committed file
per run and leave `arazzo` and `exposure` with no fixed file to read. The call: the run always holds the id-named
file; the published copy keeps its fixed name and carries the id in content, and is left untouched when only the id
would change (answer 5). If Eric wants the id in the published names too, readers would need a "newest in `docs/`"
rule, which is a second lookup mechanism.

## Consequential unknowns

- **Temp dir across sessions.** Checked in this Claude Code session on macOS: `$TMPDIR` and `tempfile.gettempdir()`
  are the per-user `/var/folders/.../T`, not the per-session scratchpad, so `--run <id>` and `latest` work across
  sessions until the OS cleans the temp dir. Not checked: the Codex sandbox, and Linux hosts where the temp dir is the
  shared `/tmp`. Where a session gets its own temp dir, reuse is same-session only and a skill starts a new run.
  Project data and published documents do not depend on this.
- #153 is rewriting test-api-workflows lint handling; its rows are provisional.
- Every repository that already has a `.local/cats/config.yaml` needs a one-time edit and a move of its results
  directory. How many there are was not checked (it means reading other repositories).
- A target whose `.local/` is not git-ignored will show chaos plans as untracked files.

## What the implementation plan must sweep

- **Pins of the old pairing:** `synthesis_sha256` in 9 test files (30 hits) plus `tests/resilience_fixtures.py`, the
  schema and `resilience.example.json`; the scan-ref tests in `tests/test_exposure_resolve.py` (around line 512); the
  byte-identical-copy test (`tests/test_chaos_cli.py:611`), replaced by same-run and foreign-run tests; target/ref
  mismatch tests for depgraph, resilience evidence and chaos inputs.
- **Pins of names and flags:** 54 of the 132 Python files under `tests/` mention a run dir, an old file name or a
  removed flag (`--out` in 17 files, bare `<kind>.json` names in 26, `tmp_base` in `tests/test_depscan_run.py`). Tests
  reach the root through `TMPDIR` in subprocesses and a keyword argument in process; no CLI gains a path flag for
  tests.
- **Rerun tests** that assert a byte-identical second run now hold only inside one run: `tests/test_chaos_cli.py:137`,
  `tests/test_chaos_report.py:619`, `tests/test_exposure_resolve.py:420`, `tests/test_exposure_link.py:553`,
  `tests/test_docs_fanout.py:557`.
- **Prose pins:** the run-dir list in `discover/references/running-discovery.md:52-67`; the ARCHITECTURE.md Contract
  row, catalog Outputs columns, core-chain paragraphs and entry points; `README.md`; the "handed a run dir" clause in
  nine skills; every `mktemp` in skill prose; chaos-plan's "nothing is written inside the repository"; the shared
  wording tests for the six discovery skills.
- **Contract examples and fixtures:** `run_id` added to the examples of the sixteen schemas; `tests/fixtures`
  (48 files) renamed where a test builds a run from them; `PINNED_FULL_SHA256` in `tests/test_run_report_whole.py:23`
  re-pinned after the rendered diff is reviewed.
- **Structural test, added in the first task of landing 1:** fails on any path-taking flag or positional outside the
  target and project-file classes; on `tempfile`, `mktemp`, `gettempdir`, `getcwd` or `Path.cwd` outside the
  resolver; and on that wording (`mktemp`, `--out`, "scratchpad", "beside the", "current directory") in SKILL.md
  prose. It starts with an explicit pending list of today's violations; every task removes its entries; the list is
  empty at the end of landing 3 (call 27).
- **Pipeline test:** runs the script chain in skill order (`open`, depscan, idmap, depgraph, health, validate and
  seal, exposure resolve/link/review/enrich, resilience evidence and check, the three reports, chaos generate, check
  and report, project report) with only the target and `--run`, from a cwd unrelated to the target and the root,
  using recorded agent-written contracts as fixtures; then opens a second run and asserts that each consumer rejects
  a file of the second run placed in the first.
- **`--run` validation test** named in answer 2.
- **Gate:** the plan keeps the done gate green at every task boundary, in vertical slices (answer 8).
- **New tests:** resolver unit tests (id format, exclusive create, root refusals, stem allowlist, `latest` selection,
  rendering exemption, draft claim and seal, freeze rule, pruning floor and foreign-layout protection, snapshot reuse
  and reference pruning, publish leaving a document alone when only its id differs, second and overlapping runs,
  leftovers, `.local/` worktree fallback); copy identity; a regression test per replaced check that fails before and
  passes after (a file from another run is rejected by each consumer).
- **Docs:** ADR 0004; a "Run files" section in ARCHITECTURE.md (homes, layout, manifest, stem table, the new `report`
  to `.local/openapi/config.yaml` edge, `.local/chaos/`); CLAUDE.md derived-artifacts item for the generator.
- **#155 leftovers:** `tests/test_resilience_check.py` `TestCli.setUp` loses its digest computation with the digest;
  confirm no test recomputes a serialization that a script writes. `topology/SKILL.md`'s Output location line and the
  six discovery skills' last-step lines are rewritten by this change: wrap them to their neighbors' width and add a
  wrap test for those sections.

## Size

Seven of eleven plugins change. About 35 of the 47 plugin SKILL.md files, about 40 existing script files (22 in
discover), one new canonical module with six generated copies and a generator, 16 schemas, about 54 test files plus
new ones, and five documents. Landing 1 (the handoff chain) is roughly four fifths of it: 27 skills, about 33
scripts, all 16 schemas. Landing 2 is 6 skills and 3 scripts; landing 3 is about 2 skills and 3 scripts.

## Left to the builder

- The resolver's exact CLI verbs and JSON output, provided skills never compose a path.
- Error wording, provided each names the run, the file and the remedy.
- Task boundaries, provided each task leaves the five exit checks green.

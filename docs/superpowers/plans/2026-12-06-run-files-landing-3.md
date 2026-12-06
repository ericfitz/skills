# Run Files Landing 3 Implementation Plan (#156): localization, environment, and the last temp uses

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Finish #156: put `localization` and `environment` on the run-id file scheme, move the process-private temp use in `dependencies`, `issues` and `session` onto it (spec call 27), and end with a structural test that holds no pending entry and no exemption for any of the eleven plugins.

**Architecture:** Each temp or cwd use is taken down one ladder: remove the file; else stage it beside the file it replaces; else put it in a run's scratch, with one run per user-level invocation. `localization` and `dependencies` get generated copies of the resolver. `environment` and `issues` ask git for the top level and need no copy. `session`'s shell scripts keep private directories under the state home the spec already accepts for that plugin. The pending tables in `tests/runfiles_structure.py` are deleted, and the scans assert an empty result directly.

**Tech Stack:** Python 3.9+ for the two localization scripts (PEP 723, `uv run`; one needs `pyyaml`), Python 3.10+ `bumplib`, bare `python3` for the issues hook script, Bash 3.2 for `session/scripts`; the standard-library-only `runfiles.py` copy; pytest and unittest in the flat `tests/` directory; ruff; shellcheck.

**Spec:** `docs/superpowers/specs/2026-12-06-run-files-design.md` (Inventory D and E rows for these five plugins and the "Process-private temp use" paragraph; "Scope boundary"; scheme sections 1 to 5; section 8; calls 19, 20, 21, 22, 23 and 27; "What the implementation plan must sweep") and `docs/adr/0004-one-run-id-scheme-for-file-handling.md` with its landing 2 addendum. Executors read both with this plan. `docs/ARCHITECTURE.md` "Run files" describes the resolver as landed.

**Base and verification:** written against `6624a46` on branch `156-run-files-l3`, where the suite is `4451 passed, 3708 subtests passed` (341 s, run for this plan). Nothing else in this plan was executed: every fail-before and pass-after result is for the implementer to observe and report. File and line references were read at `6624a46`.

**Recon (read at `6624a46`):**
- Pending entries today (`tests/runfiles_structure.py`): `ARGUMENTS` has three `generated` rows (`--config` in both localization scripts, `--output` in `find_duplicate_localizations.py`); `CODE` has nine files (`dependencies/…/python.py: 2`, `environment/scripts/env_check.py: 1`, `issues/scripts/refresh_gh_projects.py: 3`, `localization/scripts/check-i18n.py: 3`, `find_duplicate_localizations.py: 1`, and four `session/scripts/*.sh` with 1, 1, 1 and 2); `PROSE` has three files.
- Two of the three `PROSE` rows are substring hits, not violations: `--out` matches `--outdated` in `dependencies/skills/bump/SKILL.md` and `--output` (a `gh` flag in a refusal list) in `session/skills/go/SKILL.md`.
- No detector token sees localization's other old names: `/tmp/i18n-dedup-backups` (`backfill/SKILL.md`), `$TMPDIR/old-<basename>` (`analyze` and `coverage`), `<file_path>.bak` (`update-json`, which the spec's inventory missed), `dedupe_plan_file`, `localization_dedup_plan.txt`, `-o`. Empty tables alone would not prove the plugin converted; Task 5 adds a prose pin.
- Neither localization script has a test. Both duplicate `find_i18n_config` and `load_i18n_config`. Both declare `requires-python = ">=3.8"` but use `Path | None` in signatures without `from __future__ import annotations`; the resolver's floor is 3.9.
- `scripts/runfiles.py` has one localization row, `dedupe-plan.txt` (home `run`, kind `index`, owner `localization:backfill`); `--format yaml` has no row. `_write` refuses a second write of an `index` row without `force`. `backfill` step 1 runs the dedupe script twice in one pass.
- `runfiles.py scratch --skill <plugin>:<skill>` and `runfiles.scratch(run, name)` both yield `work/<name>/`; the CLI takes the name from the skill half.
- `runfiles.plugin_of(script)` reads `<script's directory>/../.claude-plugin/plugin.json`, so a call from `bumplib/ecosystems/python.py` must pass the path of `dependencies/scripts/bump.py`.
- Every `open_run` prunes and takes one of the target's five retained slots (spec section 4).
- Converted plugins already stage atomic writes beside the destination without `tempfile`: `test-api-fuzzing/scripts/catslib/results.py` (`.report-<id>.<hex>.tmp`, then `os.replace`) and `discover/scripts/resilience_evidence.py`.
- `pip-audit --help` (run for this plan): `--locked` "only applies to auditing from project paths" and `-r` takes a file. The lockfile audit needs a directory holding `pylock.toml`; the file cannot be removed.
- `env_check.py --root` is the plugin discovery root, not the repository; `build_report` takes `repo_root` and defaults it to `Path.cwd()`. All six `scope: repo` entries in the marketplace are `.local/…` paths. `issues` and `test-ui` read `.local/` at the top level with no main-checkout fallback; the three converted plugins fall back (`runfiles.local_dir`).
- `session`: `python3` is optional (`requirements.json`), hooks always exit 0, and state lives under `${XDG_STATE_HOME:-$HOME/.local/state}/session-plugin/`. Four of the five `mktemp` calls are in `selftest()`; the fifth captures the output of `.local/state-checks.sh` in a file because a pipe would stall on a timed-out child. No script names `/tmp` or `TMPDIR`. `tests/test_session_scripts.py` runs every `--self-test`.
- `runfiles._record_plugin` records a `contracts_dir` path without requiring it to exist, so a plugin with no `references/contracts` (`localization`, `dependencies`) can open a run.
- `environment/requirements.json` declares only `uv`; `env_check.py` will now run `git`.
- `docs/ARCHITECTURE.md` "Run files" names the plugins that carry a copy and says a landing that gives another plugin the resolver adds it to `PLUGINS`; no test ties that sentence to the generator.
- pytest's `pythonpath` holds `test-api-fuzzing/scripts`, `dependencies/scripts`, `scripts` and `tests`; `import runfiles` in a test resolves to an identical copy.

## Global Constraints

- **No version moves.** No `version` in any `plugin.json` or `marketplace.json`. Installed copies of `session` and the others change at the next plugin update.
- **The done gate passes at every task boundary** (six commands below). A task that cannot reach green as written stops and reports; it does not weaken a test, skip one, or edit a file its task does not name (a test that fails only because it pins an old name or flag is fixed in that test and reported).
- **The structural tables move with the code.** `tests/test_runfiles_structure.py` fails on a stale entry and on a new one. Each task states the rows it must leave; confirm with the scan, do not guess.
- **No evasion.** A temp or cwd use is replaced only by: git asked for the top level with the inherited working directory; the resolver (`cli_target`, `open_run`, `join_run`, `scratch`, `project_file`); a sibling of the file being replaced; or, in `session` only, `state_scratch`. Never by a spelling the detector misses: no new `Path(".")`, `Path()`, `os.curdir`, `PWD`, `/tmp` or `TMPDIR` in a plugin script.
- **A run is opened at most once per script invocation,** after arguments and config are vetted, and never from a hook, from `session:go` or `session:handoff`, per project in a loop, or by a dry run. (`bump` calls `audit` once per ecosystem, plus at most one retry.)
- **No path to a generated file** enters through a flag, a positional, a config key, an environment variable or the working directory. What stays: `check-i18n.py file --diff` and `find_duplicate_localizations.py --file` (the project's own locale files, spec "Scope boundary"), kept inside the repository by `runfiles.project_file`.
- **The universal id format is never declared in a plugin.** Use `runfiles.is_run_id`. `tests/test_runfiles_copies.py` bans the literal texts in every plugin that carries a copy.
- **`CLAUDE.md` is not edited** (controller ruling), although the spec's sweep lists it.
- **New errors** are one plain message on stderr and exit 2, naming the run, the file and the remedy. Existing exit codes stay: a master locale that fails to load still exits 1, `bump.py` reports an exception as JSON on stderr with exit 1, and `refresh_gh_projects.py` and the session hooks keep "always exit 0".
- **Test isolation** is the autouse `estack_tmp` fixture in `tests/conftest.py`; no test writes under the real temp dir or the real state home, and no CLI gains a path flag for tests. Compare paths resolved (macOS `/var` is a symlink).
- **Nothing is pushed before Task 6.**
- **Cite by content, not line number.** If text has moved, make the change under the named heading. If you cannot find it, stop and report.
- `ruff format --check .` also formats ` ```python ` blocks in Markdown. Wrap new skill prose to its neighbors' width. Shell changes are `shellcheck`-clean (SC1091 is expected) and Bash 3.2 compatible.
- `uv run` everything; `rg` with an explicit path; American English. Stage only the files a task names; never `git add -A`; no pull request, merge or push. One commit per task, conventional message, ending with the attribution lines your dispatch gives you. Run the tasks in order, in one working tree.

### Done gate (run all six after each task; show the result)

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run scripts/gen_codex_manifests.py --check
bash scripts/verify-marketplace.sh
uv run scripts/gen_runfiles.py --check
```

## Review Focus

Input classes the spec implies and names no test for. Each has its test in the owning task.

1. **Where the command is run from:** a subdirectory of the project, a linked worktree, a directory in no repository; and a config or a shell-expanded file argument that was correct only relative to a subdirectory. Task 1 (`env_check.py`, `refresh_gh_projects.py`), Task 4.
2. **What an existing user still has:** a `.claude/i18n.config.json` carrying `dedupe_plan_file`, and command lines with `--config`, `-o`, `--output` or an abbreviation of them. Rejected with the remedy; nothing written, no run opened. Tasks 4 and 5.
3. **A project-file argument that leaves the repository:** absolute, `~`, `../`, a symlink out; and two locale files with one base name in different directories. Task 4.
4. **A second pass in one run, and a `--run` that is not this project's run or not an id** (`latest`, `../x`, an absolute path, the empty string, a trailing newline, upper case). Tasks 4 and 5.
5. **A state home that cannot be used** (`XDG_STATE_HOME` names a regular file): `repo-state.sh` still reports and exits 0; a self-test fails instead of falling back to a temp directory. Task 2.
6. **An audit that cannot open a run** must fail, never report "no advisories". Task 3.
7. **Second and overlapping runs, and leftovers** (Definition of Done D). See the table below.

### Second run, overlap, leftovers

| Step | Second run | Overlapping runs | From a failed run's leftovers |
|---|---|---|---|
| `check-i18n.py` without `--run` | a new run; fresh originals; locale files already sorted are rewritten identically | distinct runs; each rewrites the same locale files atomically, last writer wins | originals of the failed pass stay in its run until pruned |
| `check-i18n.py --run <id>` again | the first original of each file is kept, never replaced | same as above inside one run: the exclusive copy keeps the first | same |
| `find_duplicate_localizations.py --run <id>` again | refused (the plan exists) unless `--force`, which replaces it | the second writer is refused | a plan from a failed pass is replaced only by `--force`, or a new run is used |
| `bump.py … audit` | a new run each call; one of five retained slots per target | independent runs | the export stays in its run's scratch until pruned; never read again |
| `refresh_gh_projects.py` | no rewrite when content is unchanged (as today) | each stages under its own random name; last `os.replace` wins | a staged `.gh-projects.json.<hex>.tmp` from a killed process is not read and not cleaned (as with `mkstemp` today) |
| `repo-state.sh` | a new `state-checks.<pid>` directory, removed before the report ends | distinct process ids | a directory left by a killed process is removed when its pid recurs or after one day |
| `--self-test` (session) | same | distinct process ids | same |
| `gen_runfiles.py` | writes nothing | not applicable | `--check` names stale copies |

## Calls made (under the no-questions rule; each is for Eric to confirm or reverse)

1. **One ladder for process-private temp use:** remove the file; else a sibling of the file it replaces; else run scratch. A resolver copy is added only where scratch is needed.
2. **`dependencies` gets a resolver copy and `audit` opens one run per call** (`dependencies:bump`), with each project's export at `work/bump/<n>/pylock.toml`. The existing test pins the export outside the project, and `pip-audit --locked` needs a directory.
3. **`issues` gets no copy.** The cache is staged beside itself under a random dot-name with exclusive create (the form `catslib/results.py` uses); the default for `--cwd` is git's answer from the inherited working directory.
4. **`session` moves all five `mktemp` uses to `${XDG_STATE_HOME:-$HOME/.local/state}/session-plugin/scratch/<name>.<pid>/`,** created exclusively. This is the home Inventory E accepts for the plugin. The resolver's root is not used because the scripts are shell, `python3` is optional for the plugin, and a run opened by `session:go` would take retention slots from real analyses. Self-test sandboxes move too, so no rule is narrowed.
5. **The prose detector matches `--out` as a whole flag** (`--out` not followed by a letter or digit). `--outdated` and `--output` were false hits; a real path flag is caught by the `ARGUMENTS` classification of every `add_argument`.
6. **`environment` gets no copy** (spec section 2 lists none). `env_check.py` asks git for the top level; outside a repository a `scope: repo` config is reported not found with the detail `not inside a git repository`, instead of falling back to the cwd.
7. **`env_check.py` does not apply the main-checkout fallback for `.local/`** (spec call 23). Half of the `scope: repo` entries belong to plugins whose readers do not fall back (`issues`, `test-ui`), so a fallback would report ready where the plugin fails. In a linked worktree the finding names the path searched. The readers and the check should move together; the controller files an issue.
8. **Localization scratch is per skill** (`work/analyze/`, `work/backfill/`, `work/update-json/`), not one `work/localization/`. See "Spec conflict".
9. **Both localization scripts open their own run when not handed `--run`** (`check-i18n.py` as `localization:analyze`, the dedupe script as `localization:backfill`); `--run` takes an id, never `latest`; `--dry-run` opens nothing.
10. **Originals are copied, not moved, and the first copy in a run wins.** `os.rename` into the temp dir fails across file systems, and a second pass must not replace the true original with an already-sorted file.
11. **Locale-file arguments and `locales_dir` are relative to the git top level and kept inside it** (`runfiles.project_file`, the landing 2 rule for `--spec`). Breaking: an invocation from a subdirectory with paths relative to that subdirectory.
12. **The i18n config is read only at `<top level>/.claude/i18n.config.json`;** no walk-up. Breaking: a config in a subdirectory or above the repository.
13. **`dedupe_plan_file` is rejected by name** with the remedy; other unknown keys stay accepted, because skills read keys the scripts never see (`format_command`, `coverage`). A blanket unknown-key check is a separate change.
14. **The dedupe script gains `--force`** for `backfill`'s verify pass (spec section 4), **and the table gains `dedupe-plan.yaml`** so `--format yaml` keeps working. See "Spec conflict".
15. **`update-json`'s `<file_path>.bak` moves to run scratch.** Its `<file_path>.tmp` rename stays: a sibling of the file it replaces.
16. **The pending tables are deleted, not left empty,** and the classes `generated` and `target-cwd` leave `CLASSES`, so no row of either kind can be added.

## Spec conflict

Five places where this plan departs from the spec's text.

- **Scratch name.** Call 19 says locale backups go to `work/localization/`. The resolver names scratch by skill (section 1: "`work/<skill>/` one skill's private scratch"), the CLI cannot name another directory, and one shared directory would have three writers of one file name (the dedupe backup, the sort original, the update backup). Call 8.
- **Table rows.** Section 1 says later landings add copies, not rows. `--format yaml` has no row; Task 5 adds one, as landing 2 did, and updates the pin.
- **Copies.** Section 2 names six plugins. Call 27 moves `bumplib`'s temp directory onto the scheme, which needs a seventh copy in `dependencies`.
- **Outside a repository.** Section 3 makes the cwd the default target there. `env_check.py` reports `scope: repo` configs as not found instead (call 6), so it never reads the cwd.
- **`CLAUDE.md`.** The sweep lists a derived-artifacts item for the generator. Not done here (controller ruling).

## File structure

| File | Responsibility after this landing |
|---|---|
| `localization/scripts/runfiles.py`, `dependencies/scripts/runfiles.py` | generated copies of the resolver (new) |
| `localization/scripts/i18n_files.py` | the one place the localization scripts find the project root, the config, locale files and their run; originals and atomic rewrite (new) |
| `localization/scripts/check-i18n.py` | sort and compare; no `tempfile`, no cwd read, no `--config` |
| `localization/scripts/find_duplicate_localizations.py` | the dedupe plan as a run file; no `--output`, no `--config` |
| `dependencies/scripts/bumplib/ecosystems/python.py` | the audit export in run scratch |
| `environment/scripts/env_check.py`, `issues/scripts/refresh_gh_projects.py` | the top level from git; a sibling staging file |
| `session/scripts/*.sh` | `state_scratch`; no `mktemp` |
| `tests/runfiles_structure.py`, `tests/test_runfiles_structure.py` | scans and classifications with no pending table |
| `tests/test_localization_check.py`, `tests/test_localization_dedupe.py`, `tests/test_localization_run_files.py` | new |

---

### Task 1: The cwd leaves environment and issues; `--out` is matched as a whole flag

**Files:**
- Modify: `tests/runfiles_structure.py`, `tests/test_runfiles_structure.py`
- Modify: `environment/scripts/env_check.py`, `environment/skills/check/SKILL.md`, `environment/references/requirements.schema.json` (the `scope` description only), `environment/requirements.json`
- Modify: `issues/scripts/refresh_gh_projects.py`
- Test: `tests/test_env_check.py`, `tests/test_github_refresh.py`

**Interfaces:**
- Produces: `env_check._git_top_level() -> Path | None`; `evaluate_config(plugin, entry, *, repo_root: Path | None, home: Path)`; `refresh_gh_projects._do_refresh(cwd: Path | None, verbose: bool) -> int`; `found_prose` unchanged in signature.

- [ ] **Step 1: Write the failing tests.**
  - `tests/test_runfiles_structure.py::test_detectors_on_synthetic_sources`: a SKILL.md holding `--outdated`, `--output` and `--out-dir` and one `` `--out` `` gives `{"--out": 2}` (`--out` and `--out-dir`); the existing assertions stay.
  - `tests/test_env_check.py`, new class `TestRepoScopeRoot`, each running `env_check.py check --json --root <a discovery root declaring one required config, path .local/thing.json, scope repo>` as a subprocess in a repository built with `tests/repobuilder.py`: `test_found_from_a_subdirectory` (cwd is `sub/dir`; the report's `missing` is empty); `test_not_found_names_the_top_level_path` (the finding's detail ends with `<top>/.local/thing.json`, never the subdirectory); `test_a_linked_worktree_is_checked_at_its_own_top_level` (`.local/thing.json` only in the main checkout: missing, and the detail names the worktree's path); `test_outside_a_repository_is_not_found` (cwd in no repository, `GIT_CEILING_DIRECTORIES` set to its parent: missing with detail `not inside a git repository`); `test_git_absent_is_treated_as_no_repository` (`PATH` without `git`). Unit: `evaluate_config(..., repo_root=None, ...)` returns `missing` for a required entry and `degraded` for an optional one; `scope: home` is unaffected.
  - `tests/test_github_refresh.py`: `test_default_resolves_the_repository_from_a_subdirectory` (no `--cwd`, process cwd is a subdirectory: the cache at the top level is rewritten); `test_no_staging_file_is_left` (after a rewrite `.local/` holds exactly the files it held before); `test_a_failed_replace_leaves_the_cache_and_no_staging_file` (`os.replace` patched to raise: the cache bytes are unchanged, no `.gh-projects.json.*` remains, exit 0); `test_the_rewritten_cache_is_owner_only` (mode `0o600`, as `mkstemp` gave).
- [ ] **Step 2: Run them; expect failures** (the subdirectory tests fail on the cwd read; the detector test fails on the substring count).
- [ ] **Step 3: Implement.**
  - `found_prose`: a token that starts with `--` is counted with `re.escape(token) + r"(?![a-z0-9])"`; other tokens as today.
  - `env_check.py`: `_git_top_level()` runs `git rev-parse --show-toplevel` with no `cwd` argument and a timeout, and returns `None` on a non-zero exit, `OSError` or timeout. `build_report` uses it when `repo_root is None`. `evaluate_config` with `scope: repo` and no root returns the entry's `missing` or `degraded` status with detail `not inside a git repository`.
  - `refresh_gh_projects.py`: `main` passes `Path(args.cwd)` or `None`; `_git_toplevel(None)` lets git use the inherited working directory; the "not inside a git repo" message names `--cwd` when given and says `the working directory` otherwise. `_atomic_write` stages at `path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")`, opened with `os.O_WRONLY | os.O_CREAT | os.O_EXCL` and mode `0o600`, then `os.replace`; on any failure the staged file is unlinked. `import tempfile` goes. The script still runs under `/usr/bin/python3` (3.9).
- [ ] **Step 4: Prose.** `environment/skills/check/SKILL.md`: one sentence where the JSON report's findings are described: repository config files are looked up at the top level of the git repository you are in, from any subdirectory, and are reported not found outside a repository. `requirements.schema.json` `scope` description: "the top level of the git repository containing the working directory" in place of "the target repo root". `environment/requirements.json` gains `git` as an optional tool (probe `git --version`; why: repository config files are looked up at the git top level, and without git they are reported not found).
- [ ] **Step 5: Structural tables.** Remove `CODE["environment/scripts/env_check.py"]`, `CODE["issues/scripts/refresh_gh_projects.py"]`, `PROSE["dependencies/skills/bump/SKILL.md"]` and `PROSE["session/skills/go/SKILL.md"]`.
- [ ] **Step 6: Run the done gate; commit** (`fix(environment,issues): resolve from the git top level, stage beside the cache; --out is a whole-flag match (#156)`).

### Task 2: session keeps its private files under the state home

**Files:**
- Modify: `session/scripts/repo-state.sh`, `session/scripts/handoff-hint.sh`, `session/scripts/apply-title.sh`, `session/scripts/idle-handoff.sh`
- Test: `tests/test_session_scripts.py`, `tests/runfiles_structure.py`

**Interfaces:**
- Produces, with byte-identical text in all four scripts: `state_scratch <name>`. It prints the path of a new private directory `${XDG_STATE_HOME:-$HOME/.local/state}/session-plugin/scratch/<name>.$$` and returns 0, or prints nothing and returns 1. It creates the parent with mode 700; removes entries of the parent last modified more than one day ago; removes a leftover of its own name (a dead process that had this pid); then creates the directory with a plain `mkdir`, so an existing one is a failure. No `python3`, no `perl`.

- [ ] **Step 1: Write the failing tests** in `tests/test_session_scripts.py`:
  - `test_self_test_passes_and_leaves_cwd_clean` also passes `XDG_STATE_HOME=<a fresh directory>` and asserts that `<it>/session-plugin/scratch` is absent or empty afterwards.
  - `test_state_scratch_is_identical_in_every_script` (the text from the line `state_scratch() {` to the next line that is exactly `}`).
  - `test_no_script_names_a_temp_directory`: none of the four contains `mktemp`, `TMPDIR` or `/tmp`.
  - `test_self_test_fails_when_the_state_home_is_unusable`, per script: `XDG_STATE_HOME` names a regular file; `--self-test` exits non-zero and creates nothing beside that file.
  - `test_state_checks_survive_an_unusable_state_home`: a repository with `.local/state-checks.sh`, `XDG_STATE_HOME` a regular file: `repo-state.sh` exits 0, prints `== state-checks` and `STATE-CHECKS: FAILED (state directory)`.
  - `test_state_checks_leave_no_scratch_behind`, over a passing, a failing and a timed-out `state-checks.sh` (`REPO_STATE_TIMEOUT=1`): the output is as today and `<state home>/session-plugin/scratch` is empty.
  - `test_self_test_passes_when_the_state_home_is_inside_a_repository`, per script: `XDG_STATE_HOME` is a directory inside a git repository (a home directory under git); `--self-test` passes.
  - `test_state_scratch_sweeps_only_old_leftovers`: an entry dated two days ago (`os.utime`) is gone after a run; one dated now is kept.
- [ ] **Step 2: Run them; expect failures.**
- [ ] **Step 3: Implement.** Add `state_scratch` to each script. `repo-state.sh` `state_section`: `dir=$(state_scratch state-checks) || { echo "STATE-CHECKS: FAILED (state directory)"; return 0; }`, capture in `$dir/output`, remove `$dir` before the status line. Each `selftest`: `tmp=$(state_scratch selftest) || exit 1` (`repo-state.sh` keeps its `cd … && pwd -P` around it), removed on every exit path; `repo-state.sh`'s self-test also exports `XDG_STATE_HOME=$tmp/state`, as the other three already isolate theirs. Every self-test exports `GIT_CEILING_DIRECTORIES` naming its sandbox by physical path, so a repository above the state home cannot turn a non-repository fixture into a repository. Reword `repo-state.sh`'s header: it never changes anything in the repository; the output of `.local/state-checks.sh` passes through a private directory under the plugin's state home.
- [ ] **Step 4: Check.** `shellcheck session/scripts/*.sh` is clean; `bash session/scripts/<each>.sh --self-test` passes under `/bin/bash`.
- [ ] **Step 5: Structural table.** Remove the four `session/scripts/*.sh` rows from `CODE`.
- [ ] **Step 6: Run the done gate; commit** (`fix(session): private files live under the state home, not a temp directory (#156)`).

### Task 3: dependencies: the audit export lives in run scratch

**Files:**
- Modify: `scripts/gen_runfiles.py` (`PLUGINS` gains `"dependencies"`), `scripts/verify-marketplace.sh` (`SCRIPTS` gains `dependencies/scripts/runfiles.py`)
- Create (generated): `dependencies/scripts/runfiles.py`
- Modify: `dependencies/scripts/bumplib/ecosystems/python.py`, `dependencies/skills/bump/SKILL.md`, `docs/ARCHITECTURE.md` (the sentence naming the plugins that carry a copy)
- Test: `tests/test_bump_eco_python.py`, `tests/runfiles_structure.py`

**Interfaces:**
- Consumes: `runfiles.open_run(target, *, skill, script)`, `runfiles.scratch(run, "bump")`.
- Produces: `_audit_uv(root: Path, project: str, work: Path) -> list` (writes `work / "pylock.toml"`); `BUMP_SCRIPT = Path(__file__).resolve().parents[2] / "bump.py"`.

- [ ] **Step 1: Write the failing tests** in `TestAuditAgainstLockfile` and `TestAuditEveryProject`:
  - `test_the_export_is_in_the_runs_scratch`: the `-o` path is `<run directory>/work/bump/0/pylock.toml`; the run directory's name satisfies `runfiles.is_run_id`; its manifest has `opened_by == "dependencies:bump"` and `target == str(self.root)`; `plugin.dependencies.<run_id>.json` exists.
  - `test_one_run_per_audit_however_many_projects` (manager `TWO`): exports at `…/work/bump/0/` and `…/work/bump/1/` of one run; exactly one run directory exists.
  - `test_a_second_audit_is_a_new_run`.
  - `test_an_audit_that_cannot_open_a_run_fails` (`runfiles.open_run` patched to raise `runfiles.RunFilesError`): `py.handle("audit", [])` raises; it does not return `[]`. Through `bump.main(["ecosystem", "python", "audit"])` that is exit 1 with the message in the JSON error on stderr.
  - `test_pip_audit_opens_no_run` (manager `pip`): no run directory is created.
  - `test_export_is_temporary_not_written_into_the_project` stays and passes.
- [ ] **Step 2: Run them; expect failures.**
- [ ] **Step 3: Implement.** Run `uv run scripts/gen_runfiles.py`. In `handle`, the uv `audit` branch opens one run with `runfiles.open_run(root, skill="dependencies:bump", script=BUMP_SCRIPT)`, and gives the project at position `n` the directory `runfiles.scratch(run, "bump") / str(n)`, created before the export. `import tempfile` goes. Reword `_audit_uv`'s docstring: the export goes to the run's scratch, outside the project, and is pruned with the run.
- [ ] **Step 4: Prose.** `bump/SKILL.md`, in the error-handling list beside "Audit/alerts fail": an `audit` that exits 1 with a run-files error could not open its run (the temp directory is unusable); that is an error to fix and re-run, not an empty result. `docs/ARCHITECTURE.md`: add `dependencies` to the plugins that carry a copy.
- [ ] **Step 5: Structural table.** Remove `CODE["dependencies/scripts/bumplib/ecosystems/python.py"]`.
- [ ] **Step 6: Run the done gate; commit** (`feat(dependencies): the audit export is run scratch; the plugin carries the resolver (#156)`).

### Task 4: localization: the resolver, one config rule, `check-i18n.py`

**Files:**
- Modify: `scripts/gen_runfiles.py` (`PLUGINS` gains `"localization"`), `scripts/verify-marketplace.sh` (`SCRIPTS` gains `localization/scripts/runfiles.py` and `localization/scripts/i18n_files.py`)
- Create: `localization/scripts/i18n_files.py`; (generated) `localization/scripts/runfiles.py`
- Modify: `localization/scripts/check-i18n.py`, `localization/skills/analyze/SKILL.md`, `localization/skills/coverage/SKILL.md`, `docs/ARCHITECTURE.md` (add `localization` to the plugins that carry a copy)
- Test: `tests/test_localization_check.py` (new), `tests/runfiles_structure.py`

**Interfaces:**
- Consumes: `runfiles.cli_target`, `open_run`, `join_run`, `is_run_id`, `scratch`, `project_file`, `RunFilesError`.
- Produces, in `i18n_files.py` (standard library and `runfiles` only; `from __future__ import annotations`):
  - `CONFIG_RELPATH = ".claude/i18n.config.json"`; `class I18nError(Exception)`.
  - `project_root() -> Path`: `runfiles.cli_target(None)`.
  - `load_config(root: Path) -> dict | None`: `None` when `<root>/.claude/i18n.config.json` is absent. `I18nError` when it is unreadable, not a JSON object, lacks `locales_dir` or `master_locale`, or carries `dedupe_plan_file`. Sets the `file_extension` default `"json"`.
  - `locale_files(root: Path, config: dict) -> tuple[Path, list[Path]]`: the master and the other locale files, sorted; `locales_dir` through `project_file`.
  - `project_file(root: Path, value: str, *, label: str) -> Path`: `runfiles.project_file`, with `RunFilesError` raised as `I18nError`.
  - `vet_run_arg(value: str | None) -> None`: `I18nError` unless `None` or `runfiles.is_run_id(value)`.
  - `get_run(root: Path, run_id: str | None, *, skill: str, script: str) -> runfiles.Run`: `join_run(root, run_id, script=script)`, or `open_run(root, skill=skill, script=script)` when `run_id is None`.
  - `back_up(run, skill: str, root: Path, path: Path) -> Path`: copies `path` to `runfiles.scratch(run, skill) / path.relative_to(root)` unless that copy exists; returns the copy's path.
  - `replace_file(path: Path, text: str) -> None`: a staged sibling `.<name>.<hex>.tmp`, exclusive create, the original's permission bits, `os.replace`.
- `check-i18n.py [file] [--diff FILE…] [--run RUN_ID] [-y] [--dry-run]`, parser built with `allow_abbrev=False`.

- [ ] **Step 1: Characterize today's report.** In `tests/test_localization_check.py`, a fixture builder makes a git repository (`tests/repobuilder.py`) with `.claude/i18n.config.json` (`locales_dir: src/i18n`, `master_locale: en-US`) and three locale files with unsorted keys, one missing key, one extra key, one value equal to the master's and one `.comment` exemption. `test_the_comparison_report_is_unchanged` runs the script from the top level with `-y` and asserts the three report sections for each locale and that each file is rewritten key-sorted with a final newline. It must pass before and after this task; run it now and show it passing.
- [ ] **Step 2: Write the failing tests** (subprocess, `sys.executable`; the root is redirected by `estack_tmp`):
  - `test_originals_are_copied_into_the_run`: stdout names `Run: <run_id>`; `<run>/work/analyze/src/i18n/<each>.json` holds the pre-sort bytes; nothing named `old-*` exists under the temp dir; the manifest's `opened_by` is `localization:analyze`.
  - `test_a_second_pass_in_one_run_keeps_the_first_original` (`--run <id>` twice, the locale file edited in between).
  - `test_two_files_with_one_base_name_keep_separate_originals` (`a/en.json` and `b/en.json` as explicit arguments).
  - `test_run_from_a_subdirectory_finds_the_config_at_the_top_level`; `test_a_config_below_the_top_level_is_not_used` (exit 2; stderr names `<top>/.claude/i18n.config.json`); `test_outside_a_repository_the_working_directory_is_the_project`.
  - `test_file_arguments_are_relative_to_the_top_level` (run from `src/`, argument `src/i18n/en-US.json`: found; argument `i18n/en-US.json`: exit 1 with the resolved path and `relative to` the top level in the message); `test_a_diff_glob_expands_under_the_top_level`.
  - `test_a_file_argument_outside_the_repository_is_refused`, parametrized over `file` and `--diff` with `../x.json`, `/abs/x.json`, `~/x.json` and a symlink that leaves the tree: exit 2, stderr names the argument, no run is opened, no file changes.
  - `test_locales_dir_outside_the_repository_is_refused`.
  - `test_dedupe_plan_file_in_the_config_is_rejected`: exit 2; stderr contains `dedupe_plan_file`, `dedupe-plan.<run_id>.txt` and `Remove the key`; no run, no change.
  - `test_removed_and_abbreviated_flags_are_rejected`, over `--config x`, `--conf x`: exit 2, no run, no change.
  - `test_run_value_is_validated_before_anything_is_read`, over `latest`, `../x`, an absolute path, the empty string, an id with a trailing newline, an id in upper case: exit 2; nothing created under the root; locale files untouched.
  - `test_a_run_of_another_project_is_refused` (exit 2, both targets named).
  - `test_dry_run_opens_no_run_and_writes_nothing`.
  - `test_a_failed_invocation_opens_no_run` (the master file is not JSON).
- [ ] **Step 3: Run them; expect failures.**
- [ ] **Step 4: Implement.** Run `uv run scripts/gen_runfiles.py`. Write `i18n_files.py`. In `check-i18n.py`: delete `find_i18n_config`, `load_i18n_config`, `derive_paths_from_config`, `import tempfile` and `--config`; add `--run`. Order in the main block: parse; `vet_run_arg`; `project_root`; config or explicit files (each explicit value and each `--diff` item through `project_file`; a glob expands under the root); load the master; unless `--dry-run`, `get_run(…, skill="localization:analyze", script=__file__)` and print `Run: <run_id>`; then for each file `back_up(run, "analyze", root, path)` and `replace_file`. `rename_and_save_json` loses its prompt for the backup path; `-y` still governs replacing the locale file. A missing master or `--diff` file is reported with its resolved path and the words `paths are relative to <root>`. `I18nError` and `RunFilesError` print one line and exit 2. Raise the PEP 723 header to `requires-python = ">=3.9"`, add `from __future__ import annotations`, and rewrite the module docstring's "Configuration discovery" and examples to match. The no-config message is:

  ```text
  Error: no master file argument and no .claude/i18n.config.json at <root> (the repository top level). Create it there or pass the master file.
  ```

- [ ] **Step 5: Prose.** `analyze/SKILL.md` and `coverage/SKILL.md`: the config is read at the project's top level and nowhere else; the script may be run from any directory of the project; file arguments are relative to the top level; `--config` and "Optionally accepts an explicit path to the i18n config" go; handed `--run <id>`, pass `--run <id>`, otherwise the script opens a run and prints `Run: <run_id>`; originals are copied into that run's scratch and the first copy in a run is kept; "Python 3.8+" becomes "Python 3.9+". Replace each `$TMPDIR/old-<basename>` sentence.
- [ ] **Step 6: Structural tables.** `ARGUMENTS["localization/scripts/check-i18n.py"]` becomes `file` project-file, `--diff` project-file, `--run` run, `-y` value, `--dry-run` value. Remove `CODE["localization/scripts/check-i18n.py"]`.
- [ ] **Step 7: Run the done gate; commit** (`feat(localization): check-i18n keeps originals in the run and reads one config at the top level (#156)`).

### Task 5: localization: the dedupe plan is a run file; backfill and update-json

**Files:**
- Modify: `scripts/runfiles.py` (one row), every generated copy (`uv run scripts/gen_runfiles.py`), `tests/test_runfiles_table.py` (`EXPECTED`)
- Modify: `localization/scripts/find_duplicate_localizations.py`, `localization/skills/backfill/SKILL.md`, `localization/skills/update-json/SKILL.md`
- Test: `tests/test_localization_dedupe.py` (new), `tests/fixtures/localization/` (new golden plans), `tests/runfiles_structure.py`, `tests/test_runfiles_structure.py`

**Interfaces:**
- Consumes: everything Task 4 produces in `i18n_files.py`; `runfiles.write_text(run, key, text, *, force)`.
- Produces: the row `_row("dedupe-plan.yaml", "run", "index", "localization:backfill")` after `dedupe-plan.txt`; `LocalizationDeDuplicator.render_plan(output_format: str) -> str` in place of `save_plan`; `find_duplicate_localizations.py [--file FILE] [--run RUN_ID] [--force] [--skippolicy] [--reference] [--format {txt,yaml}]`, parser built with `allow_abbrev=False`.

- [ ] **Step 1: Record today's plans.** With the unchanged script and a fixture master locale holding two duplicate groups (one with a `common.*` keeper), write `tests/fixtures/localization/dedupe-plan.reference.txt`, `dedupe-plan.legacy.txt` and `dedupe-plan.reference.yaml` using today's `-o`. Review them by eye. They are the expected bytes below.
- [ ] **Step 2: Write the failing tests:**
  - `test_the_plan_is_a_run_file`, over reference, legacy and yaml: the file is `runfiles.sealed_path(run, "dedupe-plan.txt")` (or `.yaml`), its name carries the run id, its bytes equal the golden file, stdout names `Run: <run_id>` and the path, and nothing named `localization_dedup_plan*` exists in the project or the cwd. The manifest's `opened_by` is `localization:backfill`.
  - `test_a_second_plan_in_one_run_is_refused_without_force` (exit 2; the first plan's bytes are unchanged; stderr names the run and `--force`) and `test_force_replaces_the_plan`.
  - `test_removed_and_abbreviated_flags_are_rejected`, over `-o x`, `--output x`, `--out x`, `--config x`: exit 2; no run; nothing written.
  - `test_run_value_is_validated_before_anything_is_read` and `test_a_run_of_another_project_is_refused` (the Task 4 cases).
  - `test_file_argument_is_relative_to_the_top_level_and_kept_inside_it`; `test_dedupe_plan_file_in_the_config_is_rejected`; `test_run_from_a_subdirectory_finds_the_config_at_the_top_level`.
  - `tests/test_runfiles_table.py`: `EXPECTED` gains the row.
  - `tests/test_runfiles_structure.py::test_no_old_name_is_left_in_localization_prose`: over the seven `localization/skills/*/SKILL.md` (`assert len(files) == 7`), whitespace collapsed, none contains `/tmp/`, `$TMPDIR`, `old-<basename>`, `.bak`, `--config`, `--output`, `` `-o` ``, `dedupe_plan_file`, `localization_dedup_plan`, `walked up from`, `Walks up from` or `current directory`; `backfill/SKILL.md` contains `runfiles.py open --skill localization:backfill`, `dedupe-plan.<run_id>.txt` and `--run <run_id>`.
- [ ] **Step 3: Run them; expect failures.**
- [ ] **Step 4: Implement.** Add the row and regenerate the copies. In the script: delete the duplicated config functions, `--config` and `--output`; add `--run` and `--force`; `render_plan` returns the text `save_plan` wrote; the main function follows Task 4's order (parse, `vet_run_arg`, root, config or `--file` through `project_file`, build the plan, `get_run(…, skill="localization:backfill", script=__file__)`, `runfiles.write_text(run, key, text, force=args.force)`), then prints `Run: <run_id>` and `De-duplication plan saved to: <path>`. Header and docstring as in Task 4.
- [ ] **Step 5: Prose.**
  - `backfill/SKILL.md`: the skill opens a run first (`runfiles.py open --skill localization:backfill`, the house wording of `discover/skills/topology/SKILL.md`) and hands `--run <run_id>` to the dedupe script and to `analyze`, `update-json` and `coverage`. Step 1: the plan is `dedupe-plan.<run_id>.txt` in the run, at the path the script prints; the backup step copies the locale files into the directory `runfiles.py scratch --run <run_id> --skill localization:backfill` prints; the verify pass adds `--force`. Remove `dedupe_plan_file` from "Configuration" and say a config that still carries it is rejected. Remove the `-o` sentence. Fix the two stale `check_command` mentions to name the bundled analyzer.
  - `update-json/SKILL.md`: handed `--run <id>`, use it; otherwise `runfiles.py open --skill localization:update-json`. "Safe write" step 1 copies the current file into the directory `runfiles.py scratch --run <id> --skill localization:update-json` prints, under its path relative to the project root, unless a copy is already there. Note 2 becomes: one original per run, in the run's scratch.
- [ ] **Step 6: Structural tables.** `ARGUMENTS["localization/scripts/find_duplicate_localizations.py"]` becomes `--file` project-file, `--run` run, `--force` value, `--skippolicy` value, `--reference` value, `--format` value. Remove `CODE["localization/scripts/find_duplicate_localizations.py"]` and `PROSE["localization/skills/backfill/SKILL.md"]`. `CODE` and `PROSE` are now empty and no row is `generated` or `target-cwd`; leave the empty tables for Task 6.
- [ ] **Step 7: Run the done gate; commit** (`feat(localization): the dedupe plan is a run file; backfill and update-json work in a run (#156)`).

### Task 6: Structural closure, the whole-plugin test, documents

**Files:**
- Modify: `tests/runfiles_structure.py`, `tests/test_runfiles_structure.py`, `tests/test_runfiles_copies.py`
- Create: `tests/test_localization_run_files.py`
- Modify: `docs/ARCHITECTURE.md`, `docs/adr/0004-one-run-id-scheme-for-file-handling.md`, `README.md` (only if `rg -n "localization_dedup|--config|TMPDIR|dedupe_plan_file" README.md` finds something)

**Interfaces:**
- Produces in `tests/runfiles_structure.py`: `LANDING_3 = ("localization", "environment", "dependencies", "issues", "session")`; `CLASSES = ("value", "run", "target", "project-file")`; `CODE`, `PROSE`, `CONVERTED` and the "pending" paragraphs of the module docstring are deleted.

- [ ] **Step 1: Rewrite the closure tests** in `tests/test_runfiles_structure.py`:
  - `test_no_plugin_script_names_a_temp_directory_or_the_cwd`: `scan_code() == {}`. Replaces `test_pending_code_matches_the_tree`.
  - `test_no_skill_uses_the_retired_wording`: `scan_prose() == {}`. Replaces `test_pending_prose_matches_the_tree`.
  - `test_no_plugin_script_imports_tempfile_or_reads_the_cwd`: the existing AST walk over every plugin in `PLUGINS`. Replaces the `CONVERTED` form.
  - `test_every_plugin_is_accounted_for`: `set(LANDING_1 + LANDING_2 + LANDING_3) | {"test-ui"} == set(PLUGINS)`. Replaces `test_converted_plugins_hold_no_pending_entry`.
  - `test_classes_are_known` now rejects `generated` and `target-cwd`. Delete `test_target_cwd_is_only_for_a_dot_default` and `LATER_PLUGINS`.
  - In `tests/test_runfiles_copies.py`, `test_the_copies_are_the_seven_that_need_one`: `set(PLUGINS)` is the four landing 1 plugins, `test-api-fuzzing`, `dependencies` and `localization`.
  - `test_the_plugin_list_comes_from_the_marketplace` loses its `CONVERTED` assertion; the two old-name prose tests keep `LANDING_1` and `LANDING_2`.
- [ ] **Step 2: Show each closure test failing on a planted violation,** then remove the plant: `import tempfile` in a plugin script that carries no copy, such as `issues/scripts/gh-issues.py` (first and third tests); `out=$(mktemp)` in a `session` script (first); `` `--out` `` in any SKILL.md (second); a `("--x", "generated")` row (`test_classes_are_known`). Report the four failures.
- [ ] **Step 3: Write the whole-plugin test** `tests/test_localization_run_files.py`: in the Task 4 fixture repository, from the subdirectory `src/`, run in order `runfiles.py open --skill localization:backfill`; the dedupe script with `--run <id> --skippolicy --reference`; `check-i18n.py --run <id> -y`; the dedupe script again with `--force`; `check-i18n.py --run <id> -y` again. Assert: the run directory holds exactly the manifest, `plugin.localization.<id>.json`, `dedupe-plan.<id>.txt` and `work/analyze/`; every original under `work/analyze/` is the bytes from before the first pass; `git status --porcelain` in the project shows only modified locale files and nothing untracked; nothing was created in `src/`, and the redirected temp dir holds only the resolver's root. Then open a run in a second repository and assert both scripts refuse it in the first (exit 2).
- [ ] **Step 4: Documents.**
  - `docs/ARCHITECTURE.md` "Run files": the copy list already names seven plugins (Tasks 3 and 4); `localization` holds `dedupe-plan.<run_id>.txt` or `.yaml` and per-skill originals in scratch; `dependencies` opens a run only for the audit export; `environment` and `issues` resolve from git and carry no copy; `session` keeps private directories under its state home. Catalog row for `localization`: `backfill` opens the run its six skills share.
  - ADR 0004: a "Landing 3 addendum (2026-12-06)" in the form of the landing 2 addendum, listing the sixteen calls above as not yet confirmed by Eric, the five spec departures, and what changed beyond "Flags and arguments removed": `--run` and `--force` added to the localization scripts; the config and file arguments are top-level-relative (breaking); a config with `dedupe_plan_file` is rejected; `update-json` no longer leaves `<file>.bak` beside a locale file. Change rule 5's "Each plugin that generates files carries" only if it now misstates the seven copies.
  - Check each claim against the code (Definition of Done E); no private names or paths.
- [ ] **Step 5: Run the done gate; commit** (`test,docs: no pending file-handling entry remains; localization whole-plugin test; landing 3 documents (#156)`).
- [ ] **Step 6: Report to the controller:** the six gate results; the four planted failures; the follow-up for call 7 (one issue: `env_check.py`, `issues` and `test-ui` do not apply the main-checkout `.local/` fallback); anything a task changed that its file list did not name.

# Run Files Landing 2 Implementation Plan (#156): test-api-fuzzing

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Put `test-api-fuzzing` on the run-id file scheme: results always live in `<project root>/.local/cats/results/`, every new file carries the universal run id, results are found by `--run <id>|latest`, and no command takes a path to a generated file or reads the working directory.

**Architecture:** The plugin gets a generated copy of the resolver. `cats_tool.py run` opens a resolver run for its id and its private scratch (the token-bearing headers file); the database, the raw CATS report and the HTML report are project data in `.local/cats/results/`, named by table rows. One new module, `catslib/results.py`, owns the results directory: both name forms (new and legacy), run-argument vetting, lookup, the `latest.db` pointer and retention companions. Only `run` and `parse` open a run; `classify`, `query`, `report` and `prune` work from the project root and an id.

**Tech Stack:** Python 3.11+ (`cats_tool.py` is a PEP 723 script with `pyyaml`), `sqlite3`, the standard-library-only `runfiles.py` copy; pytest and unittest in the flat `tests/` directory; `uv run` for everything; ruff.

**Spec:** `docs/superpowers/specs/2026-12-06-run-files-design.md` (Inventory D and E rows for test-api-fuzzing, scheme sections 1 to 5, section 8, calls 6, 18 and 27, "What the implementation plan must sweep") and `docs/adr/0004-one-run-id-scheme-for-file-handling.md`. Executors read both with this plan. `docs/ARCHITECTURE.md` "Run files" describes the resolver as landed.

**Base and verification:** written against `f11c245` on branch `156-run-files-l2`, where the suite is `4369 passed, 3646 subtests passed` (331 s). Nothing in this plan was executed: every fail-before and pass-after result is for the implementer to observe and report. File and line references were read at `f11c245`.

**Recon (read at `f11c245`):**
- `scripts/runfiles.py` already has one fuzzing row: `cats-results.db`, home `project:cats/results`, kind `tool`, pairing `provenance`. `tests/test_runfiles_table.py::EXPECTED` pins the table, so a new row is a reviewed diff.
- `tests/test_runfiles_copies.py::test_no_plugin_script_declares_the_id_format_or_composes_a_run_path` scans every plugin in `gen_runfiles.PLUGINS` for the literal texts `[0-9]{8}T`, `T[0-9]{6}Z`, `%Y%m%dT%H%M%SZ`, `estack-` and a quoted `runs`. `catslib/runner.py::run_id_for` uses that `strftime` format, so the plugin joins `PLUGINS` in the task that deletes `run_id_for` (Task 2), not earlier. That line is the scan's only hit under `test-api-fuzzing/` today.
- Pending entries today (`tests/runfiles_structure.py`): `ARGUMENTS["test-api-fuzzing/scripts/cats_tool.py"]` has eight `generated` rows (`--results-dir`, `--report`, four `--db`, `--out`) and a second `--rules` (on `classify`) classed `project-file`; `CODE` has `cats_tool.py: 4` (`import tempfile`, two `Path.cwd()`, `tempfile.mkstemp`) and `catslib/runner.py: 2`; `PROSE` has `report/SKILL.md: {"--out": 2}`.
- `execute()` computes the run id and creates the results directory before `preflight`; it takes `now=` only to make the id deterministic (eight call sites in `tests/test_cats_runner.py`).
- `runfiles.plugin_of(script)` reads `<script's directory>/../.claude-plugin/plugin.json`, so a call from `catslib/runner.py` must pass the path of `cats_tool.py`, not its own `__file__`.
- `test-integration/scripts/chaos_plan.py::_not_ignored` is the house form of the "`.local/` is not ignored" note.
- The one reader outside the plugin, `test-api-workflows:init`, reads only the `spec` key of `.local/cats/config.yaml` (prose, `test-api-workflows/skills/init/SKILL.md`); that key stays. `tests/test_openapi_coupling.py` and `tests/test_env_check.py` pin nothing this landing changes.
- `CLAUDE.md` "Derived artifacts" does not mention `scripts/gen_runfiles.py`, which spec section 2 says it gains (a landing 1 leftover; Task 5 adds it).

## Global Constraints

- **No version moves.** No `version` in any `plugin.json` or `marketplace.json`.
- **The done gate passes at every task boundary** (six commands below). A task that cannot reach green as written stops and reports; it does not weaken a test, skip one, or edit a file its task does not name (a test that fails only because it pins an old name or flag is fixed in that test and reported).
- **The structural tables move with the code.** `tests/test_runfiles_structure.py` fails on a stale entry and on a new one. Each task states the `ARGUMENTS` rows and `CODE`/`PROSE` counts it must leave; confirm with the scan, do not guess.
- **No path to a generated file** enters through a flag, a positional, an environment variable or the working directory. What stays: `init --spec` and `init --rules` (the project's own tracked files, spec "Scope boundary"), kept inside the repository by `runfiles.project_file`.
- **The universal id format is never declared in the plugin.** Use `runfiles.is_run_id` and `runfiles.key_of`. The legacy form (`YYYYMMDDTHHMMSSZ`) is declared once, in `catslib/results.py`, written with `\d` and `re.ASCII`.
- **`latest` always means `latest.db`**, the pointer to the last complete, valid run. Never `runfiles.project_latest`, which returns the newest id and would pick an unfinished or contaminated run.
- **Only `run` and `parse` open a run.** Every `open_run` counts toward the resolver's five-runs-per-target retention, so `classify`, `query`, `report` and `prune` never open one.
- **Errors** keep this tool's convention: one plain message on stderr, exit 2 (`main()` catches the typed errors). Each names the run, the file and the remedy.
- **Test isolation** is the autouse `estack_tmp` fixture in `tests/conftest.py`; no test writes under the real temp dir and no CLI gains a path flag for tests. Compare paths resolved (macOS `/var` is a symlink): `Config.repo_root` is stored resolved.
- **Nothing is pushed before Task 5.** Plugins install from `main`; mid-landing states are consistent for the suite only.
- **Cite by content, not line number.** If text has moved, make the change under the named heading. If you cannot find it, stop and report.
- `ruff format --check .` also formats ` ```python ` blocks in Markdown, this plan's included. Wrap new skill prose to its neighbors' width.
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

1. **A `--run` value that is a path in disguise** (`../x`, an absolute path, the empty string, an id with a trailing newline, an id in upper case). Rejected before any path is built or anything is created. Task 2 (`parse`), Task 4 (`classify`, `query`, `report`).
2. **A config that still carries `results_dir`** (a string, an empty value, a non-string). Rejected with the fixed directory and the one-time move command; never ignored, never migrated silently. Task 1.
3. **A `latest.db` that is not a pointer to a run database of this directory:** missing, dangling, a regular file, link text `../x.db` or absolute, or a newer unfinished database sitting beside the one it names. And one that names a legacy database, the first thing a user hits after moving old results. Task 4.
4. **Old and new databases in one directory** when pruning: one chronological order, each form's own companions, another run's companions untouched, a look-alike name never a candidate. Task 2.
5. **A database under another run's name** (copied or renamed). Rejected naming both ids. Task 4.
6. **Where the command is run from:** a subdirectory, a linked worktree whose `.local/` is in the main checkout, a directory in no repository, a config left below the top level by the old cwd-based `init`. Task 3.
7. **Second and overlapping runs, and leftovers** (Definition of Done D). See the table below; Tasks 2 and 5.

### Second run, overlap, leftovers

| Step | Second run | Overlapping runs | From a failed run's leftovers |
|---|---|---|---|
| `init` | exits 0 and changes nothing; `--force` rewrites the config and never the rules file | last writer's config wins (a whole-file write) | a config with `results_dir` is rewritten by `--force` |
| `run` | a new id; nothing is overwritten; `latest.db` moves only to a complete, valid run | distinct ids (the resolver's exclusive `mkdir`), distinct files; `latest.db` is replaced atomically and the last finisher wins | a partial database and raw report stay under their run's names, are never `latest`, and are pruned with the runs beyond `keep_runs`; the headers file is removed in `finally`; a failed preflight opens no run |
| `parse --run <id>` | another new run and database; the source report is only read | independent | a raw report without a database (a `--skip-parse` or failed run) is the intended input |
| `classify` | idempotent for unchanged rules; `--dry-run` writes nothing | SQLite's own locking | not applicable |
| `report` | the same file, replaced in place (a rendering) | last writer wins, atomically | not applicable |
| `prune` | deletes nothing more | unchanged from today: with `keep_runs: 1` a finishing run can prune an older-started run that is still being written. Not fixed here; the controller files an issue | a database whose unlink failed keeps its companions |
| `gen_runfiles.py` | writes nothing | not applicable | `--check` names stale copies |

## Calls made (under the no-questions rule; each is for Eric to confirm or reverse)

1. **The flag is `--run <id>|latest`, not `--db`.** Spec section 3 says scripts take `--run`; the ADR says only that the `latest` keyword and a run id remain. One flag name everywhere.
2. **Two table rows are added:** `cats-report.html` (the rendering `report` writes once `--out` is gone) and `cats-report.raw` (the raw CATS report directory). See "Spec conflict".
3. **The raw CATS report stays in the results directory, not in run scratch.** It is gigabytes; the temp dir can be RAM-backed on Linux; `retain_raw_report: true` promises it survives; and pruning already ties it to its database through `keep_runs`. Scratch would make its lifetime the temp run's (five runs, 24 hours). `parse --report <dir>` becomes `parse --run <id>`, reading that run's raw report.
4. **`parse --run <id>` is a new run** (spec section 4: a rerun is a new run): a new id and a new database, as today. Writing into `<id>`'s own database would leave `latest.db` pointing at an unclassified file when `<id>` is the latest run.
5. **`classify --dry-run` opens the database read-only and writes nothing**, instead of copying a 1.4 GB file into the temp dir. `classify_db` computes its whole result before its write block, so no copy is needed and `tempfile` leaves the plugin.
6. **`classify --rules <file>` is replaced by `classify --dry-run --draft`,** which reads draft rules from standard input. The `fp` skill passed a scratch copy of the rules file at a path it chose: a caller-chosen path to a working file, which the spec's deviation list missed. Standard input is the form `dependencies/scripts/bump.py` already uses. `--draft` without `--dry-run` is refused.
7. **(Departs from the spec; see "Spec conflict".) The config is found by the resolver's rule, not by walking up from the cwd:** `.local/cats/config.yaml` at the git top level containing the cwd, else the main checkout's `.local/` (spec section 1). Spec, rules, hooks and `git_sha` resolve against the top level of the tree you are in, so a linked worktree fuzzes its own spec with the main checkout's machine-local config. Given up: a project in no repository must be run from its root, and a config below the top level (written by the old `init`) is no longer found.
8. **A leftover `results_dir` is rejected** (ADR 0004, Consequences) and nothing is moved for the user. The message gives the exact `mkdir -p … && mv …` command. `init --force` still works on such a config because it never loads the old one.
9. **Legacy databases stay fully usable:** `--run <legacy id>`, `latest.db` naming one, `report` (written under the legacy name `report-<id>.html`) and pruning in one order with new ones.
10. **The database's completion marker stays `run_meta.finished_at` plus `latest.db`.** SQLite writes the file in place; the spec keeps `latest.db` as the pointer to the last complete run.
11. **A database's `run_meta.run_id` must equal the id in its file name** (spec section 5, provenance: "the id in the name and the `run_id` in the content … agree"); the resolver cannot read SQLite, so `results.py` checks it.
12. **`init` no longer offers to edit `.gitignore`** (spec section 1: a skill never edits it). `init` and `run` print a note when the results directory is not ignored.

## Spec conflict

Two places where this plan departs from the spec's text.

**Table rows.** Spec section 1 says the stem table "is written complete in the first landing, so later landings add copies of the module, not rows." Landing 1 wrote only `cats-results.db` for this plugin (its plan's gap 5, with the pin test as the guard). Without a row there is no permitted path for the HTML report after `--out` is removed, so Task 2 edits the canonical module, regenerates all five copies and updates the pin.

**Config lookup.** Inventory D says the config readers "walk up to `.local/` … comply", so the spec asks for no change there. Task 3 replaces the walk-up with the resolver's `.local/` rule (call 7) for two reasons: the structural test forbids `Path.cwd()` in the plugin, so the lookup has to change anyway; and keeping the walk-up beside `runfiles.local_dir` would be two rules that disagree in a linked worktree (the walk-up resolves the spec, hooks and `git_sha` against the main checkout). User-visible effects: a config below the git top level is no longer found, and a project in no repository must be run from its root. If Eric prefers the walk-up, Task 3's `load()` becomes `find_config(runfiles.cli_target(None))` and the worktree test is dropped.

## File structure

| File | Responsibility after this landing |
|---|---|
| `test-api-fuzzing/scripts/runfiles.py` | generated copy of the resolver (new) |
| `test-api-fuzzing/scripts/catslib/results.py` | the results directory: name forms, run-argument vetting, lookup, `latest.db`, companions, report output (new) |
| `test-api-fuzzing/scripts/catslib/config.py` | config loading; `results_dir` is derived, not configured; no `find_config` |
| `test-api-fuzzing/scripts/catslib/runner.py` | the campaign; opens the run; retention through `results.py` |
| `test-api-fuzzing/scripts/catslib/classify.py`, `rules.py` | read-only dry run; draft rules from text |
| `test-api-fuzzing/scripts/cats_tool.py` | the CLI; no `tempfile`, no cwd read, no path flag for a generated file |
| `tests/test_cats_results.py`, `tests/test_cats_run_files.py` | unit tests of `results.py`; the whole-plugin test (both new) |

---

### Task 1: The results directory is fixed; `results_dir` is rejected

Transitional state: the directory is composed in `config.py` without the resolver (Task 2 replaces that one line). Names inside it, the run id and every lookup are unchanged.

**Files:**
- Modify: `test-api-fuzzing/scripts/catslib/config.py`, `test-api-fuzzing/scripts/cats_tool.py`
- Modify: `test-api-fuzzing/skills/init/SKILL.md`, `test-api-fuzzing/requirements.json`
- Test: `tests/test_cats_config.py`, `tests/test_cats_tool.py`, `tests/cats_fixtures.py`, `tests/runfiles_structure.py`

**Interfaces:**
- Produces: `Config.results_dir` is always `<repo_root>/.local/cats/results`; `render_init_config(*, spec: str, server: str, health_url: str, rules: str) -> str`; `REQUIRED = ("spec", "server", "false_positives", "identities")`.

- [ ] **Step 1: Write the failing tests** in `tests/test_cats_config.py`:
  - `test_results_dir_is_always_the_fixed_directory`: `make_config(self).results_dir == root / ".local" / "cats" / "results"` (compare resolved).
  - `test_results_dir_key_is_rejected_with_the_fixed_directory_and_the_move`: a config with `results_dir: test/results/cats` raises `ConfigError` whose message contains `'results_dir' is no longer a setting`, the fixed directory's absolute path, and `mkdir -p <fixed> && mv <root>/test/results/cats/* <fixed>/`; a second case with a space in the root's name asserts both paths are shell-quoted.
  - `test_results_dir_key_is_rejected_whatever_its_value`, over `results_dir:` (empty), `results_dir: 5`, `results_dir: [a]`: `ConfigError` containing `'results_dir' is no longer a setting` and no `mv`.
  - `test_init_template_has_no_results_dir_and_loads`: `"results_dir" not in render_init_config(...)`, and the rendered text loads with `load_config`.
  - In `tests/test_cats_tool.py::TestCmdInit`: `test_init_has_no_results_dir_flag` (`build_parser().parse_args(["init", "--results-dir", "x"])` exits 2); `test_writes_config_rules_and_results_dir` now asserts `<root>/.local/cats/results` is a directory and stdout has no `.gitignore` line.
- [ ] **Step 2: Run them; expect failures** (`KeyError`/`TypeError` on the removed parameter, no `ConfigError`).
- [ ] **Step 3: Implement.** In `load_config`, before `_reject_unknown`, raise for a `results_dir` key with this message (the second sentence only when the value is a non-empty string):

  ```python
  f"{path}: 'results_dir' is no longer a setting: results are always written to {fixed}. Delete that line."
  f" If {old} holds earlier results, move them once: mkdir -p {fixed} && mv {old}/* {fixed}/"
  ```

  Both paths in the command go through `shlex.quote` (users paste it). Remove `results_dir` from `TOP_LEVEL_KEYS` and `REQUIRED`; set `results_dir=repo_root / ".local" / "cats" / "results"`; store `repo_root` resolved. Drop `results_dir` from `render_init_config` and name the database `cats-results.<run_id>.db` in its `keep_runs` comment. In `cats_tool.py` remove `--results-dir`, `DEFAULT_RESULTS_DIR` and the "Add this line to your .gitignore" block; `cmd_init` creates `<repo_root>/.local/cats/results`.
- [ ] **Step 4: Sweep.** Remove `results_dir: results` from `tests/cats_fixtures.py::CONFIG`; run `rg -n "results_dir:|results-dir|DEFAULT_RESULTS_DIR" tests test-api-fuzzing` and fix every pin. In `init/SKILL.md` delete the `--results-dir` row and say results always go to `.local/cats/results/`. In `requirements.json` replace "results-dir" in the config entry's `why` with wording that names no such setting.
- [ ] **Step 5: Structural table.** Delete `("--results-dir", "generated")` from the `cats_tool.py` rows. `CODE` and `PROSE` are unchanged.
- [ ] **Step 6: Run the done gate; commit** (`feat(test-api-fuzzing): results always live in .local/cats/results; results_dir is rejected (#156)`).

### Task 2: The resolver in the plugin; the universal run id; both name forms

**Files:**
- Modify: `scripts/runfiles.py`, `scripts/gen_runfiles.py`, `scripts/verify-marketplace.sh`; regenerate the four existing copies
- Create: `test-api-fuzzing/scripts/runfiles.py` (generated), `test-api-fuzzing/scripts/catslib/results.py`, `tests/test_cats_results.py`
- Modify: `test-api-fuzzing/scripts/catslib/runner.py`, `catslib/config.py`, `cats_tool.py`
- Modify: `test-api-fuzzing/skills/run/SKILL.md`, `skills/report/SKILL.md` (opening, "Retention", "Re-parsing a retained report directory"), `skills/init/SKILL.md` (the hook-variable paragraph), `docs/ARCHITECTURE.md` ("Run files": the sentence listing the plugins that carry a copy, and "The table" sentence listing the provenance rows)
- Test: `tests/test_runfiles_table.py`, `tests/test_cats_runner.py`, `tests/test_cats_prune.py`, `tests/test_cats_tool.py`, `tests/runfiles_structure.py`

**Interfaces:**
- Consumes: `Config.results_dir`, `Config.repo_root` (Task 1); `runfiles.open_run`, `sealed_path`, `scratch`, `project_path`, `local_dir`, `is_run_id`, `key_of`.
- Produces, in `catslib/results.py`:

  ```python
  DB_KEY = "cats-results.db"
  RAW_KEY = "cats-report.raw"  # a directory
  REPORT_KEY = "cats-report.html"
  LATEST = "latest.db"


  class ResultsError(Exception): ...


  def results_dir(repo_root: Path) -> Path: ...  # runfiles.local_dir(repo_root, "cats/results")
  def is_legacy_id(value: object) -> bool: ...  # YYYYMMDDTHHMMSSZ in full, ASCII digits
  def check_run_arg(value: str | None) -> str: ...  # "latest" for None or "latest"; else the id; else ResultsError
  def db_path(repo_root: Path, run_id: str) -> Path: ...  # cats-results.<id>.db, or cats-results-<id>.db
  def raw_dir(repo_root: Path, run_id: str) -> Path: ...  # cats-report.<id>.raw, or report-<id>
  def run_id_of(name: str) -> str | None: ...  # the id of a database file name in either form
  def companions(directory: Path, run_id: str) -> list[Path]: ...  # that run's raw report and HTML report
  def point_latest(directory: Path, db: Path) -> None: ...  # atomic; the link text is db.name
  ```

  `execute()` loses `now`; `RunResult` is unchanged; `prune_run_dbs(results_dir, keep, *, protect=frozenset(), dry_run=False)` keeps its signature. `cats_tool.py parse --run <id>`.

- [ ] **Step 1: Rows and copies.** Add to the table, after `cats-results.db`, and to `EXPECTED` in `tests/test_runfiles_table.py`:

  ```python
  _row("cats-report.raw", "project:cats/results", "tool", "test-api-fuzzing:run", pairing="provenance")
  _row("cats-report.html", "project:cats/results", "rendering", "test-api-fuzzing:report", pairing="provenance")
  ```

  Add `"test-api-fuzzing"` to `PLUGINS` in `scripts/gen_runfiles.py`, run `uv run scripts/gen_runfiles.py`, and add `test-api-fuzzing/scripts/runfiles.py` to the `SCRIPTS` array in `scripts/verify-marketplace.sh`. If a table-wide test assumes every row is a file, stop and report.
- [ ] **Step 2: Write `tests/test_cats_results.py`** (all fail: no module):
  - `test_check_run_arg`: `None` and `"latest"` give `"latest"`; `runfiles.EXAMPLE_RUN_ID` and `"20260727T204514Z"` come back unchanged.
  - `test_run_value_is_validated_before_any_path_is_built`, parametrized over `"../x"`, an absolute path, `""`, the example id plus `"\n"`, the example id upper-cased, `"20260727T204514Z\n"`, `"٢٠٢٦0727T204514Z"`: `ResultsError`, with `runfiles.local_dir` and `runfiles.project_path` patched to fail if called.
  - `test_paths_in_both_forms`: `db_path(root, new) == results_dir(root) / f"cats-results.{new}.db"`, `db_path(root, legacy).name == "cats-results-20260727T204514Z.db"`, `raw_dir` gives `cats-report.<new>.raw` and `report-20260727T204514Z`.
  - `test_run_id_of`: both forms give their id; `latest.db`, `notes.db`, `cats-results.<id>.draft.db`, `cats-results.20261206T141503Z-XYZ123.db`, `chaos-plan.<id>.json` and `cats-results-20260727T204514Z-annotated.db` give `None`.
  - `test_companions_are_only_that_runs`: with raw and HTML files of two new ids and `report-<legacy>/`, `report-<legacy>.html`, `report-<legacy>-annotated/` present, each id gets exactly its own; the `-annotated` directory is nobody's.
  - `test_point_latest_replaces_a_link_a_dangling_link_and_a_regular_file`: afterwards `os.readlink(latest) == db.name` and the directory holds no other new entry; called twice, the second target wins.
- [ ] **Step 3: Implement `results.py`.** New-form paths come from `runfiles.project_path` and new-form names are recognized with `runfiles.key_of`; the legacy pattern lives here only. `point_latest` creates the link under a name unique to the database and `os.replace`s it onto `latest.db`.
- [ ] **Step 4: Write the failing runner and tool tests.**
  - `tests/cats_fixtures.py`: add `step_clock(case, start=datetime(2026, 7, 26, 22, 0, tzinfo=UTC), step=timedelta(minutes=1))`, which patches `runfiles._now` for the test (the seam `tests/test_runfiles_core.py` uses) so each `open_run` gets a later second. Ids in one second are ordered by their random suffix, so every test that asserts which run is newer or pruned uses it.
  - `tests/test_cats_runner.py`, `TestExecute` (drop every `now=`; delete `TestRunId` and `test_naive_now_is_rejected`):
    - `test_run_id_is_the_resolvers_and_names_every_file`: `runfiles.is_run_id(result.run_id)`; `result.db_path == c.results_dir / f"cats-results.{result.run_id}.db"`; `result.report_dir == c.results_dir / f"cats-report.{result.run_id}.raw"`; the database's `run_meta.run_id` is the id; `plugin.test-api-fuzzing.<id>.json` exists in the run directory under the test's temp dir.
    - `test_two_runs_in_one_second_get_different_ids_and_overwrite_nothing`: with `runfiles._now` fixed at one instant, two calls; the ids differ and the first database's bytes are unchanged.
    - `test_a_failed_preflight_opens_no_run_and_creates_no_results_directory`: after `PreflightError`, no `estack-*/runs/*` entry and no `.local/cats/results`.
    - `test_headers_file_lives_in_the_run_scratch_and_is_removed`: the fake `cats` records its `--headers=` value; the path is `<run directory>/work/run/cats-headers.yml` and no longer exists.
    - `TestHeadersFile`: the file is `<directory>/cats-headers.yml`, mode `0o600`; a second write into the same directory raises `FileExistsError` and leaves the first file's content; `test_write_failure_removes_the_partial_file` globs that name.
    - the existing pruning tests in `TestExecute` create their runs under `step_clock` and compare against the ids `execute` returned.
  - `tests/test_cats_prune.py`: keep every legacy-name test; add `test_new_and_legacy_databases_prune_in_one_chronological_order` (three legacy, three new, `keep=2`: the two newest new-form survive), `test_a_pruned_new_database_takes_its_raw_report_and_html_report_and_leaves_its_neighbors`, `test_latest_target_is_protected_in_either_form`, `test_look_alike_names_are_never_candidates` (the `None` names of `test_run_id_of`).
  - `tests/test_cats_tool.py`, new `TestCmdParse`: `test_parse_reads_the_named_runs_raw_report_into_a_new_run` (stdout `run_id:` is a new universal id different from the source, `db:` is `cats-results.<new id>.db`, `parsed from:` is the source directory, which is untouched); `test_parse_reads_a_legacy_report_directory` (`report-20260727T204514Z/`); `test_parse_rejects_latest_and_path_like_values`, parametrized as in Step 2 plus `"latest"`: exit 2, and nothing new under the results directory or the temp root; `test_parse_names_a_missing_raw_report` (exit 2; the message names the directory and says a run leaves one only with `retain_raw_report: true`, `--skip-parse`, or a failed parse); `test_parse_twice_makes_two_databases`.
- [ ] **Step 5: Implement.**
  - `config.py`: `results_dir=results.results_dir(repo_root)` (the Task 1 line goes).
  - `runner.py`: delete `run_id_for` and `_RUN_DB_RE`; `execute` runs `preflight` first, then `run = runfiles.open_run(config.repo_root, skill="test-api-fuzzing:run", script=<path of cats_tool.py>)`, takes `run_id = run.run_id`, `db_path = runfiles.sealed_path(run, results.DB_KEY)`, `report_dir = runfiles.sealed_path(run, results.RAW_KEY)`, creates the results directory, and writes the headers file into `runfiles.scratch(run, "run")`. `write_headers_file(directory, header, value, extra=None) -> Path` creates `directory / "cats-headers.yml"` exclusively with mode `0o600` through `os.open` and still removes a partial file; no `tempfile`. `prune_run_dbs` takes its candidates from `results.run_id_of`, orders them by id (a legacy id sorts before a new id of the same second), and removes `results.companions` of each database it deleted; `_update_latest_symlink` becomes `results.point_latest`. The hook variables keep their names: `CATS_RESULTS_DIR` is the fixed directory and `CATS_REPORT_DIR` the run's raw report directory.
  - `cats_tool.py`: `parse` takes `--run` (required) and nothing else. It vets the value with `results.check_run_arg`, refuses `latest`, requires `results.raw_dir(...)` to be a directory, then opens a run with skill `test-api-fuzzing:report`, parses into `runfiles.sealed_path(run, results.DB_KEY)` with `{"run_id": run.run_id}`, and prints `run_id:`, `db:`, `parsed from:` and the three counts. Add `ResultsError` and `runfiles.RunFilesError` to the errors `main()` turns into exit 2.
- [ ] **Step 6: Prose and docs.** `run/SKILL.md`: the run opens a resolver run for its id; the database is `.local/cats/results/cats-results.<run_id>.db`; "Retention" names the companions `cats-report.<run_id>.raw/` and `cats-report.<run_id>.html` and says databases from before this change (`cats-results-<YYYYMMDDTHHMMSSZ>.db`) are still pruned in the same order. `report/SKILL.md`: the opening path and "Retention" likewise; "Re-parsing a retained report directory" documents `parse --run <id>`, that it produces a new run and database, and keeps both caveats (the unfinished banner; `latest.db` is not moved) without telling the user to repoint the link. `init/SKILL.md`: the hook-variable paragraph says what the two directories now are. `docs/ARCHITECTURE.md`: add `test-api-fuzzing` to the plugins that carry a copy and the two new rows to the provenance sentence.
- [ ] **Step 7: Structural table.** In the `cats_tool.py` rows replace `("--report", "generated"), ("--db", "generated")` (the `parse` pair) with `("--run", "run")`. Delete `CODE["test-api-fuzzing/scripts/catslib/runner.py"]`. `cats_tool.py` stays `4`.
- [ ] **Step 8: Run the done gate; commit** (`feat(test-api-fuzzing): the resolver's run id and file names for run, parse and retention (#156)`).

### Task 3: The project root comes from git, never the working directory

**Files:**
- Modify: `test-api-fuzzing/scripts/cats_tool.py`, `test-api-fuzzing/scripts/catslib/config.py`
- Modify: `test-api-fuzzing/skills/init/SKILL.md`
- Test: `tests/test_cats_tool.py`, `tests/test_cats_config.py`, `tests/runfiles_structure.py`

**Interfaces:**
- Consumes: `runfiles.cli_target(None)`, `runfiles.local_dir`, `runfiles.project_file(target, value, *, label)`.
- Produces: `load_config(path: Path, repo_root: Path | None = None) -> Config` (default: the directory holding `.local/`, as today); `cats_tool.load()` unchanged in signature; `find_config` and `CONFIG_RELPATH` are deleted.

- [ ] **Step 1: Write the failing tests** (each builds a real repository with `tests/repobuilder.py::git_init`; `git worktree add` as in `tests/test_runfiles_lifecycle.py::test_dot_local_falls_back_to_the_main_checkout_in_a_linked_worktree`):
  - `TestCmdInit`: `test_init_from_a_subdirectory_writes_at_the_git_top_level` (config and rules file under the top level, nothing created under the subdirectory); `test_init_outside_a_repository_uses_the_working_directory`; `test_init_refuses_a_spec_or_rules_path_outside_the_repository`, parametrized over `--spec ../x.json`, `--spec /abs/x.json`, `--rules ../fp.yaml`, `--rules ~/fp.yaml`: exit 2, stderr names the flag, nothing is written; `test_init_notes_an_unignored_results_directory` (stderr contains `is not ignored by git` and `this tool never edits it`) and `test_init_is_silent_when_local_is_ignored`.
  - New `TestLoad`: `test_config_is_found_from_a_subdirectory`; `test_a_config_below_the_top_level_is_not_used` (exit 2; stderr names the top level and `/test-api-fuzzing:init`); `test_a_linked_worktree_uses_the_main_checkouts_config_and_its_own_tree` (`config.config_path` is under the main checkout, `config.repo_root` is the worktree, `config.spec` is the worktree's file, `config.results_dir` is the main checkout's `.local/cats/results`); `test_no_config_names_the_project_root`.
  - `tests/test_cats_config.py`: `test_repo_root_argument_wins_over_the_config_location`; delete the `find_config` tests.
  - `TestCmdRun`: `test_run_notes_an_unignored_results_directory` (the same note on stderr after the summary).
- [ ] **Step 2: Run them; expect failures.**
- [ ] **Step 3: Implement.** `load()`: `root = runfiles.cli_target(None)`; the config is `runfiles.local_dir(root, "cats") / "config.yaml"`; when it is not a file, exit 2 with `No .local/cats/config.yaml for <root>. Run /test-api-fuzzing:init to create one.`; else `load_config(path, repo_root=root)`. `cmd_init` uses the same root and config path, passes `--spec` (when given) and `--rules` through `runfiles.project_file` before writing anything, and discovers the spec under the root. Add `_not_ignored(path: Path) -> bool` (the `chaos_plan.py` form) and print, from `init` and from `run`, on stderr:

  ```python
  f"note: {directory} is not ignored by git, so results show as untracked files; "
  "add `.local/` to .gitignore if that is not wanted (this tool never edits it)"
  ```

- [ ] **Step 4: Prose.** `init/SKILL.md`: `init` may be run from any directory of the repository and writes at its top level; replace section "3. Offer to update .gitignore" with a section that relays the note when `init` printed it and says the skill does not edit `.gitignore`; renumber "Verify with doctor" if needed.
- [ ] **Step 5: Structural table.** `CODE["test-api-fuzzing/scripts/cats_tool.py"]` becomes `2`.
- [ ] **Step 6: Run the done gate; commit** (`feat(test-api-fuzzing): init and config lookup use the git top level, not the cwd (#156)`).

### Task 4: Results are found by run id; no scratch copy and no scratch rules file

**Files:**
- Modify: `test-api-fuzzing/scripts/cats_tool.py`, `catslib/results.py`, `catslib/classify.py`, `catslib/rules.py`
- Modify: `test-api-fuzzing/skills/report/SKILL.md`, `skills/analyze/SKILL.md`, `skills/fp/SKILL.md`, `skills/api-fuzz/SKILL.md`, `skills/run/SKILL.md` (the `--db latest` mention), `test-api-fuzzing/agents/cats-run.md`
- Test: `tests/test_cats_results.py`, `tests/test_cats_tool.py`, `tests/test_cats_classify.py`, `tests/test_cats_rules.py`, `tests/test_cats_report.py`, `tests/runfiles_structure.py`

**Interfaces:**
- Consumes: Task 2's `results.py`; `runfiles.write_project_text_for(target, key, run_id, text)`.
- Produces:

  ```python
  # catslib/results.py
  def resolve(repo_root: Path, value: str | None) -> tuple[str, Path]: ...  # (run id, database); ResultsError otherwise
  def write_report(repo_root: Path, run_id: str, html: str) -> Path: ...  # cats-report.<id>.html, or report-<id>.html


  # catslib/classify.py
  def classify_db(db_path: Path, rules: list[Rule], *, allow_5xx: bool, dry_run: bool = False) -> ClassifyResult: ...


  # catslib/rules.py
  def load_rules(path: Path, *, draft: str | None = None) -> list[Rule]: ...  # draft: YAML text, a list of rule mappings
  ```

  CLI: `classify [--run <id>|latest] [--dry-run [--draft]]`, `query [--run …] [--sql SQL] [--json]`, `report [--run …] [--open]`. `resolve_db` is deleted; `open_results_db(path)` is unchanged.

- [ ] **Step 1: Write the failing tests.**
  - `tests/test_cats_results.py`:
    - `test_latest_is_the_pointer_not_the_newest_id`: with `latest.db` naming an older database and a newer one beside it, `resolve(root, None)` returns the older id and path.
    - `test_latest_naming_a_legacy_database_resolves`.
    - `test_a_bad_latest_pointer_is_refused`, parametrized over: missing; dangling; a regular file; link text `../elsewhere.db`; an absolute link text; link text `notes.db`. Each raises `ResultsError` naming `latest.db` and the remedy (`cats_tool.py run`, or `--run <id>`); none returns a path.
    - `test_an_id_resolves_in_either_form_and_a_missing_database_is_named`.
    - `test_a_database_under_another_runs_name_is_refused`: copy run A's database to run B's name; `resolve(root, B)` raises naming both ids. A file that is not SQLite, or has no `run_meta`, passes `resolve` (the command's own check reports it, as today).
    - `test_write_report_names_and_replaces`: new id gives `cats-report.<id>.html`, legacy gives `report-<id>.html`; a second call replaces the content.
  - `tests/test_cats_tool.py`: replace `TestResolveDb` with CLI tests; `make_db(case, config, run_id=runfiles.EXAMPLE_RUN_ID)` writes `cats-results.<run_id>.db` with that `run_meta.run_id`.
    A test that handed `--db <path>` a bad file (`TestQueryCleanErrors`, `TestTypedErrorsReachExit2`) now places that file at `results.db_path(root, <id>)` and passes `--run <id>`; its assertion on the clean exit-2 message is unchanged.
    - `test_run_value_is_vetted_by_every_reader`, parametrized over `classify`, `query`, `report` and the path-like values of Task 2: exit 2.
    - `test_removed_flags_are_gone`, over `classify --db x`, `query --db x`, `report --db x`, `report --out x`, `classify --rules x`: argparse exit 2.
    - `TestClassifyDryRun`: `test_dry_run_writes_nothing` (the database's bytes are unchanged and the test's temp dir gains no entry; SQLite's own `-wal`/`-shm` sidecars beside a read-only WAL database are not asserted on); `test_dry_run_on_a_database_without_classified_at_adds_no_column`; `test_draft_rules_come_from_stdin_and_touch_neither_database_nor_rules_file` (stdin is a one-rule YAML list; "By rule" shows its id); `test_draft_without_dry_run_exits_2` (message `--draft needs --dry-run`); `test_a_bad_draft_names_stdin` (a duplicate id and a malformed list: exit 2, message contains `<stdin>`); `test_an_empty_draft_exits_2`. The summary line is `(dry run: <db> was opened read-only; nothing was written)`.
    - `TestCmdReport`: `test_report_is_written_beside_its_database_and_printed` (`report: <results dir>/cats-report.<id>.html`); `test_report_of_a_legacy_database_keeps_the_legacy_name`; `test_report_twice_replaces_the_file`.
  - `tests/test_cats_classify.py`: `test_dry_run_leaves_the_database_byte_identical_and_reports_the_same_result_as_a_real_pass`. `tests/test_cats_rules.py`: `test_draft_rules_append_after_the_files_rules` (order and `order_index`), `test_a_draft_id_that_duplicates_a_file_rule_is_rejected`, `test_a_draft_that_is_not_a_list_is_rejected`.
- [ ] **Step 2: Run them; expect failures.**
- [ ] **Step 3: Implement.**
  - `results.resolve`: vet with `check_run_arg` first. For `latest`, read the link text of `latest.db` (it must be a symlink whose text is a bare name with `run_id_of(text)` not `None`, naming a regular file in the directory). For an id, the file from `db_path` must be a regular file and not a symlink. Then compare `run_meta.run_id` with the id, read-only, raising `ResultsError(f"{path.name} is named for run {run_id} but its run_meta carries run_id {found!r}; it was copied or renamed; name the run that wrote it")`; an unreadable database is left to the caller.
  - `write_report`: `runfiles.write_project_text_for(repo_root, REPORT_KEY, run_id, html)` for a new id; the legacy name written in the results directory for a legacy id.
  - `classify_db(dry_run=True)` connects with the `file:…?mode=ro` URI form `open_results_db` uses, treats a missing `classified_at` column as a first pass without altering the table, and skips the write block.
  - `load_rules(draft=…)` validates draft entries with the same code as file entries, labeled `<stdin>: rule #N`, sharing the duplicate-id set.
  - `cats_tool.py`: the three commands call `results.resolve(config.repo_root, args.run)`; `classify --draft` reads `sys.stdin`; `report` writes through `results.write_report`; remove `import tempfile`, `shutil` and the copy.
- [ ] **Step 4: Prose.** Replace every `--db latest` with `--run latest` (or omit it where the text says it is the default) in `report`, `analyze`, `fp`, `run` and the agent. `report/SKILL.md`: "Resolving the database" describes `--run <id>|latest`, where the ids are (the `run_id:` line of a run, or the file names in `.local/cats/results/`), and that an id from before this change still works; "Generating the HTML report" has no `--out` and names the output file. `fp/SKILL.md`: steps 2 to 6 of the add-a-rule workflow lose the scratch file. Step 2 becomes "pipe the draft rule, as a one-item YAML list, to `classify --dry-run --draft`" with the command; the "delete the scratch file" sentences go; the paragraph on `classify --rules PATH` is rewritten for `--draft`. `analyze/SKILL.md`: the sentence about "an explicit `--db <file>`" becomes "an explicit `--run <id>`". `api-fuzz/SKILL.md`: "against the latest database" becomes "against the latest run". `agents/cats-run.md`: "do not add `--db`" becomes "do not add `--run`".
- [ ] **Step 5: Structural table.** The `cats_tool.py` rows end as: `--spec` project-file, `--server`, `--health-url`, `--rules` project-file, `--non-interactive`, `--force` (init); the eight `run` flags; `--run` run (parse); `--run` run, `--draft`, `--dry-run` (classify); `--run` run, `--sql`, `--json` (query); `--run` run, `--open` (report); `--keep`, `--dry-run` (prune); everything not marked is `value`. Delete `CODE["test-api-fuzzing/scripts/cats_tool.py"]` and `PROSE["test-api-fuzzing/skills/report/SKILL.md"]`.
- [ ] **Step 6: Run the done gate; commit** (`feat(test-api-fuzzing): classify, query and report find results by run id; dry runs write nothing (#156)`).

### Task 5: Structural closure, the whole-plugin test, documents

**Files:**
- Create: `tests/test_cats_run_files.py`
- Modify: `tests/runfiles_structure.py`, `tests/test_runfiles_structure.py`
- Modify: `docs/ARCHITECTURE.md`, `README.md`, `CLAUDE.md`, `docs/adr/0004-one-run-id-scheme-for-file-handling.md`

**Interfaces:**
- Consumes: everything above. Produces: `LANDING_2 = ("test-api-fuzzing",)` and `CONVERTED = LANDING_1 + LANDING_2` in `tests/runfiles_structure.py`.

- [ ] **Step 1: Extend the structural tests** (they pass at once if Tasks 1 to 4 are complete; a failure is a leftover to fix in its file):
  - `test_landing_1_plugins_hold_no_pending_entry` becomes `test_converted_plugins_hold_no_pending_entry` over `CONVERTED`; `LATER_PLUGINS` loses `test-api-fuzzing`.
  - `test_no_landing_1_script_imports_tempfile_or_reads_the_cwd` becomes `test_no_converted_script_imports_tempfile_or_reads_the_cwd` over `CONVERTED`.
  - `test_no_old_name_is_left_in_prose` keeps its landing 1 file list and its `len(files) == 28`. Add `test_no_old_name_is_left_in_fuzzing_prose` over the six `test-api-fuzzing` `SKILL.md` files and `agents/cats-run.md` (assert seven files), banning `--db`, `--results-dir`, `results_dir`, `test/results/cats`, `--report`, `report-<run_id>`, `cats-results-<run_id>`, `scratch file`, `scratch rules`, `throwaway copy` and `temporary file` (whitespace collapsed, as the landing 1 test does).
- [ ] **Step 2: Write `tests/test_cats_run_files.py`** (reuse `_LiveServer`, `_with_fake_cats` and `_FAKE_CATS_RUN` from `tests/test_cats_runner.py`). One test, `test_the_whole_plugin_works_from_a_subdirectory_with_only_run_ids`, in a real git repository with `.local/` ignored and the cwd in a subdirectory:
  1. `init --spec openapi.json --non-interactive`; set the token command, the server and `retain_raw_report: true` in the config.
  2. `run`: capture `run_id` (call it A).
  3. `report`, then `report` again: one `cats-report.<A>.html`.
  4. `classify --dry-run --draft` with one rule on stdin: the database's SHA-256 is unchanged.
  5. `query --run <A> --json --sql "SELECT run_id FROM run_meta"` returns A.
  6. `run` again (B): B differs from A; A's database is byte-identical; `latest.db` names B's.
  7. `parse --run <A>` (C): a third database whose `run_meta.run_id` is C; `latest.db` still names B's.
  8. `prune --dry-run` deletes nothing.
  9. Copy A's database to the name of an unused id: `query --run <that id>` exits 2 and stderr names both ids.

  Assert at the end: every path created inside the repository is under `.local/cats/` or is the rules file; the subdirectory is empty; `git status --porcelain` shows only the rules file (the fixture commits the spec and `.gitignore`); under the test's temp dir the only new top-level entry is `estack-<uid>`, and no `cats-headers.yml` is left anywhere under it.
- [ ] **Step 3: Documents.**
  - `docs/ARCHITECTURE.md`: the `test-api-fuzzing` catalog rows (`run` outputs `.local/cats/results/cats-results.<run_id>.db` and the `latest.db` pointer; `report` outputs `cats-report.<run_id>.html`; `fp` no longer needs a scratch file); in "Run files", the `project:<area>` row's lifetime says the resolver never prunes it and fuzzing results keep `keep_runs`; one sentence that `test-api-fuzzing:run` and `parse` open a run for the id and scratch only, and that `latest` there is `latest.db`. The dependency graph's labels do not change; do not re-render it.
  - `README.md`, the test-api-fuzzing section: results live in `.local/cats/results/` and are found by run id.
  - `CLAUDE.md`, "Derived artifacts": add the resolver item (edit `scripts/runfiles.py` only; `uv run scripts/gen_runfiles.py`; commit the copies; a plugin that gains the resolver joins `PLUGINS` there and the `SCRIPTS` array in `verify-marketplace.sh`).
  - ADR 0004: append-only. Add a section "Landing 2 addendum (2026-12-06)" at the end, headed "Calls made by the planning agent under the no-questions rule; not yet confirmed by Eric", listing calls 1 to 12 of this plan in one line each and the flags that left this plugin beyond the ADR's list (`--db` became `--run <id>|latest`; `parse --report` became `parse --run <id>`; `classify --rules` became `--draft` on standard input). Do not edit any existing line of the ADR; the controller rewrites the addendum once Eric has confirmed or reversed each call.
  - Check each sentence you write against the code (Definition of Done E).
- [ ] **Step 4: Run the done gate; commit** (`test,docs: close landing 2's pending list; whole-plugin run-files test; fuzzing documents (#156)`).
- [ ] **Step 5 (controller, not the implementer):** after the whole-branch review and before `main` is pushed, post the agentbus notice tagged `breaking` and `area:config`: `.local/cats/config.yaml` files with `results_dir` are rejected; results move once to `.local/cats/results/` (the error prints the command); `--db`, `--out`, `--results-dir`, `parse --report` and `classify --rules` are gone; a config below the git top level is no longer found and a project in no repository must be run from its root. File the follow-up issue for the `keep_runs: 1` overlap in the table above.

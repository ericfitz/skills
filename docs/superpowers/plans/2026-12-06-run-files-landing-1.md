# Run Files Landing 1 Implementation Plan (#156)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Land the run-id file scheme for the one handoff chain that must move together: a shared resolver (`scripts/runfiles.py`, copied into four plugins), a structural test with a pending list, and the conversion of `discover`, `test-integration`, `report` and `test-api-workflows` so that every generated file is found by run id, no skill or script takes a path to a generated file, and one check (same `run_id`) pairs files.

**Architecture:** One canonical, standard-library-only module holds the run layout, the id format, the table of permitted files, the atomic writer and the reader that enforces pairing; a generator writes byte-identical copies into the four plugins and a pytest fails on drift. Skills get a run with `runfiles.py open` or `--run <id>`; scripts take `--run <id>` and read target, ref and scan root from the run's manifest. The conversion is expand, convert, contract: schemas and name recognition accept the new form first; each later task converts one producer with its fixtures, tests and prose; an old content field or pairing check is deleted in the task that converts its last reader.

**Tech Stack:** Python 3.11+ standard library only in `runfiles.py` (`argparse`, `json`, `os`, `secrets`, `subprocess` for `git`, `tempfile`); pytest and unittest in the flat `tests/` directory; `uv run` for everything; ruff.

**Spec:** `docs/superpowers/specs/2026-12-06-run-files-design.md` and `docs/adr/0004-one-run-id-scheme-for-file-handling.md` (accepted and frozen; executors read both with this plan). Section numbers below ("spec 3") are the spec's "The scheme" answers.

**Base and verification:** written against `57ec1bb` on branch `156-run-files`, where the suite is `3754 passed, 1 skipped, 3578 subtests passed` (232 s). Nothing in this plan was executed: every fail-before and pass-after result is for the implementer to observe and report. File and line references were read at `57ec1bb`.

**Recon results the spec left to this plan (re-checked after #151 and #153):**
- `test-api-workflows`: `arazzo_lint.py` takes `--arazzo --openapi --report --out` (`:340-343`); `find_specs.py root` defaults to `.` (`:164`) and reads the plugin's own `references/spectral/openapi.spectral.yaml` through `__file__` (`:46`), which is a plugin file and stays. `arazzo/SKILL.md` hands `report:project` paths in its optional run-report step (`:176-180`) and tells the agent to pass `--out FILE` "in the run's scratch or output directory" (`:119-120`).
- `report`: kinds are still recognized by file name (`runreport/inputs.py:341-360`), the input SHA-256 is still computed (`:339,:381`) and printed (`runreport/frame.py:82`); `project_report.py` flags are unchanged (`:66-73`). #151 changed layout and system rendering only.
- No `tests/conftest.py` exists. Tests start scripts with `subprocess.run([sys.executable, SCRIPT, ...])` and also call `main(argv)` in process.
- Strict readers: `exposure`, `resilience`, `chaos-plan` and `summaries` schemas set `additionalProperties: false`; the other twelve do not. `chaoslib/inputs.py` rejects unknown keys only in the environment profile (`:410,:421,:434`). `tests/test_resilience_contract.py::test_example_digest_is_the_synthesis_examples` pins the resilience example's digest to the bytes of `synthesis.example.json`.
- Only one consumer builds a path beside another producer's file: `exposure.py` `_require_scan_ref` reads `<run_dir>/depscan.json` (`:144`). The others build beside their own input (`exposure.py link`, `enrich`; `idmap.py --write`; `chaos_plan.py` `resilience_path.parent / DEFAULT_NAME`).
- `validate.py` is run by thirteen discover skills (the six discovery skills, `synthesize`, `dependency-report`, `personas`, `journeys`, `access-matrix`, `exposure`, `resilience`); `stack`, `topology`, `docs` and the four `test-integration` contract skills run no validator.
- `exposure.py resolve(args, build, version)` takes its graph builder as a parameter; tests pass a recorded graph. `syft` and `graphify` are never run by the suite.
- `scripts/gen_codex_manifests.py` reads only `plugin.json` and each skill's `disable-model-invocation`, so an `argument-hint` change needs no regeneration.

## Global Constraints

- **No version moves.** No `version` in any `plugin.json` or `marketplace.json`, and no `contract_version`. `run_id` is an optional schema property.
- **The migration rule (every task states its transitional state against it):**
  1. *Expand first.* Tasks 2 to 5 add the resolver, its copies, and readers that accept both old and new names and content. Nothing a skill does changes.
  2. *A task converts a producer whole:* the script writes only through the resolver and loses its output flags; the fixtures and tests of everything that reads its file change; the prose of every skill that runs it changes. Find the skills with `rg` across all four plugins, not by plugin directory.
  3. *A consumer script converted in a later task keeps its path argument until then.* The skill prose that runs it passes the path printed by `runfiles.py path [path] --run <id> <key>`, never a composed one. A task that renames a file therefore also edits every `SKILL.md` that names the old file, in any of the four plugins, and the wording tests that pin it: each such task has a **Bridged consumers** line, and its first step is `rg -l '<old name>' --glob SKILL.md discover test-integration report test-api-workflows` to confirm the line is complete (a skill the `rg` finds and the line omits is added and reported).
  4. *Contract last.* An old content field or check is deleted in the task that converts its last reader, never earlier, and a guard is never left switched off between tasks: `_require_scan_ref` goes in Task 11, depscan's `run_dir` and `scan_root` in Task 12, `inputs.synthesis_sha256` in Task 13, the old `validate.py <contract> <file>` form in Task 12.
- **The five exit checks pass at every task boundary.** A task that cannot reach green as written stops and reports; it does not weaken a test, skip one, or edit a file its task does not name (a fixture that fails only because it lacks `run_id` is fixed in that fixture and reported).
- **Nothing is pushed before Task 17.** Plugins install from `main`; mid-landing states are consistent for the suite, not for an installed plugin.
- **No path to a generated file** enters through a flag, a positional, an environment variable or the cwd. `TMPDIR` is the platform's temp dir and is the only way the root moves. There is no `ESTACK_*` variable and no `--root` on the resolver.
- **Test isolation has one mechanism:** the autouse fixture `estack_tmp` in `tests/conftest.py` (Task 2) sets `tempfile.tempdir` and `TMPDIR` to a per-test directory, so in-process calls and subprocesses both resolve the root under it. `runfiles.default_root()` calls `tempfile.gettempdir()` on every call and caches nothing. No test writes under the real temp dir; no CLI gains a path flag for tests. The fixture applies under pytest only, which is the done gate's runner.
- **Which copy of `runfiles` loads in the test process is unspecified:** 159 lines in `tests/` insert a plugin's `scripts` directory into `sys.path`, the copies are byte-identical, and the first import wins. So no function derives the plugin from the module's own location. A plugin script passes `script=__file__`; only `main()`, when the module is run as a script, uses its own `__file__`.
- **Errors:** every resolver failure is one JSON object `{"error": ...}` on stderr and exit 2, naming the run, the file and the remedy (usually "start a new run").
- **Cite by content, not line number.** If text has moved, make the change under the named heading or step. If you cannot find it, stop and report.
- **Wrap widths are tested** (`tests/test_report_skills.py::test_skill_prose_lines_fit_their_wrap_width`: 120 columns in `chaos-plan/SKILL.md`, 92 in `integration-test-plan/SKILL.md` and `dependency-model/SKILL.md`). Wrap new prose to its neighbors' width.
- The profile skills (`stack`, `topology`) must not name `synthesize`, `dependency-model` or any of the six discovery skills (`tests/test_dependency_model_coupling.py::test_profile_skills_are_not_modified_to_know_about_this_plugin`).
- `ruff format --check .` also formats ` ```python ` blocks in Markdown (line length 120), this plan's included.
- Skills never record a credential value; discovery skills stay read-only toward the target.
- `uv run` everything; `rg` with an explicit path; American English. Stage only the files a task names; never `git add -A`; no pull request, merge or push. One commit per task, conventional message, ending with the attribution lines your dispatch gives you.
- Run the tasks in order, one at a time, in one working tree.

### Done gate (run all five after each task; show the result)

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run scripts/gen_codex_manifests.py --check
bash scripts/verify-marketplace.sh
```

## Review Focus

Input classes the spec implies and names no test for. Each has its test in the owning task.

1. **A `--run` value that is a path in disguise** (`../x`, an absolute path, empty, trailing newline, upper case) and the same for a file key and a `--profile` name. Rejected before the filesystem is touched. Task 2 (the spec's named test), Task 3 (profile names).
2. **A file of another run placed under this run's name** (copied in, id in the name rewritten, content untouched), and a file with no `run_id` at all. Every consumer rejects both, naming both ids. Task 2 for the reader; Tasks 10 to 16 once per consumer; Task 17 for the whole chain.
3. **A run that is not this resolver's:** manifest missing, unparseable, another `layout`, or disagreeing with its directory name. `latest` passes over it; named, it is an error with a remedy; pruning never deletes a parseable foreign layout. Task 3.
4. **A run another session is still writing:** a draft of a needed file, a draft of the skill's own file, a sealed file appearing between two `latest` calls. Task 3.
5. **A root that is not ours:** a symlink, a file, another user's directory, a directory inside the target. Task 2.
6. **A pending entry that no longer violates,** and a new argument nobody classified. Both fail the structural test, or the list never shrinks. Task 1.
7. **A second run of every stateful step** (Definition of Done D): `open` twice, the generator twice, a script twice in one run with and without `--force`, `publish` twice, a snapshot extracted by two runs of one commit, and a start from a failed run's leftovers (a stale draft, a truncated contract). Tasks 2, 3, 4, 6.

## Spec gaps (calls made under Eric's no-questions rule; none changes a spec decision)

1. **A file is named on the command line by its key, `<stem>.<ext>`** (`synthesis.json`, `exposure.html`), not by its stem. Four stems have two extensions in one run (`exposure`, `resilience`, `journeys`, `chaos-plan`), so a bare stem is ambiguous. The spec leaves the exact CLI to the builder.
2. **`path` reads, `draft` claims.** The spec gives `path` both jobs. Rule 3 above needs a way to print a sealed file's path without claiming anything, so `path` prints a sealed file's path (exit 2 when it is not sealed) and a new verb `draft` creates the draft exclusively and prints it.
3. **Who seals what** is a column of the table (`cli`, `script`, or a validator's name). `runfiles.py seal` refuses a row that a validator seals and names the script to run, which is how "has passed its producer's validator where one exists" is enforced rather than trusted.
4. **`arazzo_lint.py --report` after #153** is a saved `vacuum lint --format json` report, a generated file handed from the agent to a script. It becomes the run file `arazzo.vacuum.json` (tool format, sealed with the CLI); the script reads it when it is sealed in the run and runs vacuum otherwise. Findings are `arazzo.lint.json`.
5. **Fuzzing and localization rows.** The spec wants the table complete in landing 1 but inventories those plugins only at verdict level. Landing 1 writes the two rows the spec names (`dedupe-plan.txt`, `cats-results.db`); Task 2 pins the row set in a test, so a row that landing 2 or 3 adds or changes is a reviewed diff, not a silent one.
6. **`depscan.py --ref` is removed.** The ref belongs to the run (`runfiles.py open --ref`), and a snapshot must be named by a manifest to be retained. `depscan.py <path>` without `--run` still prints a working-tree scan to stdout and writes nothing.
7. **Without `git`, the target is the directory given** and `.local/` is looked up there. `git` becomes an optional requirement of `test-integration`, `report` and `test-api-workflows` (it is already required by `discover`).
8. **The CLAUDE.md "Derived artifacts" edit the spec calls for** is its own step and commit in Task 4, marked as needing Eric's approval when the task is dispatched: project instructions are his file, and a plan is not his consent.

## Decisions this plan makes (flag to the reviewer)

- **Task order differs from the spec's in one place:** `docs`, `personas`, `journeys` and `access-matrix` (Task 9) come before `exposure` (Task 11), because `exposure.py resolve` reads the journeys contract.
- **The hand-off currency changes once, for every skill, in Task 7.** A caller handing `--run <id>` to a callee that expects a directory is broken in either order, so all 24 skills that create, hand or receive a run change together. Task 6 changes only how a run is created; file names change slice by slice afterwards with no caller edits.
- **Fixtures keep their names.** Tests build a run by installing fixture documents through `tests/runfiles_fixtures.py::install`, which stamps the run's id, instead of renaming 48 fixture files.
- **All examples carry one id,** `20261206T141503Z-3fa9c1`, so pairing tests can use them as one run.
- **The pipeline test grows with the slices** (created in Task 6, one stage per task, the second-run pass in Task 17), so each task's "another run's file is rejected" test runs against the real chain.
- **`chaos_plan.py generate --profile <name>`** reads `.local/chaos/profiles/<name>.json` and writes the run file `profile.json` from it when the run has none; when the agent merged the user's answers it writes `profile.json` itself and passes no `--profile`.
- **`validate.py <contract> --run <id> [<key>]`** validates the draft and seals it, or re-validates a sealed file in place (the fix-and-validate loop). The key defaults to `<contract>.json` and is required for `discovery`.

## Spec item mapping

| Spec | Item | Task |
|---|---|---|
| 1 | location, layout, id, manifest, table | 2 |
| 2 | resolver CLI, `--run` validation, copies, identity test | 2, 4 |
| 3 | finding a run, `latest`, flags, external inputs | 3, 6, 7, then per slice |
| 3 | chaos plan as project data, profiles by name | 13 |
| 3 | published documents | 3, 10 (`dependencies.md`), 14 (`journeys.md`) |
| 4 | reruns, retention, freeze, leftovers | 2, 3 |
| 5 | pairing; removal of digest, scan-ref and target/ref checks | 10, 11, 12, 13 |
| 5 | displayed input hashes become run ids | 12, 15 |
| 6 | `--ref` runs, shared snapshot | 3, 6 |
| 7 | `run_id` in sixteen schemas; `synthesis_sha256` removed | 5, 13 |
| 8 | rollout order, gate at every boundary | all |
| sweep | structural test and pending list | 1, 17 |
| sweep | pipeline test | 6 to 15, 17 |
| sweep | #155 leftovers (digest in `TestCli.setUp`; wrap of rewritten lines) | 13, 8 |
| sweep | ARCHITECTURE.md, `running-discovery.md`, README | 4, then each slice that changes a row |

---

### Task 1: Structural test with today's pending list

*Judgment: classifying 137 arguments by hand.*

**Files:**
- Create: `tests/runfiles_structure.py` (the tables and the detectors), `tests/test_runfiles_structure.py`

**Interfaces:**
- Produces, in `tests/runfiles_structure.py`: `PLUGINS` (the eleven plugin directories, read from `.claude-plugin/marketplace.json`); `LANDING_1 = ("discover", "test-integration", "report", "test-api-workflows")`; `ARGUMENTS: dict[str, list[tuple[str, str]]]` (script path to its `add_argument` calls in source order, each the first string literal and a class); `CODE: dict[str, int]`; `PROSE: dict[str, dict[str, int]]`; `found_arguments(path) -> list[str]`, `found_code(path) -> int`, `found_prose(path) -> dict[str, int]`.
- Classes: `value` (not a path), `run` (`--run`), `target` (the tree to analyze), `project-file` (the project's own tracked file: exactly the spec's scope-boundary list), `generated` (names a file or directory a skill or script generated: a contract, index, report, work, run or output directory), `target-cwd` (a `target` whose default is the literal `"."`). `generated` and `target-cwd` are the pending violations; there is no separate list to forget.
- Detection is exact, not heuristic. Arguments: every `ast.Call` whose function is an attribute named `add_argument`; a first argument that is not a string literal fails the test. Code: occurrences of `tempfile`, `mktemp`, `gettempdir`, `getcwd`, `Path.cwd` in `*.py` and `*.sh` under the plugin directories, excluding files named `runfiles.py`. Prose: occurrences of `mktemp`, `--out`, `scratchpad`, `beside the`, `current directory` in every tracked `SKILL.md`, case-insensitive on collapsed whitespace.

| Test | Arrange | Assert |
|---|---|---|
| `test_every_argument_is_classified` | walk the eleven plugins | per file, found names equal the table's names in order; a new, removed or renamed argument fails naming it |
| `test_classes_are_known` | the table | every class is one of the six |
| `test_pending_code_matches_the_tree` | scan | counts equal `CODE` exactly, both directions (a stale entry fails) |
| `test_pending_prose_matches_the_tree` | scan | counts equal `PROSE` exactly, both directions |
| `test_detectors_on_synthetic_sources` | files in `tmp_path`: a subparser argument, a non-literal name, `Path.cwd()`, wrapped prose "beside\nthe" | each detector reports what was planted |
| `test_the_resolver_is_exempt_by_name_only` | a file named `runfiles.py` and one named `myrunfiles.py` with `tempfile` | only the second is counted |

- [ ] Write the detectors and their synthetic-source tests; run them (pass).
- [ ] Seed `ARGUMENTS`, `CODE` and `PROSE` from the detectors' output with a throwaway script, then set each argument's class by reading its help text. Expected at `57ec1bb`, from `rg` line counts: 137 `add_argument` calls; code hits in 18 files (`cats_tool.py` 4, `check-i18n.py` 3, `refresh_gh_projects.py` 3, `depscanlib/run.py` 3, and fourteen others, four of them `session` shell scripts); prose hits in 20 `SKILL.md` files. Report the totals per class and per plugin.
- [ ] Run the four tree tests (pass), then change one class to `generated` for an argument that does not exist and confirm the failure names it.
- [ ] Done gate. Commit `test: structural test for file handling with today's pending list (#156)`.

**Transitional state:** nothing changes for skills. From here on, a task that removes a violation removes its entry in the same commit, and a task that adds an argument classifies it.

---

### Task 2: The resolver: root, run id, table, read and write

*Judgment.*

**Files:**
- Create: `scripts/runfiles.py`, `tests/conftest.py`, `tests/runfiles_fixtures.py`, `tests/test_runfiles_core.py`, `tests/test_runfiles_run_arg.py`, `tests/test_runfiles_table.py`
- Modify: `pyproject.toml` (`known-first-party` gains `runfiles`; pytest `pythonpath` and `[tool.ty.environment] extra-paths` gain `scripts`)

**Interfaces (produces; Task 3 adds the lifecycle functions to the same module):**

```python
LAYOUT = 1
EXAMPLE_RUN_ID = "20261206T141503Z-3fa9c1"


class RunFilesError(Exception): ...


class Row(NamedTuple):
    key: str  # "<stem>.<ext>", the name without the run id
    home: str  # "run", "project:<area>" or "published:<relative path>"
    kind: str  # "contract", "index", "rendering" or "tool"
    pairing: str  # "run" or "provenance"
    owner: str  # "plugin:skill", or "plugin" for a file any of its skills may write
    schema: str | None  # schema name in the owner plugin's contracts directory
    derived_from: tuple[str, ...]
    sealed_by: str  # "cli", "script" or a validator's file name


class Run(NamedTuple):
    run_id: str
    directory: Path
    target: Path
    ref: dict | None
    scan_root: Path
    root: Path


TABLE: dict[str, Row]


def default_root() -> Path: ...
def is_run_id(value: object) -> bool: ...
def key_of(file_name: str) -> tuple[str, str | None]: ...
def resolve_target(path: str | None, cwd: Path) -> Path: ...
def plugin_of(script: str | os.PathLike | None) -> str | None: ...
def open_run(target, *, skill: str, ref: str | None = None, script=None, root: Path | None = None) -> Run: ...
def load_run(run_id: str, *, script=None, root: Path | None = None) -> Run: ...
def sealed_path(run: Run, key: str) -> Path: ...
def claim_draft(run: Run, key: str) -> Path: ...
def seal(run: Run, key: str, *, validated_by: str | None = None) -> Path: ...
def read_json(run: Run, key: str) -> dict: ...
def read_text(run: Run, key: str) -> str: ...
def write_json(run: Run, key: str, document: dict, *, force: bool = False) -> Path: ...
def write_text(run: Run, key: str, text: str, *, force: bool = False) -> Path: ...
def scratch(run: Run, skill: str) -> Path: ...
def schema_path(run: Run, key: str) -> Path | None: ...
def main(argv: list[str] | None = None) -> int: ...
```

CLI verbs in this task: `open <target> [--ref <ref>] --skill <plugin:skill>`, `path <target> --run <id> <key>`, `draft <target> --run <id> <key>`, `seal <target> --run <id> <key>`, `scratch <target> --run <id> --skill <plugin:skill>`. `open` prints one JSON object: `run_id`, `directory`, `target`, `ref`, `scan_root`. `<target>` is optional everywhere and defaults to the git top level containing the cwd.

Behavior the signatures do not show: `plugin_of` reads `<script's directory>/../.claude-plugin/plugin.json` and returns `None` when there is none (the canonical module at the repo root); `open_run` and `load_run` write `plugin.<plugin>.<run_id>.json` (the plugin's `references/contracts` directory) the first time a plugin touches a run; `read_json` reads only the resolver's path and raises unless content `run_id` equals the run's; `write_json` sets `run_id`, writes to a temporary name in the run directory and renames; `key_of("synthesis.20261206T141503Z-3fa9c1.json")` is `("synthesis.json", "20261206T141503Z-3fa9c1")` and `key_of("synthesis.json")` is `("synthesis.json", None)`.

**The table (exact; `tests/test_runfiles_table.py` pins it):**

| Key | Home | Kind | Pairing | Owner | Schema | Derived from | Sealed by |
|---|---|---|---|---|---|---|---|
| `depscan.json` | run | index | run | `discover` | | | script |
| `syft.json` | run | tool | run | `discover:package` | | | cli |
| `stack.json`, `topology.json` | run | contract | run | `discover:<stem>` | same as stem | | cli |
| `ids.json` | run | index | run | `discover` | | `topology.json` | script |
| `service.json`, `package.json`, `config.json`, `security.json`, `platform.json`, `network.json` | run | contract | run | `discover:<stem>` | `discovery` | `depscan.json`, `ids.json` | `validate.py` |
| `synthesis.json` | run | contract | run | `discover:synthesize` | `synthesis` | the six envelopes, `topology.json`, `ids.json`, `depscan.json` | `validate.py` |
| `docs.json` | run | contract | run | `discover:docs` | `docs` | | script |
| `personas.json`, `journeys.json`, `access-matrix.json` | run | contract | run | `discover:<stem>` | same as stem | | `validate.py` |
| `exposure.resolution.json` | run | index | run | `discover:exposure` | | `synthesis.json` | script |
| `graph.calls.json` | run | tool | run | `discover:exposure` | | | script |
| `exposure.json` | run | contract | run | `discover:exposure` | `exposure` | `exposure.resolution.json` | script |
| `exposure.review.json` | run | index | run | `discover:exposure` | | | cli |
| `synthesis.exposure.json` | run | index | run | `discover:exposure` | | `synthesis.json`, `exposure.json` | script |
| `resilience.json` | run | contract | run | `discover:resilience` | `resilience` | `synthesis.json`, `synthesis.exposure.json`, `depscan.json` | `resilience_check.py` |
| `conventions.json`, `critique.json`, `state.json` | run | contract | run | `test-integration:<stem>` | same as stem | | cli |
| `scenarios.json` | run | contract | run | `test-integration:integration-test-plan` | `scenario` | | cli |
| `profile.json` | run | index | run | `test-integration:chaos-plan` | | | cli |
| `summaries.json` | run | rendering | run | `report:project` | `summaries` | | `project_report.py` |
| `arazzo.vacuum.json` | run | tool | run | `test-api-workflows:arazzo` | | | cli |
| `arazzo.lint.json` | run | index | run | `test-api-workflows:arazzo` | | | script |
| `exposure.html`, `resilience.html` | run | rendering | run | `discover:<stem>` | | | script |
| `run-report.html` | run | rendering | run | `report:project` | | | script |
| `dependencies.md` | run, published `docs/dependencies.md` | rendering | run; the published copy provenance | `discover:dependency-report` | | | cli |
| `journeys.md` | run, published `docs/journeys.md` | rendering | run; the published copy provenance | `test-integration:integration-test-plan` | | | cli |
| `dedupe-plan.txt` | run | index | run | `localization:backfill` | | | script |
| `chaos-plan.json` | project `chaos` | contract | provenance | `test-integration:chaos-plan` | `chaos-plan` | `resilience.json`, `synthesis.json`, `exposure.json`, `profile.json` | script |
| `chaos-plan.html` | project `chaos` | rendering | provenance | `test-integration:chaos-plan` | | | script |
| `cats-results.db` | project `cats/results` | tool | provenance | `test-api-fuzzing:run` | | | script |

`run.<run_id>.json` and `plugin.<plugin>.<run_id>.json` are written by the resolver and are not rows.

| Test (`tests/test_runfiles_core.py` unless named) | Arrange | Assert |
|---|---|---|
| `test_run_id_has_the_format_and_sorts_in_start_order` | two opens, the clock advanced | both match `^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}$`; sorted names are start order |
| `test_open_creates_the_root_0700_and_a_manifest` | `open_run` | root mode `0o700`; manifest keys are exactly `layout`, `run_id`, `target`, `ref`, `started_at`, `opened_by`; `target` is resolved and absolute |
| `test_open_draws_again_on_a_collision` | `secrets.token_hex` returns one value twice, then another | two directories; no error |
| `test_root_is_refused` (parametrized) | root is a symlink, a file, owned by another uid (patched `os.stat`), inside the target | `RunFilesError` naming the root and why; nothing created |
| `test_default_root_is_read_on_every_call` | set `tempfile.tempdir` twice | two roots |
| `test_nothing_but_tmpdir_moves_the_root` | `ESTACK_ROOT`, `ESTACK_TMP` set; CLI given `--root` | variables ignored; `--root` is exit 2 |
| `test_default_target_is_the_git_top_level` | cwd in a subdirectory of a repo, then in no repo, then `git` absent from `PATH` | top level; the cwd; the cwd |
| `test_a_path_exists_only_for_a_table_row` | key `notes.json`, `../synthesis.json`, `synthesis` | exit 2 naming the permitted keys; nothing created |
| `test_draft_claim_is_exclusive` | `claim_draft` twice | second raises naming the run and "start a new run"; one file |
| `test_seal_checks_parse_and_this_runs_id` (parametrized) | draft is `{`, has no `run_id`, has another run's id, is valid | three errors naming the file; the valid one is renamed and the draft is gone |
| `test_cli_seal_refuses_a_validator_row` | `seal` on `synthesis.json` | exit 2 naming `validate.py` |
| `test_a_rendering_is_replaced_in_place` | write `run-report.html` twice | second succeeds without `--force` |
| `test_write_json_stamps_the_id_and_leaves_no_temporary_file` | `write_json`; then `os.replace` patched to fail | content `run_id` is the run's; on failure the old file is intact and the directory holds no stray file |
| `test_second_write_needs_force` | `write_json` twice | second raises; with `force=True` it replaces |
| `test_read_rejects_another_runs_file` | run B's `synthesis.json` copied to run A under A's name | `RunFilesError` naming both ids |
| `test_read_rejects_a_file_without_run_id` | sealed name, no `run_id` | error naming the file |
| `test_a_tool_file_is_paired_by_name_alone` | `syft.json` with no `run_id` | `read_json` returns it |
| `test_plugin_record_is_written_once_per_plugin` | `load_run(script=<a file under a fake plugin tree>)` twice; then `script=None` | one `plugin.<name>.<id>.json` naming the contracts directory; none for `None` |
| `test_cli_errors_are_one_json_object_exit_2` | subprocess, a bad key | stderr parses as `{"error": ...}`; exit 2 |
| `tests/test_runfiles_run_arg.py::test_run_value_is_validated_before_any_path_is_built` (parametrized: `../x`, an absolute path, `""`, an id plus `\n`, an id in upper case) | subprocess per verb that takes `--run`, `TMPDIR` at an empty directory | exit 2; the directory is still empty; an in-process twin with `os.scandir`, `os.stat`, `os.mkdir` and `open` patched to raise still exits 2 |
| `tests/test_runfiles_table.py::test_the_table_is_exactly_the_plans` | the table above as data | row set and every column equal |
| `tests/test_runfiles_table.py::test_derived_from_names_only_rows` | the table | every name is a key; no cycle |

- [ ] Write `tests/conftest.py` (`estack_tmp`) and `tests/runfiles_fixtures.py` (`new_run(target, *, skill="discover:synthesize", ref=None) -> Run`; `install(run, key, source: dict | Path) -> Path`, which writes a sealed file with the run's id; `foreign(run, other, key) -> Path`, which copies `other`'s file into `run` under `run`'s name). Run the whole suite to confirm the fixture changes no result.
- [ ] Write the failing tests; run them (fail: no module).
- [ ] Implement to the signatures; run the three files (pass).
- [ ] State (D), reported in the commit body: `open` twice gives two runs; a failed `open` leaves at most an empty directory that Task 3's pruning removes; a draft whose writer died blocks that key in that run only.
- [ ] Done gate. Commit `feat(runfiles): resolver core: root, run id, file table, paired read and atomic write (#156)`.

**Transitional state:** the module exists at the repo root and nothing imports it.

---

### Task 3: The resolver: joining, `latest`, freeze, retention, snapshots, project data, publishing

*Judgment.*

**Files:**
- Modify: `scripts/runfiles.py`
- Create: `tests/test_runfiles_lifecycle.py`

**Interfaces (produces):**

```python
def join_run(target, run: str, *, ref=None, need=(), lacks: str | None = None, script=None, root=None) -> Run: ...
def snapshot_dir(run: Run) -> Path: ...
def local_dir(target: Path, area: str) -> Path: ...
def project_path(target: Path, key: str, run_id: str) -> Path: ...
def project_latest(target: Path, key: str) -> str: ...
def read_project_json(target: Path, key: str, run: str) -> dict: ...
def write_project_json(run: Run, key: str, document: dict, *, force: bool = False) -> Path: ...
def write_project_text(run: Run, key: str, text: str, *, force: bool = False) -> Path: ...
def publish(run: Run, key: str) -> Path | None: ...
def profile_path(target: Path, name: str) -> Path: ...
def prune(root: Path, target: Path, *, now: float | None = None) -> list[str]: ...
```

CLI verbs added: `join <target> --run <id|latest> [--ref <ref>] [--need <key>]... [--lacks <key>]` (prints what `open` prints), `publish <target> --run <id> <key>`. `open_run` gains ref resolution (`git rev-parse`; an unknown ref is exit 2) and calls `prune` after creating the run. `Run.scan_root` is the target, or `snapshot_dir(run)` for a `--ref` run; the resolver names the snapshot directory and Task 6's `depscan` fills it. `write_json` and `write_text` gain the freeze rule: a write to a key is refused when a sealed file whose row is derived from it exists, naming those files, unless the writer's own row is a rendering.

| Test | Arrange | Assert |
|---|---|---|
| `test_join_by_id_checks_target_and_ref` | a run for target A at commit c1; join with target B, then with `--ref` at c2 | exit 2 naming the run's target and ref |
| `test_latest_takes_the_newest_run_that_holds_every_need_and_lacks_its_own` (parametrized) | newest run lacks a need; holds a draft of a need; holds a sealed own file; holds a draft of the own file; is for another target; is for another commit | each time the older complete run is chosen |
| `test_latest_with_none_exits_2_naming_what_is_missing` | no run qualifies | error names the keys |
| `test_a_rendering_owner_is_not_filtered_by_lacks` | `--lacks run-report.html` on a run that holds it | that run is chosen |
| `test_latest_passes_over_a_run_that_is_not_ours` (parametrized) | manifest missing, `{`, `layout: 2`, `run_id` differing from the directory | passed over; the next run is chosen |
| `test_naming_a_foreign_layout_is_an_error_with_a_remedy` | `--run <id>` of the `layout: 2` run | exit 2 saying to update the plugin or start a new run |
| `test_a_sealed_file_appearing_between_two_calls_is_seen` | `latest` twice, sealing the need in between | none, then the run |
| `test_script_write_is_refused_once_a_derived_contract_exists` | `resilience.json` sealed; `write_json(run, "depscan.json", ..., force=True)` | error names `resilience.json`; the file is unchanged |
| `test_renderings_freeze_nothing` | `exposure.html` exists; rewrite `exposure.json` with `force` | succeeds |
| `test_open_keeps_the_five_newest_runs_of_its_target` | seven old runs of A, three of B; open for A | A keeps five and the new one; B keeps three |
| `test_nothing_modified_in_the_last_24_hours_is_pruned` | seven runs, all recent | none deleted |
| `test_a_directory_without_a_manifest_is_pruned_and_a_foreign_layout_never` | one of each, both old | first deleted; second kept |
| `test_a_prune_failure_never_fails_open` | `shutil.rmtree` patched to raise | `open` succeeds; the JSON lists what was not deleted |
| `test_a_snapshot_lives_while_a_manifest_names_its_commit` | two `--ref` runs of one commit, one pruned, then both | the directory survives the first prune and goes with the second |
| `test_open_with_ref_records_name_and_commit` / `test_an_unknown_ref_exits_2` | a repo with a branch | manifest `ref` is `{name, commit}`; exit 2 naming the ref |
| `test_latest_with_ref_matches_on_the_commit` | a run for `main` at c1; `main` moves to c2 | no run qualifies |
| `test_project_data_is_under_dot_local_of_the_top_level` | target is a subdirectory of a repo | `<top>/.local/chaos/chaos-plan.<id>.json` |
| `test_dot_local_falls_back_to_the_main_checkout_in_a_linked_worktree` | `git worktree add`; `.local/` only in the main checkout | the main checkout's directory; with neither, created at the top level |
| `test_project_latest_is_the_newest_id_in_the_directory` | three plans | the newest id; an empty directory is exit 2 |
| `test_a_project_file_must_agree_with_its_name` | content `run_id` differs from the id in the name | error naming both |
| `test_project_data_is_never_pruned` | old plans; `open` | all remain |
| `test_publish_copies_the_run_file_to_its_fixed_path` | `dependencies.md` sealed | `docs/dependencies.md` equals it |
| `test_publish_leaves_a_document_alone_when_only_the_id_differs` | publish from run A, then the same body from run B | bytes and mtime unchanged; returns `None` |
| `test_a_ref_run_never_publishes` | a `--ref` run | returns `None`; no file |
| `test_a_profile_name_is_never_a_path` (parametrized: `../x`, `/abs`, `A`, `""`, `a/b`) | `profile_path` | error before any path is built |
| `test_two_opens_of_one_target_do_not_interact` | two runs, same key written in each | two files, each with its own id |

- [ ] Write the failing tests; run (fail).
- [ ] Implement; run `tests/test_runfiles_*.py` (pass).
- [ ] State (D): pruning starts from another prune's leftovers (a half-deleted run has no manifest and is old, so the next `open` removes it); two `open`s pruning at once each tolerate the other's deletions (covered by `test_a_prune_failure_never_fails_open`).
- [ ] Done gate. Commit `feat(runfiles): joining, latest, freeze rule, retention, snapshots, project data and publishing (#156)`.

**Transitional state:** as after Task 2.

---

### Task 4: Generator, the four copies, the identity test, derived artifacts

*Mechanical.*

**Files:**
- Create: `scripts/gen_runfiles.py`, `discover/scripts/runfiles.py`, `test-integration/scripts/runfiles.py`, `report/scripts/runfiles.py`, `test-api-workflows/scripts/runfiles.py` (generated), `tests/test_runfiles_copies.py`
- Modify: `scripts/verify-marketplace.sh` (the "Bundled scripts: presence" list gains the four copies), `test-integration/requirements.json`, `report/requirements.json`, `test-api-workflows/requirements.json` (`git`, optional, in the form the `discover` entry uses), `docs/ARCHITECTURE.md` (a new `## Run files` section: the three homes, the root layout, the manifest and plugin record fields, the table, how a skill gets a run; and a "Keeping this current" line for the generator)
- Modify, gated: `CLAUDE.md` ("Derived artifacts": after editing `scripts/runfiles.py`, run `uv run scripts/gen_runfiles.py` and commit the copies). **Needs Eric's approval when this task is dispatched; without it, skip this step and report it open.**

**Interfaces:**
- Produces: `uv run scripts/gen_runfiles.py [--check] [--repo DIR]`, with `PLUGINS = ("discover", "test-integration", "report", "test-api-workflows")`. `--check` writes nothing and exits 1 naming each copy that is missing or differs. Landings 2 and 3 extend `PLUGINS`.

| Test | Arrange | Assert |
|---|---|---|
| `test_every_copy_is_byte_identical` | the four copies | bytes equal the canonical module's |
| `test_check_names_a_stale_and_a_missing_copy` | a repo tree in `tmp_path` via `--repo`, one copy edited, one deleted | exit 1; both named; nothing written |
| `test_generating_twice_changes_nothing` | generate, record mtimes, generate | no file rewritten |
| `test_a_copy_learns_its_plugin_from_the_manifest_above_scripts` | subprocess `<plugin>/scripts/runfiles.py open` for each of the four | the run holds `plugin.<that plugin>.<id>.json` naming that plugin's contracts directory |
| `test_the_module_imports_only_the_standard_library` | AST of the canonical module | every import is in `sys.stdlib_module_names` |
| `test_no_plugin_script_declares_the_id_format_or_composes_a_run_path` | every `*.py` under the four plugins except `runfiles.py` | none contains the id pattern, `estack-`, or a `"runs"` path segment |

- [ ] Write the failing tests; run (fail).
- [ ] Write the generator, generate, run the tests (pass). Run `uv run scripts/gen_runfiles.py --check` (exit 0).
- [ ] Confirm the structural test passes unchanged: files named `runfiles.py` are exempt, and `gen_runfiles.py` is outside the plugin directories.
- [ ] Make the listed edits. The Mermaid graph does not change in this task (no re-render).
- [ ] Done gate. Commit `feat(runfiles): generator, four plugin copies and the identity test (#156)`; the `CLAUDE.md` step, when approved, is its own commit `docs: derived-artifacts step for the runfiles generator (#156)`.

**Transitional state:** every plugin holds the resolver; no script imports it.

---

### Task 5: Contracts and name recognition accept `run_id`

*Mechanical.*

**Files:**
- Modify: the sixteen schemas (discover `stack`, `docs`, `topology`, `personas`, `journeys`, `access-matrix`, `discovery`, `synthesis`, `exposure`, `resilience`; test-integration `conventions`, `critique`, `state`, `scenario`, `chaos-plan`; report `summaries`), every example of those schemas, `discover/references/contracts/examples/resilience.example.json` (also its `inputs.synthesis_sha256`, refreshed for the changed bytes of `synthesis.example.json`), `report/scripts/runreport/inputs.py` (kind recognition)
- Test: `tests/test_runfiles_contracts.py` (new); the existing test module for `runreport/inputs.py` (`rg -l 'load_bundle' tests`)

**Interfaces:**
- Consumes: `runfiles.key_of`, `runfiles.EXAMPLE_RUN_ID` (the report plugin's copy; pure functions, no run is opened).
- Produces: optional top-level `"run_id": {"type": "string"}` in sixteen schemas; `runreport/inputs.py` recognizes a file's kind from `key_of(name)[0]`, so `synthesis.json` and `synthesis.<id>.json` are the same kind.

| Test | Arrange | Assert |
|---|---|---|
| `test_sixteen_schemas_declare_an_optional_run_id` | the schemas | property present, type string, not in `required` |
| `test_no_other_schema_gains_it` | every other schema in the three contracts directories | no top-level `run_id` |
| `test_every_example_carries_the_one_example_id` | the examples | `run_id == EXAMPLE_RUN_ID` |
| `test_a_document_without_run_id_still_validates` | each example with `run_id` removed | valid |
| `test_kind_is_recognized_with_a_run_id_in_the_name` (parametrized over the kinds `inputs.py` knows, plus `journeys.<id>.md`) | a fixture copied under the id-bearing name | same kind as under the bare name |
| `test_a_malformed_id_in_a_name_is_not_stripped` | `synthesis.2026.json` | not recognized as a synthesis |

- [ ] Write the failing tests; run (fail).
- [ ] Make the edits; run the new tests and `tests/test_resilience_contract.py` (pass).
- [ ] Done gate (the suite shows which other tests pin example bytes; fix the pinned value, not the test's intent, and report each). Commit `feat(contracts): optional run_id in sixteen schemas; the run report recognizes id-bearing names (#156)`.

**Transitional state:** no producer writes `run_id` yet; every reader accepts a document with or without it and a file under either name.

---

### Task 6: `depscan` works in a run; snapshots are shared per commit; skills create a run with `open`

*Judgment.*

**Files:**
- Modify: `discover/scripts/depscan.py`, `discover/scripts/depscanlib/run.py`, `discover/scripts/depscanlib/report.py`, `discover/scripts/exposure.py` (`_require_scan_ref` lookup only)
- Modify: every Markdown file that names `depscan.py`: the six discovery skills, `synthesize`, `exposure`, `resilience`, `dependency-report` (`SKILL.md` each); `discover/references/running-discovery.md` ("Commands" and the paragraph after it), `categories.md`, `dynamic-loading-signatures.md`, `resilience-signatures.md`, `handling-signatures.md`; `docs/ARCHITECTURE.md`
- Test: `tests/test_depscan_cli.py`, `tests/test_depscan_run.py`, `tests/test_exposure_resolve.py` (the `run_dir` fixture and the scan-ref tests), the skill-wording tests that pin `--write` (`rg -l -e '--write' tests`); create `tests/pipeline_fixtures.py`, `tests/test_runfiles_pipeline.py`

**Interfaces:**
- Consumes: `runfiles.load_run`, `write_json`, `snapshot_dir`.
- Produces: `depscan.py --run <id> [--indent N]` writes the run's `depscan.json` and prints its path; `depscan.py [path]` prints a working-tree scan and writes nothing (default: the git top level). `--write` and `--ref` are removed. `depscanlib.run.prepare(run: runfiles.Run) -> Prepared(scan_root: Path, refused: tuple)`; `tmp_base` is removed. `build_scan(..., run_id=None)` adds `run_id`; `run_dir` and `scan_root` stay in the content until Task 12.
- Produces, in `tests/pipeline_fixtures.py`: `target(tmp_path) -> Path` (one fixture repository for the whole chain, built on `resilience_fixtures.build_fixture`), `elsewhere(tmp_path) -> Path` (a cwd unrelated to the target and the root), `script(plugin, name, *args, cwd) -> CompletedProcess`.

| Test | Arrange | Assert |
|---|---|---|
| `test_depscan_writes_the_runs_scan_and_prints_its_path` | `open`, then `depscan.py --run <id>` from `elsewhere` | `depscan.<id>.json` in the run directory; content `run_id`, `target` and `ref` are the manifest's |
| `test_depscan_takes_target_and_ref_from_the_manifest` | `--run <id>` with a positional path | exit 2: no path with `--run` |
| `test_write_and_ref_flags_are_gone` | `--write`; `--ref main` | exit 2 |
| `test_stdout_mode_writes_nothing` | `depscan.py <repo>` | JSON on stdout; the root is empty |
| `test_a_ref_run_scans_the_commits_snapshot` | `open --ref HEAD`, dirty working tree | `scan_root` is `<root>/snapshots/<commit>`; the dirty file is not scanned; the tree is read-only |
| `test_two_runs_of_one_commit_share_one_snapshot` | two `--ref` runs | one snapshot directory; the second run does not extract |
| `test_a_lost_extraction_race_uses_the_winners_tree` | the staging rename patched to find the target present | no error; the winner's tree is used; no staging directory remains |
| `test_refused_links_are_in_the_scans_unsafe_links` | a commit with a symlink leaving the tree | `unsafe_links` lists it; no `refused` file in the run |
| `test_a_second_depscan_in_one_run_needs_force` | run twice | second is exit 2; with `--force` it replaces |
| `test_exposure_finds_the_scan_through_the_resolver` (`tests/test_exposure_resolve.py`) | `--run-dir` is a run's directory holding `depscan.<id>.json` | resolve passes its scan check; a directory that is not a run is exit 2 naming the remedy |
| `tests/test_runfiles_pipeline.py::test_stage_scan` | `open` and `depscan.py --run`, cwd `elsewhere` | exit 0; nothing written under `elsewhere` or the target |

- [ ] Write the failing tests; run (fail).
- [ ] Implement the scripts. `_require_scan_ref` keeps its ref comparison and changes only where the scan comes from: `runfiles.load_run(run_dir.name)`, refusing unless that run's directory is `run_dir`, then `runfiles.read_json(run, "depscan.json")`.
- [ ] Prose, the same sentence in every skill that ran `depscan.py --write`: when not handed a run dir, run `runfiles.py open [path] [--ref <branch>] --skill <plugin:skill>` and then `depscan.py --run <run_id>`; the run dir is the `directory` that `open` printed and the tree to read is its `scan_root`. Skills still hand each other the run dir and still save old file names in it. Scripts that take the scan as a path are handed `runfiles.py path --run <id> depscan.json` output.
- [ ] Remove the converted entries from `tests/runfiles_structure.py` (`depscan.py` `--write` and the cwd default; `depscanlib/run.py` code hits). Run the touched tests (pass).
- [ ] Done gate. Commit `feat(discover): depscan works in a resolver run; snapshots are shared per commit (#156)`.

**Transitional state:** every dependency-chain skill creates its run with `open`. The run directory holds `depscan.<id>.json` and, beside it, the old-named files the other skills still write. `exposure.py resolve` still takes `--run-dir` and still compares refs. Producer and consumers agree because the only reader that built the scan's path itself now asks the resolver, and every other reader is handed the path.

---

### Task 7: Skills hand each other `--run <id>`; every skill always works in a run

*Mechanical, wide: one protocol sentence in 24 skills.*

**Files:**
- Modify (`SKILL.md`): discover `service`, `package`, `config`, `security`, `platform`, `network`, `synthesize`, `dependency-model`, `dependency-report`, `exposure`, `resilience`, `stack`, `topology`, `docs`, `personas`, `journeys`, `access-matrix`; test-integration `conventions`, `critique`, `state`, `integration-test-plan`, `chaos-plan`; report `profile`, `project`
- Modify: `discover/references/running-discovery.md`, `docs/ARCHITECTURE.md` (the Contract row of "How plugins compose"; entry points)
- Test: `tests/test_chaos_skill.py`, `tests/test_itest_coupling.py`, `tests/test_resilience_skill.py`, `tests/test_access_matrix_skill.py`, `tests/test_report_hooks.py`, `tests/test_personas_journeys_skills.py`, `tests/test_exposure_coupling.py`, `tests/test_dependency_model_coupling.py`, `tests/test_docs_fanout_skill.py`, `tests/test_report_skills.py`; create `tests/test_runfiles_skills.py`

**Interfaces:**
- Produces, in each skill's usage line and frontmatter `argument-hint`: `[path] [--run <id>]` (plus `[--ref <branch>]` where the skill has it today). Rule, same words in each: handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory` and `scan_root` it prints; otherwise `runfiles.py open [path] --skill <plugin:skill>`. A skill that invokes another passes `--run <id>` and the target, never a directory. `report:project` and the chaos executor steps cannot produce their inputs and default to `--run latest`.
- This removes the three-way "handed a run dir, else reply, else session scratchpad" clause, every `mktemp` that creates a run or work directory, and "the path of the run dir" as something a skill is handed or replies with (it replies with the run id and the path of what it saved).

| Test (`tests/test_runfiles_skills.py`) | Arrange | Assert |
|---|---|---|
| `test_every_landing_1_skill_states_the_run_rule` | the 24 skills | each names `runfiles.py open` or says it defaults to `--run latest`, and names `--run <id>` |
| `test_no_skill_hands_or_is_handed_a_directory` | the 24 skills, collapsed whitespace | none contains "handed a run dir", "handing it the run dir", "handing each the run dir", "the run dir you were handed" |
| `test_an_invoking_skill_passes_run_and_target` | each skill that names another skill as something it invokes | the invocation sentence carries `--run` |
| `test_profile_skills_do_not_learn_who_calls_them` | `stack`, `topology` | the existing coupling test still passes; neither names a caller |
| `test_argument_hints_agree_with_usage_lines` | frontmatter and the usage block | same flags |

- [ ] Write the failing tests; run (fail).
- [ ] Edit the 24 skills and the two documents. File names inside the run do not change in this task: a skill still saves `<directory>/stack.json`.
- [ ] Update the wording tests listed; remove the converted `PROSE` counts (`mktemp`, `scratchpad`) from `tests/runfiles_structure.py`.
- [ ] `uv run scripts/gen_codex_manifests.py --check` must still pass with the changed `argument-hint`s; if it does not, regenerate and commit the output with this task.
- [ ] Done gate. Commit `feat(skills): every skill works in a run and hands --run, never a directory (#156)`.

**Transitional state:** the hand-off between skills is the run id, everywhere, from this commit. Files inside a run still have their old names except `depscan`; scripts not yet converted are handed paths that the skill gets from `join`'s `directory` (old names) or `runfiles.py path` (`depscan.json`).

---

### Task 8: `topology`, `stack`, `ids`, `syft` and the six envelopes

*Judgment: `validate.py`'s two forms.*

**Files:**
- Modify: `discover/scripts/validate.py`, `discover/scripts/idmap.py`, `discover/scripts/pkglifecycle.py`, `discover/scripts/profile_inventory.py` (its `path` default becomes the git top level); `SKILL.md` of `topology`, `stack`, the six discovery skills, and `synthesize` (the lines that name `topology.json`, `ids.json` and the envelope files it passes to `depgraph.py`); `discover/references/running-discovery.md` (the file list)
- Bridged consumers (the name becomes the key, the path comes from `runfiles.py path`): `report/skills/profile`, `report/skills/project` and `test-integration/skills/integration-test-plan` for `stack.json` and `topology.json`; their wording tests `tests/test_report_skills.py`, `tests/test_report_hooks.py`, `tests/test_itest_coupling.py`
- Test: `tests/test_depmodel_validate.py`, `tests/test_idmap_cli.py`, `tests/test_pkglifecycle.py`, `tests/test_dependency_model_cli_errors.py`, `tests/test_dependency_model_coupling.py`, `tests/test_report_skills.py` (wrap list), `tests/test_runfiles_pipeline.py`

**Interfaces:**
- Produces: `validate.py <contract> --run <id> [<key>]` (validates the draft and seals it with `validated_by="validate.py"`; on a sealed file, re-validates in place; exit 2 when neither exists). The old `validate.py <contract> <file> [--personas F] [--journeys F]` form still works and is removed in Task 12. `idmap.py --run <id>` reads the run's `topology.json` and writes `ids.json`; the positional and `--write` are removed. `pkglifecycle.py --run <id>` reads the run's `syft.json` and scan root; `path` and `--syft-json` are removed.
- Prose: `stack` and `topology` write their contract to the path `runfiles.py draft` prints, put `run_id` in it, and `runfiles.py seal` it. `package` has `syft` write to the draft of `syft.json` and seals it. Each discovery skill drafts `<category>.json`, runs `validate.py discovery --run <id> <category>.json` until it passes, and replies with the run id, the sealed path and its summary.

| Test | Arrange | Assert |
|---|---|---|
| `test_validate_seals_a_valid_draft` | a draft `service.json` with the run's id | exit 0; sealed; draft gone |
| `test_validate_leaves_an_invalid_draft_a_draft` | a schema error | exit 1 naming it; still a draft |
| `test_validate_revalidates_a_sealed_file_in_place` | sealed, then edited to be invalid | exit 1; the file is still sealed and unchanged by the script |
| `test_validate_rejects_a_draft_with_another_runs_id` | content id of run B | exit 2 naming both ids |
| `test_discovery_needs_a_key` | `validate.py discovery --run <id>` | exit 2 listing the six keys |
| `test_the_old_form_still_validates_a_file` | `validate.py discovery <file>` | unchanged result (removed in Task 12) |
| `test_idmap_reads_and_writes_in_the_run` | sealed `topology.json` | `ids.<id>.json` with the run's id; a second run needs `--force`; refused once an envelope is sealed (freeze) |
| `test_pkglifecycle_reads_the_runs_syft_and_scan_root` | sealed `syft.json`; `--ref` run | reads the snapshot, not the working tree |
| `test_the_rewritten_lines_fit_their_wrap_width` | `topology` Output location; the six skills' last step | each line within its section's width (the #155 leftover) |
| pipeline `test_stage_inventory` | recorded topology, stack, syft and six envelopes installed as drafts; `idmap`, `validate` for each | all sealed; cwd `elsewhere` untouched |
| pipeline `test_an_envelope_of_another_run_is_rejected` | run B's `service.json` copied into run A | `validate.py discovery --run A service.json` is exit 2 naming both ids |

- [ ] Write the failing tests; run (fail). Implement; run (pass).
- [ ] `synthesize/SKILL.md` passes `depgraph.py` the envelope and topology paths from `runfiles.py path` (rule 3).
- [ ] Remove the converted structural entries (`idmap.py`, `pkglifecycle.py`, `profile_inventory.py`'s cwd default; add `test_profile_inventory_defaults_to_the_top_level` beside the script's existing tests).
- [ ] Done gate. Commit `feat(discover): topology, stack, ids, syft and the six envelopes are run files (#156)`.

**Transitional state:** these ten files are produced, validated and sealed under id-bearing names with `run_id` in content. `depgraph.py` and `health.py` still take paths, handed from the resolver. `validate.py` accepts both forms.

---

### Task 9: `docs`, `personas`, `journeys`, `access-matrix`

*Mechanical after Task 8.*

**Files:**
- Modify: `discover/scripts/docs_fanout.py`, `discover/scripts/validate.py` (companions from the run); `SKILL.md` of `docs`, `personas`, `journeys`, `access-matrix`
- Bridged consumers: `report/skills/profile`, `report/skills/project` and `test-integration/skills/integration-test-plan` for the four files; `discover/skills/exposure` for `journeys.json` (it passes `exposure.py resolve --journeys` the `runfiles.py path` output until Task 11); their wording tests `tests/test_report_skills.py`, `tests/test_report_hooks.py`, `tests/test_itest_coupling.py`, `tests/test_exposure_coupling.py`
- Test: `tests/test_docs_fanout.py`, `tests/test_docs_fanout_skill.py`, `tests/test_personas_journeys_skills.py`, `tests/test_access_matrix_skill.py`, `tests/test_contract_refs.py`, `tests/test_runfiles_pipeline.py`

**Interfaces:**
- Produces: `docs_fanout.py plan --run <id> [--budget N] [--batch-size N]` and `docs_fanout.py merge --run <id>`; `--ranked`, `--work-dir`, `--out` and `--root` are removed. Intermediates (`ranked.json`, `plan.json`, `extract-<n>.json`) have fixed names under `runfiles.scratch(run, "docs")`; `merge` writes the run's `docs.json`. `validate.py journeys --run <id>` reads the run's `personas.json` when it is sealed; `validate.py access-matrix --run <id>` requires the run's `personas.json` and `journeys.json`. `--personas` and `--journeys` remain only on the old form.

| Test | Arrange | Assert |
|---|---|---|
| `test_plan_and_merge_take_only_the_run` | each removed flag | exit 2 |
| `test_merge_writes_the_runs_docs_contract` | extracts in the scratch directory | `docs.<id>.json`, `run_id` set |
| `test_a_rerun_in_one_run_is_byte_identical_and_needs_force` | `merge` twice | second is exit 2; with `--force`, same bytes (the rerun test of `tests/test_docs_fanout.py`, now inside one run) |
| `test_access_matrix_reads_its_companions_from_the_run` | all three sealed; then `journeys.json` missing | valid; then exit 2 naming the missing key |
| `test_a_companion_of_another_run_is_rejected` | run B's `personas.json` copied into run A | `validate.py access-matrix --run A` is exit 2 naming both ids |
| pipeline `test_stage_profile` | recorded contracts installed as drafts, validated | sealed |

- [ ] Failing tests; implement; pass. Remove the `docs_fanout.py` structural entries.
- [ ] Done gate. Commit `feat(discover): docs, personas, journeys and access-matrix are run files (#156)`.

**Transitional state:** all six profile contracts are sealed run files. `report:profile` and `integration-test-plan` already hand `--run` (Task 7) and read nothing by path: `project_report.py` is handed `--input` paths from `runfiles.py path` until Task 15, and recognizes the new names since Task 5.

---

### Task 10: `synthesize`, `dependency-report`, `dependency-model`

*Judgment: a pairing check is replaced.*

**Files:**
- Modify: `discover/scripts/depgraph.py`, `discover/scripts/depgraphlib/merge.py`, `discover/scripts/health.py`; `SKILL.md` of `synthesize`, `dependency-report`, `dependency-model`; `discover/references/running-discovery.md`; `docs/ARCHITECTURE.md` (catalog rows, core chain); `README.md` (the `dependency-report` line)
- Bridged consumers: `discover/skills/exposure`, `discover/skills/resilience`, `test-integration/skills/chaos-plan` and `report/skills/project` for `synthesis.json`; their wording tests `tests/test_exposure_coupling.py`, `tests/test_resilience_skill.py`, `tests/test_chaos_skill.py`, `tests/test_report_skills.py`
- Test: `tests/test_depgraph_graph.py`, `tests/test_depgraph_health.py`, `tests/test_dependency_model_contracts.py`, `tests/test_dependency_model_cli_errors.py`, `tests/test_dependency_model_coupling.py`, `tests/test_dependency_model_references.py`, `tests/test_report_skills.py`, `tests/test_runfiles_pipeline.py`

**Interfaces:**
- Produces: `depgraph.py --run <id> [--indent N]` reads the run's sealed envelopes (those present among the six), `topology.json` and `ids.json` through `runfiles.read_json`, and writes `depgraph.json` in `runfiles.scratch(run, "synthesize")`; the positionals and `--topology` are removed. `health.py --run <id>` reads that file and writes `health.json` beside it. `target` and `ref` in the output come from the manifest.
- Removes: the target/ref set-equality check and `MixedProvenanceError` in `depgraphlib/merge.py` (`:52-54`), replaced by the reader's `run_id` rule.
- Prose: `synthesize` drafts `synthesis.json`, seals it with `validate.py synthesis --run <id>`; `dependency-report` reads the run's `synthesis.json`, drafts and seals `dependencies.md` (the run id in its header), keeps `fence.mmd` and the rendered graph in its scratch directory, then runs `runfiles.py publish --run <id> dependencies.md`. `--out` and "`<run_dir>/dependencies.md` for a `--ref` run" are gone: a `--ref` run is not published.

| Test | Arrange | Assert |
|---|---|---|
| `test_depgraph_reads_only_the_runs_envelopes` | six sealed envelopes | merged graph; `target` and `ref` equal the manifest's |
| `test_an_envelope_of_another_run_is_rejected` (regression; **fails before:** at this task's base, `depgraph.py` given run B's `service.json` for the same target and ref exits 0) | run B's envelope copied into run A | exit 2 naming both ids |
| `test_an_envelope_for_another_target_needs_no_separate_check` | the old mixed-provenance case, built as two runs | rejected by id; no code path compares targets |
| `test_health_reads_the_scratch_graph` | after `depgraph` | `health.json`; either file missing is exit 2 naming the step to run |
| `test_scratch_is_not_frozen_but_ids_are` | sealed `synthesis.json`; then `depgraph.py --run` and `idmap.py --run --force` | `depgraph.py` runs (it writes scratch); `idmap.py` is refused naming `synthesis.json` |
| `test_dependency_report_names_no_output_flag` | `dependency-report/SKILL.md` | no `--out`; names `publish` |
| pipeline `test_stage_synthesis` | `depgraph`, `health`, recorded `synthesis.json` validated and sealed | sealed; a `--ref` run's `publish` writes nothing |

- [ ] Write the failing tests; run (fail).
- [ ] Observe the regression both ways and report both: with the tests' fixtures moved into runs and `depgraph.py` still reading plain paths, `test_an_envelope_of_another_run_is_rejected` FAILS (exit 0); with the reads routed through `runfiles.read_json` and the set-equality check deleted, it PASSES.
- [ ] Implement the rest; run (pass). Remove the structural entries for `depgraph.py`, `health.py` and the three skills' prose.
- [ ] `dependency-model/SKILL.md` stays within 92 columns.
- [ ] Done gate. Commit `feat(discover): synthesize and dependency-report work by run id; envelopes are paired by run (#156)`.

**Transitional state:** `synthesis.<id>.json` is sealed in the run. Its unconverted readers (`exposure.py`, the resilience scripts, `chaos_plan.py`) take it as a path that their skills get from `runfiles.py path`; their own pairing checks (scan ref, digest, target/ref) are all still on.

---

### Task 11: `exposure`

*Judgment: `_require_scan_ref` is replaced here.*

**Files:**
- Modify: `discover/scripts/exposure.py`, `discover/scripts/exposurelib/jsonio.py`, `discover/scripts/exposurelib/journeys.py`, `discover/scripts/exposure_report.py`; `discover/skills/exposure/SKILL.md`; `discover/references/running-discovery.md`; `docs/ARCHITECTURE.md`
- Bridged consumers: `discover/skills/resilience`, `test-integration/skills/chaos-plan` and `report/skills/project` for `exposure.json` and `synthesis.exposure.json`; their wording tests `tests/test_resilience_skill.py`, `tests/test_chaos_skill.py`, `tests/test_report_skills.py`
- Test: `tests/test_exposure_resolve.py`, `tests/test_exposure_link.py`, `tests/test_exposure_enrich.py`, `tests/test_exposure_inputs.py`, `tests/test_exposure_contract.py`, `tests/test_exposure_coupling.py`, `tests/test_reportlib_output.py`, `tests/exposure_fixture.py`, `tests/exposure_gate.py`, `tests/test_runfiles_pipeline.py`

**Interfaces:**
- Produces: `exposure.py resolve --run <id> [--force]`, `link --run <id>`, `review --run <id>`, `enrich --run <id>`; `exposure_report.py --run <id> [--title T] [--open]`. Removed: `--root`, `--synthesis`, `--run-dir`, `--journeys`, `link --out`, every positional, `exposure_report.py --out`.
- `resolve` reads `synthesis.json` and `depscan.json` through the resolver, takes the scan root from the manifest, reads the run's `journeys.json` when it is sealed and otherwise `docs/journeys.md` under the scan root (a published document, read at its fixed path). `graphify-out/` is written in the run directory. `review` reads the agent-written `exposure.review.json` (drafted and sealed with the CLI).
- Removes: `_require_scan_ref`, `_scan_roots`' resolution against the synthesis file's directory, and `root`, `graph`, `calls_graph` from `exposure.resolution.json` (`link` derives both paths from the run).

| Test | Arrange | Assert |
|---|---|---|
| `test_resolve_takes_only_the_run` | each removed flag | exit 2 |
| `test_a_synthesis_of_another_run_is_rejected` (regression for the removed scan-ref check; **fails before:** with `_require_scan_ref` deleted and nothing in its place, a synthesis for another commit copied into the run resolves) | run B (another commit) `synthesis.json` copied into run A | exit 2 naming both ids |
| `test_a_synthesis_of_another_run_at_the_same_commit_is_rejected` | two runs of one commit | exit 2: the old ref comparison accepted this |
| `test_the_same_commit_under_another_ref_name_joins_the_run` | `open --ref main`, `join --run latest --ref HEAD` | joined (same commit); no separate ref comparison remains in `exposure.py` |
| `test_the_resolution_carries_no_path` | after `resolve` | no `root`, `graph`, `calls_graph`; `run_id` set |
| `test_link_finds_the_graphs_from_the_run` | `graphify-out/graph.json` moved away | exit 2 naming the file and "run resolve again in a new run" |
| `test_nothing_is_written_under_the_scan_root` | working-tree run and `--ref` run | target and snapshot unchanged |
| `test_review_is_refused_once_the_enriched_synthesis_exists` | after `enrich` | exit 2 naming `synthesis.exposure.json` (freeze) |
| `test_journeys_come_from_the_run_or_the_published_document` | sealed `journeys.json`; none and `docs/journeys.md`; neither | first; second; exit 2 |
| `test_a_rerun_in_one_run_is_byte_identical` | `resolve --force` twice, `link` twice with `--force` | same bytes (the rerun tests, now inside one run) |
| pipeline `test_stage_exposure` | in-process `resolve` with the recorded graph as `build`, cwd `elsewhere`; then `link`, `review`, `enrich`, report as subprocesses | five run files; `exposure.<id>.html` prints the run id |

- [ ] Write the failing tests; run (fail).
- [ ] Observe the regression both ways and report both. At this task's base, `test_a_synthesis_of_another_run_at_the_same_commit_is_rejected` FAILS (the ref comparison accepts it). With `_require_scan_ref` deleted and the synthesis still read with the plain reader, `test_a_synthesis_of_another_run_is_rejected` FAILS (exit 0). With the read routed through `runfiles.read_json`, both PASS. `_require_scan_ref` is deleted in the same commit that adds the resolver read, never before it.
- [ ] Implement the rest; run (pass). `exposurelib/jsonio.py` loses its own atomic writer for run files; `reportlib/output.py` is unchanged until Task 12.
- [ ] Remove the structural entries for `exposure.py`, `exposurelib/jsonio.py`, `exposure_report.py` and the skill's prose.
- [ ] Done gate. Commit `feat(discover): exposure works by run id; the scan-ref check is replaced by run pairing (#156)`.

**Transitional state:** `exposure.json` and `synthesis.exposure.json` are sealed run files. The resilience scripts and `chaos_plan.py` still take them as paths from `runfiles.py path`. `depscan` still writes `run_dir` and `scan_root` for `resiliencelib/evidence.py`.

---

### Task 12: `resilience`

*Judgment.*

**Files:**
- Modify: `discover/scripts/resilience_evidence.py`, `resilience_check.py`, `resilience_report.py`, `discover/scripts/resiliencelib/evidence.py`, `check.py`, `render.py`, `discover/scripts/reportlib/output.py`, `discover/scripts/depscanlib/report.py`, `discover/scripts/depscan.py`, `discover/scripts/validate.py` (old form removed); `discover/skills/resilience/SKILL.md`; `discover/references/running-discovery.md`; `docs/ARCHITECTURE.md`
- Bridged consumers: `test-integration/skills/chaos-plan` and `report/skills/project` for `resilience.json`; their wording tests `tests/test_chaos_skill.py`, `tests/test_report_skills.py`
- Test: `tests/test_resilience_evidence.py`, `tests/test_resilience_check.py`, `tests/test_resilience_report.py`, `tests/test_resilience_skill.py`, `tests/test_resilience_contract.py`, `tests/resilience_fixtures.py`, `tests/test_reportlib_output.py`, `tests/test_depscan_cli.py`, `tests/test_runfiles_pipeline.py`
- Test, for the removed `validate.py <contract> <file>` form (the six modules that run it as a subprocess on a file): `tests/test_depmodel_validate.py`, `tests/test_contract_refs.py`, `tests/test_exposure_contract.py` (`:97`), `tests/test_resilience_contract.py` (`:53`), `tests/test_depgraph_health.py` (`:399`), `tests/test_exposure_coupling.py` (`:459`). A test of the command line installs its document into a run with `runfiles_fixtures.install` and runs `validate.py <contract> --run <id>`; a test of an example or a hand-built document outside any run calls the library function (`validate.validate`, which `tests/schema_check.py` already re-exports), which is how an example is validated from now on

**Interfaces:**
- Produces: `resilience_evidence.py --run <id> [--indent N]` writes `worklist.json` in `runfiles.scratch(run, "resilience")`; `resilience_check.py --run <id>` validates the draft `resilience.json` and seals it (`validated_by="resilience_check.py"`), or re-checks a sealed one; `resilience_report.py --run <id> [--title T] [--open]` always checks first and writes the run's `resilience.html`. All positionals, `--synthesis`, `--depscan`, `--exposure`, `--out` are removed. The scripts read `synthesis.exposure.json` when it is sealed, else `synthesis.json`. `docs/resilience.html` is no longer written.
- Removes: the target/ref comparisons in `resiliencelib/evidence.py` (`:141-151`); depscan's `run_dir` and `scan_root` content fields (their last reader, `evidence.py`, now takes the scan root from the manifest); the input SHA-256 printed by `resiliencelib/render.py` (`:291,:318`), replaced by the run id; the old `validate.py <contract> <file>` form (its last caller is this skill).
- Keeps, until Task 13: `inputs.synthesis_sha256` is still recorded by `resilience_evidence.py` and still compared by `resiliencelib/check.py`, because `chaos_plan.py` still requires it.

| Test | Arrange | Assert |
|---|---|---|
| `test_the_three_scripts_take_only_the_run` | each removed argument | exit 2 |
| `test_a_synthesis_of_another_run_is_rejected` (regression; **fails before:** the target/ref comparison accepts a second run of the same target and ref) | run B's `synthesis.json` copied into run A | `resilience_evidence.py` and `resilience_check.py` exit 2 naming both ids |
| `test_a_scan_of_another_run_is_rejected` | run B's `depscan.json` in run A | exit 2 |
| `test_check_seals_a_passing_contract_and_only_then` | a valid draft; a draft with a coverage error | sealed; still a draft, exit 1 |
| `test_the_enriched_synthesis_is_used_when_sealed` | with and without `synthesis.exposure.json` | `required_for` journeys appear only with it |
| `test_the_report_prints_the_run_id_and_no_file_digest` | rendered HTML | contains the run id; no 64-hex input digest; the CSP `sha256-` sources remain |
| `test_no_report_is_written_into_the_target` | a target with `docs/` | `docs/resilience.html` absent |
| `test_the_scan_carries_no_path` | `depscan.py --run` output | no `run_dir`, no `scan_root` |
| `test_validate_has_one_form` | `validate.py discovery <file>`; `--personas F`; `--journeys F` | exit 2 each |
| `test_every_example_still_validates_through_the_library` | each example of the ten discover schemas | `validate.validate` returns no error |
| pipeline `test_stage_resilience` | evidence, recorded contract drafted with the worklist's `inputs`, check, report | sealed; report written |

- [ ] Write the failing tests; run (fail).
- [ ] Observe the regression both ways and report both: with the tests' fixtures moved into runs and the scripts still reading plain paths, `test_a_synthesis_of_another_run_is_rejected` FAILS for a second run of the same target and ref (`resilience_evidence.py` exits 0: the target/ref comparison accepts it); with the reads routed through `runfiles.read_json`, it PASSES.
- [ ] Implement the rest; run (pass).
- [ ] Sweep (Definition of Done B): `rg -n 'scan_root|run_dir' discover/scripts discover/skills discover/references` shows no reader of the removed fields and no skill told to read `scan_root` from the scan; `rg -n 'validate\.py' --glob '*.md' discover` shows only the `--run` form.
- [ ] Remove the structural entries for the three scripts, `reportlib/output.py`, `validate.py file`, and the skill's prose.
- [ ] Done gate. Commit `feat(discover): resilience works by run id; depscan content carries no path (#156)`.

**Transitional state:** every `discover` script takes `--run`. A resilience contract is paired to its synthesis twice: by run id (new) and by digest (old, for `chaos_plan.py`). `chaos_plan.py` still takes paths from `runfiles.py path`.

---

### Task 13: `chaos-plan`

*Judgment: the digest is deleted here; the plan becomes project data.*

**Files:**
- Modify: `test-integration/scripts/chaos_plan.py`, `chaos_report.py`, `test-integration/scripts/chaoslib/inputs.py`, `cli.py`, `generate.py`; `discover/scripts/resilience_evidence.py`, `discover/scripts/resiliencelib/evidence.py`, `check.py`; `discover/references/contracts/resilience.schema.json`, `examples/resilience.example.json`; `test-integration/skills/chaos-plan/SKILL.md`; `discover/skills/resilience/SKILL.md` (step 8); `docs/ARCHITECTURE.md` (`.local/chaos/`; the graph gains a local-data node: re-render with `mmdc` as CLAUDE.md says); `README.md` (the `chaos-plan` line)
- Bridged consumers: `report/skills/project` for `chaos-plan.json` (now `<project root>/.local/chaos/chaos-plan.<id>.json`); `tests/test_report_skills.py`
- Test: `tests/test_chaos_cli.py`, `tests/test_chaos_inputs.py`, `tests/test_chaos_plumbing.py`, `tests/test_chaos_report.py`, `tests/test_chaos_skill.py`, `tests/chaos_fixtures.py`, `tests/resilience_fixtures.py`, `tests/test_resilience_check.py` (`TestCli.setUp`), `tests/test_resilience_evidence.py`, `tests/test_resilience_report.py`, `tests/test_resilience_contract.py`, `tests/test_resilience_skill.py`, `tests/test_runfiles_pipeline.py`

**Interfaces:**
- Produces: `chaos_plan.py generate [target] --run <id> [--profile <name>] [--accept-proposed NAME]... [--force]`; `chaos_plan.py check [target] [--run <id|latest>]`; `chaos_report.py [target] [--run <id|latest>] [--title T] [--force]`. Removed: `--resilience`, `--synthesis`, `--exposure`, `--out`, `--profile <file>`, the `PLAN.json` positionals, `chaos_report.py --out`.
- `generate` reads the run's `resilience.json`, `synthesis.json`, `exposure.json` (when sealed) and `profile.json` (when sealed, else written from `--profile <name>`), and writes `<project root>/.local/chaos/chaos-plan.<id>.json`. `check` and the report need only the plan and work after the temp run is gone. `chaoslib.inputs.read_profile` accepts `run_id`.
- Removes: `inputs.synthesis_sha256` from the schema, `resilience_evidence.py`, `resiliencelib/check.py`, `resilience_report.py`'s check path, the example and every fixture; `read_json_object_with_sha256`, `_synthesis_digest`, `require_same_analysis` and `_same_ref` (`chaoslib/inputs.py:445-479`); the skill's "nothing is written inside the repository" (now "writes only under `.local/chaos/`") and its ask-for-the-synthesis clause.

| Test | Arrange | Assert |
|---|---|---|
| `test_generate_takes_only_target_run_and_profile_name` | each removed flag | exit 2 |
| `test_a_resilience_of_another_run_is_rejected` (regression for the digest; **fails before:** with the digest check deleted and nothing in its place, run B's resilience copied into run A generates a plan) | copy run B's `resilience.json` into run A | exit 2 naming both ids |
| `test_a_synthesis_of_another_run_is_rejected` / `test_an_exposure_of_another_run_is_rejected` | the same for the other two inputs | exit 2 |
| `test_a_byte_identical_synthesis_from_another_run_is_rejected` | two runs whose syntheses differ only in `run_id` | exit 2: the digest rule accepted an identical copy, the run rule does not (replaces the byte-identical-copy test) |
| `test_no_digest_remains` | the schema, the example, a fresh worklist, `rg synthesis_sha256` over the four plugins | absent everywhere |
| `test_the_plan_is_written_under_dot_local_chaos` | generate | `.local/chaos/chaos-plan.<id>.json`; `run_id` set; nothing else in the target changes |
| `test_dot_local_not_ignored_is_said_not_fixed` | a target without a `.gitignore` entry | a note on stderr; `.gitignore` untouched |
| `test_check_and_report_work_after_the_run_is_pruned` | delete the temp run | both exit 0 |
| `test_latest_is_the_newest_plan` | three plans | the newest is checked |
| `test_the_executor_edits_survive_a_report_refresh` | fill `result` in the plan; `chaos_report.py --force` | report shows it; plan unchanged |
| `test_a_profile_name_is_never_a_path` | `--profile ../x`, `--profile /abs.json` | exit 2 before any read |
| `test_a_named_profile_becomes_the_runs_profile` | `.local/chaos/profiles/staging.json`; then a sealed `profile.json` and `--profile` together | `profile.<id>.json` written; the second is exit 2 |
| `test_a_rerun_in_one_run_is_byte_identical_and_needs_force` | generate twice | exit 2; with `--force`, same bytes |
| pipeline `test_stage_chaos` | generate, check, report from `elsewhere` | plan and report under `.local/chaos/` |

- [ ] Write the failing tests; run (fail).
- [ ] Observe the regression both ways and report both. With the digest code deleted and the three inputs still read with the plain reader, `test_a_resilience_of_another_run_is_rejected` FAILS (a plan is generated). With the reads routed through `runfiles.read_json`, it PASSES, and so does `test_a_byte_identical_synthesis_from_another_run_is_rejected`, which the digest rule could never pass. The digest is deleted in the same commit that adds the resolver reads, never before it.
- [ ] Implement the rest; run (pass). `TestCli.setUp` in `tests/test_resilience_check.py` loses its digest computation; confirm with `rg -n 'hashlib' tests/test_resilience_*.py tests/test_chaos_*.py` that no test recomputes a serialization a script writes.
- [ ] Render the changed Mermaid graph with `npx -y -p @mermaid-js/mermaid-cli mmdc`.
- [ ] Remove the structural entries for both scripts and the skill.
- [ ] Done gate. Commit `feat(test-integration): chaos plans are project data found by run id; the synthesis digest is replaced by run pairing (#156)`.

**Transitional state:** the dependency chain is converted end to end; one check pairs it. `report:project` is still handed `--input` paths (run files from `runfiles.py path`, the plan from `.local/chaos/`).

---

### Task 14: `conventions`, `critique`, `state`, `integration-test-plan`

*Mechanical.*

**Files:**
- Modify: `SKILL.md` of the four skills; `docs/ARCHITECTURE.md`
- Bridged consumers: `report/skills/project` for `conventions.json`, `critique.json`, `state.json` and `scenarios.json`
- Test: `tests/test_itest_coupling.py`, `tests/test_report_skills.py`, `tests/test_personas_journeys_skills.py`, `tests/test_runfiles_skills.py`, `tests/test_runfiles_pipeline.py`

**Interfaces:**
- Consumes: `runfiles.py draft`, `seal`, `publish` (the `test-integration` copy).
- Produces: each skill drafts its contract (`conventions.json`, `critique.json`, `state.json`, `scenarios.json`) with `run_id`, seals it with the CLI, and replies with the run id and path. `integration-test-plan` drafts and seals `journeys.md` (the run id in its header) after its gate and runs `runfiles.py publish --run <id> journeys.md`; it no longer writes `docs/journeys.md` itself.

| Test | Arrange | Assert |
|---|---|---|
| `test_each_contract_skill_drafts_and_seals` | the four skills | each names `draft`, `seal` and its key; none names a directory to save in |
| `test_the_plan_publishes_journeys_through_the_resolver` | `integration-test-plan/SKILL.md` | names `publish`; does not tell the agent to write `docs/journeys.md` |
| `test_absent_file_clauses_name_keys` | Phase 5, Phase 6, Run report | each names the key and the phase to re-run |
| pipeline `test_stage_test_plan` | recorded contracts drafted and sealed with the CLI; `publish journeys.md` | `docs/journeys.md` written once; a second publish from a new run with the same body leaves it untouched |

- [ ] Failing tests; edit; pass. `integration-test-plan/SKILL.md` stays within 92 columns.
- [ ] Done gate. Commit `feat(test-integration): the four planning contracts and the journeys document are run files (#156)`.

**Transitional state:** every contract in the four plugins is a sealed run file with `run_id`. Only `project_report.py` and `arazzo_lint.py` still take paths.

---

### Task 15: `report`

*Judgment: input discovery replaces `--input`; a rendered-bytes pin moves.*

**Files:**
- Modify: `report/scripts/project_report.py`, `report/scripts/runreport/inputs.py`, `frame.py`, `output.py`, `summaries.py`; `report/skills/project/SKILL.md`, `report/skills/profile/SKILL.md`; the run-report step of `test-integration/skills/integration-test-plan/SKILL.md`, `test-integration/skills/chaos-plan/SKILL.md` and `test-api-workflows/skills/arazzo/SKILL.md`; `report/requirements.json` (`.local/openapi/config.yaml`, optional config file); `docs/ARCHITECTURE.md` (catalog; the new `report` to `.local/openapi/config.yaml` edge: re-render the graph)
- Test: `tests/test_run_report_cli.py`, `tests/test_run_report_whole.py`, `tests/test_run_report_system.py`, `tests/run_report_fixtures.py`, `tests/exposure_gate.py`, `tests/test_report_skills.py`, `tests/test_report_hooks.py`, `tests/test_runfiles_pipeline.py`

**Interfaces:**
- Produces: `project_report.py [target] [--run <id|latest>] [--title T] [--open] [--check-summaries]`. Removed: `--input`, `--schema`, `--openapi`, `--summaries`, `--out`. Inputs are every sealed contract row of the run, the chaos plan of that run id in `.local/chaos/` when there is one, `docs/journeys.md`, and the `openapi_spec` and `arazzo_spec` files named in `.local/openapi/config.yaml`. Each contract's schema is read from the directory its plugin's record names (`runfiles.schema_path`); a contract whose plugin left no record is rendered "not validated". `--check-summaries` validates the draft `summaries.json` and seals it. Output is the run's `run-report.html`, replaced in place.
- `LoadedInput.sha256` becomes `run_id`; the inputs table prints it. `PINNED_FULL_SHA256` is re-pinned after the rendered diff is read and described in the commit body.
- `tests/run_report_fixtures.py`: `copy_full(run)` installs the fixtures into a run with `runfiles_fixtures.install`; `pairs()` is removed.

| Test | Arrange | Assert |
|---|---|---|
| `test_the_report_takes_only_target_and_run` | each removed flag | exit 2 |
| `test_inputs_are_the_runs_sealed_contracts` | a run with five sealed contracts, one draft, one scratch file | five inputs; the draft and scratch are not read |
| `test_a_contract_of_another_run_is_rejected` (regression) | run B's `topology.json` copied into run A | exit 2 naming both ids |
| `test_schemas_come_from_plugin_records` | records for `discover` and `test-integration`; then the `test-integration` record deleted | all validated; then those contracts say "not validated" |
| `test_the_specs_come_from_local_config` | `.local/openapi/config.yaml` naming both; absent; naming a missing file | rendered; rendered without the API views; exit 2 naming the config key |
| `test_the_plan_of_this_run_is_included` | plans for this run and another in `.local/chaos/` | only this run's |
| `test_latest_is_exempt_from_the_own_output_filter` | the newest run already holds `run-report.html` | it is chosen and the report replaced |
| `test_the_inputs_table_prints_run_ids` | rendered page | run id per input; no 64-hex digest outside the CSP |
| `test_summaries_are_checked_then_sealed` | a valid and an invalid draft | sealed; exit 1, still a draft |
| `test_the_full_fixture_renders_to_the_pinned_bytes` | `copy_full` | new pin |
| pipeline `test_stage_report` | the run built by the earlier stages | `run-report.<id>.html`; cwd `elsewhere` untouched |

- [ ] Failing tests; implement; pass. `tests/exposure_gate.py` builds its report inputs as a run.
- [ ] The three calling skills invoke `report:project` with `--run <id>` and the target and hand it no file.
- [ ] Remove the structural entries for `project_report.py`, `runreport/output.py` and the two skills.
- [ ] Done gate. Commit `feat(report): the run report finds its inputs by run id and its schemas by plugin record (#156)`.

**Transitional state:** `arazzo_lint.py` is the last script with path flags in the four plugins.

---

### Task 16: `test-api-workflows`

*Mechanical.*

**Files:**
- Modify: `test-api-workflows/scripts/arazzo_lint.py`, `find_specs.py`; `SKILL.md` of `arazzo`, `init`, `api-workflows`; `docs/ARCHITECTURE.md`
- Test: `tests/test_openapi_arazzolint.py`, `tests/test_openapi_findspecs.py`, `tests/test_openapi_coupling.py`, `tests/test_runfiles_pipeline.py`

**Interfaces:**
- Produces: `arazzo_lint.py [target] --run <id>` reads `arazzo_spec` and `openapi_spec` from `.local/openapi/config.yaml`, classifies the run's `arazzo.vacuum.json` when it is sealed and runs `vacuum` otherwise, and always writes the run's `arazzo.lint.json`. Removed: `--arazzo`, `--openapi`, `--report`, `--out`. `find_specs.py [root]` defaults to the git top level. `arazzo` and `api-workflows` lose `[journeys-doc-path]` and read `docs/journeys.md`.

| Test | Arrange | Assert |
|---|---|---|
| `test_the_lint_takes_only_target_and_run` | each removed flag | exit 2 |
| `test_specs_come_from_local_config` | config present; absent | linted; exit 2 naming `test-api-workflows:init` |
| `test_a_saved_vacuum_report_is_used_when_sealed` | `arazzo.vacuum.json` sealed; `vacuum` absent from `PATH` | classified, exit as before; without the file, exit 3 |
| `test_findings_are_always_written_to_the_run` | a run | `arazzo.lint.<id>.json` with `run_id`; a second run needs `--force` |
| `test_find_specs_defaults_to_the_top_level` | cwd in a subdirectory | searches the repository |
| `test_the_journeys_document_has_one_path` | the two skills | no `[journeys-doc-path]`; `docs/journeys.md` named |

- [ ] Failing tests; implement; pass. The exit-code contract of `arazzo_lint.py` (0, 1, 2, 3) does not change.
- [ ] Remove the last landing-1 structural entries.
- [ ] Done gate. Commit `feat(test-api-workflows): the Arazzo lint works by run id and reads its specs from local config (#156)`.

**Transitional state:** none: no script in the four plugins takes a path to a generated file.

---

### Task 17: The whole chain from an unrelated cwd, a second run, and closing the landing

*Judgment.*

**Files:**
- Modify: `tests/test_runfiles_pipeline.py`, `tests/test_runfiles_structure.py`, `tests/test_runfiles_copies.py`; `docs/ARCHITECTURE.md`, `discover/references/running-discovery.md`, `README.md` (a last read against the code)

| Test | Arrange | Assert |
|---|---|---|
| `test_the_chain_runs_with_only_target_and_run` | every stage in skill order (`open`, depscan, idmap, depgraph, health, validate and seal, exposure resolve, link, review, enrich, resilience evidence and check, the three reports, chaos generate, check and report, project report), cwd `elsewhere`, arguments limited to the target, `--run` and value flags | every stage exits 0; `elsewhere` is empty; the target gained only `.local/chaos/` and the published documents |
| `test_each_consumer_rejects_a_file_of_a_second_run` (parametrized over every consumer and each run-scoped key it reads) | a second complete run of the same target and ref; one file of it copied into the first | exit 2 naming both ids, for every pair |
| `test_a_failed_runs_leftovers_are_never_picked_up` | a run with a stale draft and a truncated contract; `--run latest` for each skill's needs | passed over; joined by id, the truncated file fails its reader by name |
| `test_landing_1_plugins_hold_no_pending_entry` | `tests/runfiles_structure.py` | no `generated` or `target-cwd` argument, no `CODE` and no `PROSE` entry under the four plugins; what remains is under `test-api-fuzzing`, `localization`, `environment`, `dependencies`, `issues`, `session` |
| `test_no_landing_1_script_imports_tempfile_or_reads_the_cwd` | AST of every script in the four plugins except `runfiles.py` | none |
| `test_no_old_name_is_left_in_prose` | the 27 skills and `running-discovery.md` | no `<run_dir>/`, no `depscan.json` without an id form, no `synthesis_sha256`, no `--synthesis`, `--resilience`, `--exposure`, `--input` |

- [ ] Add the tests. If a stage cannot run on the shared fixture target, stop and report; do not split the chain across targets.
- [ ] Read the three documents against the code (Definition of Done E): every flag, file name and path they state is checked with `rg` or a run, not from memory.
- [ ] Done gate. Then confirm the suite wrote nothing under the real temp dir: `<tempfile.gettempdir()>/estack-<uid>` does not exist, or is no newer than the gate's start.
- [ ] Commit `test: the run-files chain from an unrelated cwd; landing 1 holds no pending entry (#156)`. Report completion; merging and pushing are the controller's and Eric's decision.

# Run Database Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep every JSON contract and index of a run as a document in one SQLite file in the target's `.local/runs/`.

**Architecture:** `scripts/runfiles.py` stays the only door. Behind the function names callers already use, a *stored* key goes to a table in the run's database, and a read-only copy is written to the run directory so skill steps that open files keep working. Scripts read the database only.

**Tech Stack:** Python standard library (`sqlite3`), pytest.

**Spec:** `docs/superpowers/specs/2026-12-28-run-database-design.md`

## Global Constraints

- `scripts/runfiles.py` is standard library only and runs on the stock macOS Python 3.9.
- After every edit to `scripts/runfiles.py`, run `uv run scripts/gen_runfiles.py` and commit all copies in the same commit.
- Stored: key ends in `.json`, home is `run`, kind is not `tool`. One function decides; no list.
- Database: `<local_dir(target, "runs")>/run.<run_id>.db`, mode 0600, rollback journal, 10-second wait for the lock.
- Table `documents(key PRIMARY KEY, body)`; the manifest is the document `run.json`; `user_version` is `LAYOUT`, which becomes 2.
- Copies in the run directory have mode 0400 and today's names. No script reads one back.
- Databases are never deleted. The line `shortcut: databases are never deleted; add retention when .local/runs grows too large` goes beside the code that creates them.
- Every failure is a `RunFilesError` that names the run or file and the remedy; no `sqlite3.Error` escapes.
- No contract content, schema, contract version or plugin version changes. American English. Lines up to 120 characters.
- Done gate, the five checks, started together in one command and all awaited:
  `uv run ruff check .`, `uv run ruff format --check .`, `uv run pytest -q -n auto --dist worksteal`, `uv run scripts/gen_codex_manifests.py --check`, `bash scripts/verify-marketplace.sh`.
  The suite already uses all cores: never start two full test runs at once.

## Review Focus

1. Another process holds the lock for over 10 seconds: one error naming the file and the cause (Task 1).
2. A truncated file or one that is not a database: an explicit `--run <id>` names it; `latest` skips it (Task 2).
3. A linked worktree sharing the main checkout's `.local/runs/`: `latest` never returns the other checkout's run (Task 2).
4. A revision left unsealed: `depgraph.py` refuses instead of merging the old document (Task 3).

---

### Task 1: Store and read documents in the database

**Files:**
- Modify: `scripts/runfiles.py` and its generated copies; `test-integration/scripts/chaos_plan.py`; `test-api-fuzzing/scripts/cats_tool.py`
- Modify: `tests/runfiles_fixtures.py`, `tests/test_chaos_cli.py`, and the tests named in Step 4
- Create: `tests/test_run_database.py`

**Interfaces (produces):**
- `is_stored(row: Row) -> bool`
- `database_path(run: Run) -> Path` (names it; creates nothing)
- `is_sealed(run: Run, key: str) -> bool`, for every key: stored ones from the database, others from the file
- `not_ignored(path: Path) -> bool`, moved unchanged from `chaos_plan.py`; `chaos_plan.py` and `cats_tool.py` drop their private copies and use it
- In `tests/runfiles_fixtures.py`: `plant(run, key, text: str | None) -> None`, which replaces a stored document's body as given, or deletes the document for `None`
- `seal`, `write_json`, `read_json`, `read_sealed_bytes`, `claim_draft`, `sealed_path`: same signatures. For a stored key, `seal` and `write_json` return the copy's path, and `sealed_path` names the copy.

- [ ] **Step 1: Write the failing tests** in `tests/test_run_database.py`, using `new_run` and `install` from `runfiles_fixtures`:

```python
def test_only_run_json_that_is_not_tool_output_is_stored():
    stored = {k for k, row in runfiles.TABLE.items() if runfiles.is_stored(row)}
    assert {
        "depscan.json",
        "ids.json",
        "synthesis.json",
        "profile.json",
        "summaries.json",
        "arazzo.lint.json",
    } <= stored
    assert not stored & {"syft.json", "arazzo.vacuum.json", "chaos-plan.json", "resilience.html", "cats-results.db"}


def test_a_stored_document_is_in_the_database_and_has_a_read_only_copy(tmp_path):
    run = new_run(tmp_path)
    assert not runfiles.database_path(run).exists()
    copy = runfiles.write_json(run, "ids.json", {"a": 1})
    assert stat.S_IMODE(copy.stat().st_mode) == 0o400
    assert stat.S_IMODE(runfiles.database_path(run).stat().st_mode) == 0o600
    copy.unlink()
    assert runfiles.is_sealed(run, "ids.json")
    assert runfiles.read_json(run, "ids.json") == {"a": 1, "run_id": run.run_id}
```

  Further tests, one behavior each:
  - A run that stores only `syft.json`, or only uses `scratch`, has no database.
  - Two processes storing different keys at once in a run with no database both succeed, and both keys read back.
  - A second `write_json` of a key is refused; `force=True` replaces it; it is refused with `force=True` once a derived document is stored; and `profile.json` is refused once the run's `chaos-plan.json` file exists.
  - The database is a symlink: refused, and the link's target is untouched.
  - `run.json` in the database names another run, or another target: refused.
  - `user_version` 3: the error contains `update the plugin or start a new run`.
  - An empty file at the database path (a crash's leftover): the next store fills it.
  - Review Focus 1: a lock held by another connection (monkeypatch the wait constant to 0.1).
  - In a git repository that does not ignore `.local/`, the first store prints one JSON `note` on stderr and the second prints none; with `.local/` ignored, neither does.
  - In `tests/test_chaos_cli.py`, replace `test_a_failed_plan_write_unseals_the_profile_this_invocation_sealed` with `test_a_failed_plan_write_keeps_the_profile`: the profile stays sealed, `--profile staging` again exits 2 and says to omit `--profile`, and a run without it succeeds. Delete `test_a_failed_plan_write_keeps_the_profile_when_a_plan_already_exists` and `test_a_failing_unseal_does_not_replace_the_plan_write_error`: the cleanup they cover is gone.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_run_database.py`. Expected: failures naming `is_stored`.
- [ ] **Step 3: Implement.** One private function opens the database for reading and writing alike:
  - To create: `os.open` with `O_CREAT | O_RDWR | O_NOFOLLOW` and mode 0600, check it is a regular file, close it, then connect. To read: a missing or empty file means nothing is stored.
  - `sqlite3.connect(str(path), timeout=..., isolation_level=None)`, never read-only (that cannot roll back a crashed writer's journal), then `PRAGMA trusted_schema = OFF`.
  - To store: `BEGIN IMMEDIATE`; if there are no tables, create the table, insert `run.json` and set `user_version`; check the manifest; apply the freeze check where it applies today; insert or replace; commit; then write the copy.
  - Always close the connection: `with connection` does not.
  - `_check_unfrozen` asks the open transaction about stored keys, and the file system about others.
  - `LAYOUT = 2`.
  - `chaos_plan.py`: the profile check uses `is_sealed`, and the `except BaseException` block that unlinks the profile goes.
- [ ] **Step 4: Update existing tests.** `foreign()` must plant another run's document in the database. Tests that corrupt a sealed stored file use `plant`. Tests that un-seal a contract by unlinking its file use `plant(run, key, None)`: `test_chaos_cli.py:204`, `test_depgraph_run.py:113`, `test_dependency_report.py:165`, `test_resilience_evidence.py:321`, `test_pkggraph_run.py:183`, `test_contract_refs.py:557`, `test_runfiles_core.py:613`, `test_resilience_check.py:545`. Tests that plant a layout number (`test_runfiles_lifecycle.py:246, 356, 376-378, 1512`) use `runfiles.LAYOUT` for ours and 99 for a foreign one. Keep each test's assertion; delete one only when its subject no longer exists (such as a sealed stored file that is a symlink), and list each deletion in the commit message.
- [ ] **Step 5: Regenerate the copies and run the done gate.** Expected: all pass.
- [ ] **Step 6: Commit** `feat(discover)!: store run contracts in a SQLite database (#211)`

---

### Task 2: Join a run whose directory is gone

**Files:**
- Modify: `scripts/runfiles.py` (`join_run`, `_run_verb`, `_emit_run`) and copies
- Test: `tests/test_run_database.py`

**Interfaces:**
- Consumes: Task 1.
- Produces: `join_run` with the same signature; `join` output gains `"database": <path or null>`. `open` output is unchanged.

- [ ] **Step 1: Write the failing tests.** Each stores documents, then deletes the run directory with `shutil.rmtree(run.directory)`:
  - Joining by id restores the manifest and every copy; `load_run(run_id)` works afterwards; `read_json` returns the same document.
  - `latest` finds the run, and still honors `need`, `lacks` and `kinds`.
  - `latest` prefers a newer run that is only in the database to an older one in the temp directory, and the reverse.
  - Two joins of the same deleted run at once both succeed.
  - Joining an id that is in neither place gives today's "start a new run" error.
  - A `--ref` run is found by `latest` with that ref and not without it, and is restored with its ref; its `scan_root` does not exist; `read_json` works.
  - `join` prints the database path; for a run with nothing stored it prints null.
  - The `path` command writes a missing copy again and prints its path.
  - Review Focus 2 and Review Focus 3.
- [ ] **Step 2: Run them.** Expected: "has no manifest" failures.
- [ ] **Step 3: Implement.** One loop over the union of run ids found in `<root>/runs` and in `.local/runs`, newest first; ask `local_dir` once per call. Restoring creates the directory (0700), writes the stored `run.json` body as the manifest, then writes the missing copies. A database is used only when its manifest names the id in its file name and the resolved target.
- [ ] **Step 4: Regenerate the copies and run the done gate.**
- [ ] **Step 5: Commit** `feat(discover): join a run from its database after its directory is gone (#211)`

---

### Task 3: Revise a stored contract

**Files:**
- Modify: `scripts/runfiles.py` and copies; `discover/scripts/validate.py`; `discover/scripts/resilience_check.py`; `discover/scripts/depgraph.py`; `report/scripts/project_report.py` (`_check_summaries` already takes the draft first: keep that)
- Modify: `discover/skills/synthesize/SKILL.md` (lines 112-145), `discover/skills/journeys/SKILL.md` (lines 66-69)
- Test: `tests/test_run_database.py`, `tests/test_depmodel_validate.py`, `tests/test_depgraph_run.py`

**Interfaces (produces):**
- `revise(run: Run, key: str) -> Path`, and the command `runfiles.py revise [target] --run <id> <key>`, which prints the draft's path.
- `seal` replaces a stored document when a draft of it exists and nothing derived from it does.

- [ ] **Step 1: Write the failing tests:**
  - `revise` writes a draft equal to the stored document; editing and sealing it changes `read_json`, refreshes the copy and removes the draft.
  - Refused: a key that is not stored (command form exits 2), a key with a draft already, a key with a stored derived document, `synthesis.json` once a chaos plan file exists.
  - A derived document stored between `revise` and `seal`: `seal` refuses and the stored document is unchanged.
  - `validate.py discovery` with a stored envelope and an invalid revision reports the revision's errors, and the stored one stays. `resilience_check.py` does the same.
  - Review Focus 4: `depgraph.py` exits 2 naming the envelope that has an unsealed draft, whether or not it is also stored.
- [ ] **Step 2: Run them.** Expected: `revise` is not defined.
- [ ] **Step 3: Implement.** The checkers look for a draft first, then the stored document.
- [ ] **Step 4: Rewrite the two skill steps** as: `runfiles.py revise`, edit the printed draft, then the validator that seals it. The step in `synthesize` that corrects a malformed `scan` in "the saved envelope" uses the same three steps.
- [ ] **Step 5: Regenerate the copies and run the done gate.**
- [ ] **Step 6: Commit** `feat(discover): revise a sealed contract explicitly (#211)`

---

### Task 4: Move the callers off files

**Files:**
- Modify: every script that `rg -n 'sealed_path\(' --glob '*/scripts/**/*.py' --glob '!**/runfiles.py' .` lists with a stored key, in `discover`, `report`, `test-integration` and `test-api-workflows`
- Modify: `report/scripts/runreport/summaries.py`
- Test: `tests/test_runfiles_structure.py`, `tests/test_openapi_arazzolint.py`, `tests/test_run_report_summaries.py`

**Interfaces:** Consumes `is_sealed`, `read_json` and `read_sealed_bytes` from Task 1. Produces nothing new.

- [ ] **Step 1: Write the failing tests:**
  - Structure: one regular expression over the plugin scripts other than `runfiles.py`; `sealed_path(...)` is never followed directly by `.exists`, `.is_file`, `.unlink` or `.read_`, for any key. No test of the test.
  - The report uses the stored `summaries.json` when its copy is missing or altered.
  - Arazzo: replace `test_a_failed_forced_run_removes_the_previous_findings_file` with `test_a_failed_forced_run_keeps_the_previous_findings`: exit 2, no `findings_file` on stdout, earlier findings unchanged.
- [ ] **Step 2: Run them.** Expected: the structure test lists today's callers.
- [ ] **Step 3: Change the callers.** `load_summaries` takes the text from `read_sealed_bytes`, not a path. The expression misses results held in a variable, so convert these by hand: `validate.py:329`, `resilience_check.py:49`, `arazzo_lint.py:365, 388`, `project_report.py:101, 109`.
- [ ] **Step 4: Run the done gate.**
- [ ] **Step 5: Commit** `refactor: read stored contracts only through the resolver (#211)`

---

### Task 5: The SQL views and their contract

**Files:**
- Modify: `scripts/runfiles.py` (the view definitions, created with the table) and copies
- Create: `discover/references/contracts/run-database.md`
- Test: `tests/test_run_database_views.py`

**Interfaces (produces):** the seven views with exactly the columns in the spec's table. Sources:

| View | Source |
|---|---|
| `components` | `synthesis.json` `components[]` |
| `dependencies` | `synthesis.json` `inventory.categories.*.dependencies[]`; `category` is the key |
| `evidence` | `evidence[]` of both of the above |
| `edges` | `synthesis.json` `graph.edges[]` (`from`, `to`) |
| `health_conditions` | `synthesis.json` `health[].conditions[]`; `expected_value` is `expectation.value` |
| `findings` | `resilience.json` `findings[]`; `proposed` is 0 or 1 |
| `handling` | `resilience.json` `findings[].handling[]`; `cite` is its `evidence` |

- [ ] **Step 1: Write the failing tests:**
  - Store the two example contracts from `discover/references/contracts/examples/`. For each view, select its columns by name and compare the row count and one row with literals written in the test.
  - With nothing but `ids.json` stored, every view returns no rows and no error.
  - Every fenced `sql` block in `run-database.md` runs and returns at least one row on the examples.
  - In `tests/test_runfiles_python_floor.py`, extend the existing test that seals `stack.json` to query every view under `/usr/bin/python3`.
- [ ] **Step 2: Run them.** Expected: `no such table: components`.
- [ ] **Step 3: Implement** with `json_each` and `json_extract`.
- [ ] **Step 4: Write `run-database.md`:** where the file is, that `join` prints its path, the table, `run.json`, the version rule from the spec, the views, and three queries: gaps with their dependency's name and category; what each component depends on, by name; dependencies with a health condition and no timeout handling.
- [ ] **Step 5: Regenerate the copies and run the done gate.**
- [ ] **Step 6: Commit** `feat(discover): query a run's contracts with SQL views (#211)`

---

### Task 6: Record it, and prove it on this repository

**Files:**
- Create: `docs/adr/0005-run-contracts-in-sqlite.md`
- Modify: `docs/ARCHITECTURE.md`, `README.md` if it describes run files, `discover/references/running-discovery.md`, and the `SKILL.md` files of `discover:resilience`, `discover:dependency-report` and `report:project`
- Test: `tests/test_runfiles_pipeline.py`

- [ ] **Step 1: Write the pipeline test:** run the existing scripted pipeline through `dependency_report.py`, delete the run directory, join with `latest`, and render again. Expected: the second page equals the first.
- [ ] **Step 2: Write ADR-0005.** Label Eric's four decisions of 2026-12-28 as human decisions, and the rest as the design agent's calls. Say what it replaces in ADR-0004: call 1 (where contracts live, and that they are no longer pruned) and call 3 (how run files are read). Add a one-line pointer to it at the top of ADR-0004.
- [ ] **Step 3: Correct the docs.** `rg -n -i 'nothing is written|never in the target|written into the target|sealed file' --glob '*.md' --glob '!docs/superpowers/**' .` lists the candidates. Each must now be true: discovery writes `.local/runs/`, and nothing else new. Name `revise`, and say that files in the run directory are read-only copies.
- [ ] **Step 4: Run the done gate.**
- [ ] **Step 5: Commit** `docs: record the run database decision (#211)`
- [ ] **Step 6 (main session, not a subagent):** run the branch's `dependency-model --html` on this repository, delete its run directory, join with `latest`, render again, and run the three documented queries on the real database. Report the results.

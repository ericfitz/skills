# Report Deferred Findings (#146) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close every checklist item of GitHub issue #146: the review findings deferred from the unified run report (#144).

**Architecture:** No new module and no new contract. Seven tasks, each owning a mostly disjoint set of files in the `report` plugin (`report/scripts/project_report.py`, `report/scripts/runreport/*.py`, `report/skills/*/SKILL.md`), two `test-integration` skill files, `README.md` and the tests under `tests/`. Tasks run **serially, in order**: Tasks 4 and 5 both change the rendered page (and share `assets.py`, `system.py`, `html.py` and one pinned digest), Task 5 consumes one method Task 3 adds, and Task 6 documents behavior Tasks 1, 2, 3 and 5 introduce.

**Tech Stack:** Python 3.11+, `uv run --script` (PyYAML declared in the script header), pytest, ruff. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-04-unified-run-report-design.md` (approved, frozen). Previous plan: `docs/superpowers/plans/2026-12-04-unified-run-report.md`.

**Branch:** `fix/146-report-deferred-findings` (already checked out). Never open a pull request.

## Global Constraints

Every task's requirements include this section. A task's implementer sees only that task and this section.

**Repo rules**

- Run everything with `uv run`; never call `python`, `pytest` or `ruff` directly. ruff is the only linter and formatter. Tests live in the flat `tests/` directory. American English everywhere.
- The Bash tool runs zsh. Search with `rg PATTERN <path>` (always give a path). Anything beyond a one-liner goes in a script file outside the repo, run with `bash` and `set -euo pipefail`.
- **The gate.** Before every commit, whatever the task changed, run all five checks from your checkout root, all passing, and show the output: `uv run ruff check .`, `uv run ruff format --check .`, `uv run pytest -q`, `uv run scripts/gen_codex_manifests.py --check`, `bash scripts/verify-marketplace.sh`. A subset is not done.
- Work in whatever checkout you were given (it may be a worktree). Never hard-code a checkout path: scripts in this plan take the checkout root as their first argument.
- Stage only the files the task names. End each commit message with the attribution lines your session's instructions give.
- A bug fix needs a regression test that fails before the fix and passes after it: write the test first, run it, and report the failing result, then the passing one. Tests marked **(pins existing behavior; no red phase)** already pass today: do not invent a failure for them.
- After fixing a pattern, search for other instances of it (`rg`) and fix or list them in your report.
- `report/scripts/runreport/contractrefs.py` must stay byte-identical to `discover/scripts/contractrefs.py` (`tests/test_run_report_inputs.py:47-49`). Never edit it.
- Nothing in the `report` plugin runs discovery, reads the target repository's source, or searches for inputs. No `style="..."` attribute anywhere on the page; colors come from classes. No `http://` or `https://` in any `src` or `href`.

**Decisions**

- **[Eric]** The report file's mode follows the process umask (usually `0644`), not the `0600` that `tempfile.NamedTemporaryFile` gives incidentally.
- **[Eric]** No version bump of any plugin or contract. No task edits a `plugin.json`, `marketplace.json`, a `*.schema.json` or `docs/ARCHITECTURE.md`. If a step seems to need one, stop and report.
- **[Eric]** Every item is fixed or closed with a reason; nothing is deferred again.
- **[agent]** Local design choices made by this plan. Do not change them silently; report a disagreement instead.
  1. A `--schema` path is opened and parsed for every `--input`, even when it cannot be applied (Arazzo, unrecognized input). An unreadable schema is exit 2. This reverses the behavior `tests/test_run_report_inputs.py:323-326` pins today, and narrows gap 11 of the #144 plan ("an unrecognized input ... degrade"): the unrecognized input still degrades, but a schema path that cannot be read no longer does.
  2. A `.md` input not named `journeys.md` is a journeys document when its last fenced `json` block carries the journeys contract's required keys. `journeys.md` itself stays strict.
  3. `--check-summaries` with a missing or unreadable summaries file stays exit 1 (it is the file being checked). It is now tested and documented.
  4. The opt-in traceback variable is `RUN_REPORT_TRACEBACK`.
  5. The inline script gains one behavior: it opens a closed `<details>` that holds the target of a followed link. The #144 plan said the script "only manages open drawers"; that sentence no longer holds. The page stays complete with JavaScript off.
  6. A summary keyed by a trimmed journey is dropped and listed as replaced, not rendered.
  7. A route-map track takes the cluster color of the dependent journey (the one whose `depends_on` names the other). The dependency graph has no clusters and stays neutral.
  8. `tests/fixtures/exposure/gate_skills.json` is not changed (Task 7 explains why and pins the intent).
  9. A new test (Task 6) makes prose line width in three `SKILL.md` files a standing check, so an unwrapped insertion fails `pytest` from now on.
  10. `report:project` never opens a `summaries.json` it did not write in this session; it writes `<report file stem>.summaries.json` beside it instead.

**Literals shared across tasks** (use them verbatim)

- Exit codes of `report/scripts/project_report.py`:

  | Exit | When | Output |
  |---|---|---|
  | 0 | The report was written; or, with `--check-summaries`, the summaries file is valid | stdout |
  | 1 | Only with `--check-summaries`: the summaries file is missing, unreadable, not JSON or schema-invalid | one `{"errors": [...]}` JSON line on stderr |
  | 2 | A usage error; or an input, schema, OpenAPI file or destination that is unreadable or invalid. Nothing was written | one `{"error": "..."}` JSON line on stderr |

- Environment variable `RUN_REPORT_TRACEBACK`: when set to anything other than the empty string or `0`, the Python traceback of an exit-2 error raised while loading or rendering is printed to stderr before the JSON error line. The JSON object stays the last line.
- Reading-flow wording of `runreport.system.shown()`: key absent `not supplied`; value `null` `no value recorded`; empty list `none recorded`.
- JSON pointers shown in a raw-data control are RFC 6901: `""` for the whole document, else `/token/token...` with `~` written `~0` and `/` written `~1`. A control that aggregates several records shows the pointers joined by `", "` (for example `/cells/0, /cells/2`).
- CSS classes: cluster colors `c0` to `c7` and `cu` (unclustered), defined at `report/scripts/runreport/assets.py:30-38`; `station`, `track`, `back`; `access-allowed`, `access-denied`, `access-conditional`, `access-unknown`, `access-other`; `pill flag`.
- Diagnostic lines are `"<file name>:<json path>: <message>"`, with the path written like `$.workflows[1].dependsOn[0]`. A path under OpenAPI `paths` quotes the key with `repr`: `$.paths['/orders/{id}'].get`.
- Source notes (`Bundle.notes`) added by Task 2: `"<input name>: schema <schema name> was not applied; the input was not recognized"` and `"<input name>: schema <schema name> was not applied; Arazzo is read structurally, without a schema"`.

**The pinned page digest**

`tests/test_run_report_whole.py:23` (`PINNED_FULL_SHA256`) is the SHA-256 of the full-fixture page. Any change to the rendered page breaks `test_render_is_deterministic_and_pinned`; its failure message prints the new digest.

- Tasks 4 and 5 change the page: after all other tests pass, replace the constant with the printed digest, and say so in the report.
- Tasks 1, 2, 3, 6 and 7 must **not** change the page for the full fixture. If the digest changes in one of them, that is a regression: find the cause, do not re-pin.

**Names**

- Package `report/scripts/runreport/` (import name `runreport`); CLI `report/scripts/project_report.py`.
- Test preamble (already in every `tests/test_run_report_*.py`): `REPO = Path(__file__).resolve().parents[1]`, then `sys.path.insert(0, str(REPO / "report" / "scripts"))` and `sys.path.insert(0, str(Path(__file__).resolve().parent))`.
- Fixture helpers in `tests/run_report_fixtures.py`: `FULL`, `SUMMARIES`, `SCHEMAS`, `copy_full(dest, names=None)`, `pairs(directory, names=None)`, `Document(html)` (with `.section(title)`, `.by_id(id)`, `.ids()`, and `Element.all(tag)`, `.text`, `.classes`, `.attrs`), `render(tmp_path, names=None, summaries=None, openapi="openapi.json", title=None)`.
- The full fixture (`tests/fixtures/run_report/full/`): kept journeys `J1`, `J2`, `J4`; trimmed `J3`; clusters `C1` (J1, J2, J3) and `C2` (J4); `J2` and `J4` depend on `J1`; workflows `J1`, `J2-cancel-order`, `J2-cancel-failure`, `health-probe`; five OpenAPI operations, two uncovered.

---

### Task 1: CLI and report file: mode, traceback, exit-code tests

**Closes:** "Report file is written mode 0600"; "The last-resort exit-2 handler drops the traceback"; "`--check-summaries` exit code when the summaries file is missing; unknown-flag tests".

**Files:**
- Modify: `report/scripts/runreport/output.py:27-40` (`write_report`)
- Modify: `report/scripts/project_report.py:44-55` (`_parser`), `:95-114` (the `try` block of `_run`)
- Test: `tests/test_run_report_cli.py`, `tests/test_run_report_hardening.py`

**Verified today**

- `write_report` uses `tempfile.NamedTemporaryFile`, so the report is `0600` under umask `022` (measured).
- `project_report.py:113-114` turns any unexpected exception into `{"error": "unexpected <Type>: <message>"}` and discards the traceback.
- `--check-summaries` with a missing summaries file exits 1 with `{"errors": ["$: cannot read summaries: ..."]}` (`runreport/summaries.py:50-53`, `project_report.py:96-101`). No test covers it.
- `--bogus` and `--no-open` exit 2 with `{"error": "usage: unrecognized arguments: ..."}` (`project_report.py:23-27`). No test covers an unknown flag.

**Behavior changes**

1. `write_report` creates its temporary file with `os.open`, so the kernel applies the umask:

   ```python
   def write_report(output: Path, html: str, input_paths: list[Path]) -> None:
       """Atomically replace the requested report, preserving inputs and the old output. Mode follows the umask."""
       output = resolve_destination(output, input_paths)
       temporary = output.with_name(f".{output.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
       created = False
       try:
           # os.open applies the process umask to 0o666; tempfile would force 0o600.
           descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
           created = True
           with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
               stream.write(html)
           os.replace(temporary, output)
       finally:
           if created:
               temporary.unlink(missing_ok=True)
   ```

   Drop the `tempfile` import; add `secrets`. State, for the report: a second run replaces the file and resets its mode to the umask default (an earlier `chmod` is not preserved); overlapping runs use distinct temporary names and the last `os.replace` wins; a run killed mid-write leaves one `.<name>.<pid>.<hex>.tmp` file that nothing reads (as `NamedTemporaryFile` did).
2. In `_run`, both `except` clauses call a new helper before `_fail`:

   ```python
   def _traceback_wanted() -> bool:
       return os.environ.get("RUN_REPORT_TRACEBACK", "") not in ("", "0")
   ```

   When it is true, `traceback.print_exc(file=sys.stderr)` runs first, so the JSON error stays the last stderr line. Usage errors (argparse) never print a traceback.
3. `_parser` passes `epilog=` and `formatter_class=argparse.RawDescriptionHelpFormatter`. The epilog states the three exit codes (the table in Global Constraints, as plain text) and the sentence `Set RUN_REPORT_TRACEBACK=1 to print the traceback of an exit-2 error to stderr before the JSON error line.` The epilog must contain no `--flag` that the parser does not define (`tests/test_report_skills.py:63-72` reads the help text).
4. No change to exit codes.

**Tests**

In `tests/test_run_report_cli.py`:

- `test_report_mode_follows_the_umask`, parametrized `[(0o022, 0o644), (0o077, 0o600), (0o002, 0o664)]`: `old = os.umask(mask)` in a `try`/`finally` that restores it; render `stack.json` only; assert `stat.S_IMODE(out.stat().st_mode) == expected`. Fails today for `0o022` and `0o002`.
- `test_rerun_resets_the_mode_of_an_existing_report`: write `out` first with mode `0o600`, set umask `0o022`, render, assert `0o644`. Fails today.
- `test_check_summaries_with_a_missing_file_exits_1` **(pins existing behavior; no red phase)**: `--summaries <tmp>/missing.json --check-summaries` returns 1; `json.loads(stderr)["errors"][0]` contains `cannot read summaries`; nothing is created in `tmp_path`.
- `test_unknown_flags_exit_2`, parametrized `["--bogus", "--no-open", "--schema-dir"]` **(pins existing behavior; no red phase)**: appended to a valid render command, returns 2; stderr is one line; `json.loads(...)["error"]` contains `unrecognized arguments`; the output file does not exist.
- `test_help_states_exit_codes_and_the_traceback_variable`: `cli.main(["--help"]) == 0`; stdout contains `RUN_REPORT_TRACEBACK`, `Exit 1` and `Exit 2` (write the epilog so these substrings appear). Fails today.

In `tests/test_run_report_hardening.py`:

- Add to both `tests/test_run_report_cli.py` and `tests/test_run_report_hardening.py` a module-level autouse fixture, so no error-path test depends on the caller's environment (several parse stderr as a single JSON object):

  ```python
  @pytest.fixture(autouse=True)
  def _no_traceback_variable(monkeypatch):
      monkeypatch.delenv("RUN_REPORT_TRACEBACK", raising=False)
  ```

  The tests below set the variable with `monkeypatch.setenv` after it.
- `test_traceback_is_printed_only_when_asked`, parametrized over the variable's value `[None, "", "0", "1", "yes"]` (`None` means unset): same setup as the test above (`build_model` monkeypatched to raise `TypeError("unexpected")`). Always: exit 2 and the last stderr line parses as JSON with `unexpected` in `error`. For `None`, `""`, `"0"`: stderr is exactly one line. For `"1"`, `"yes"`: stderr contains `Traceback (most recent call last)` and `TypeError: unexpected` before that last line. Fails today for `"1"` and `"yes"`.
- `test_traceback_also_covers_expected_input_errors`: with the variable `1` and a nonexistent `--input x.json`, exit 2, stderr contains `Traceback` and its last line is the JSON error. Fails today.

**Steps**

- [ ] **Step 1:** Write the tests above. Run `uv run pytest -q tests/test_run_report_cli.py tests/test_run_report_hardening.py`. Expected: the tests marked "Fails today" fail; the two "pins existing behavior" tests pass.
- [ ] **Step 2:** Implement the three changes.
- [ ] **Step 3:** Run the same command. Expected: PASS. `test_atomic_write_failure_preserves_output` must still pass unchanged (it checks that the temporary file sits in the output's directory and is removed on failure).
- [ ] **Step 4:** Run the gate (all five checks). The pinned digest must be unchanged.
- [ ] **Step 5:** Commit: `git add report/scripts/runreport/output.py report/scripts/project_report.py tests/test_run_report_cli.py tests/test_run_report_hardening.py` and `git commit -m "fix(report): report mode follows the umask; opt-in traceback; pin exit codes (#146)"`.

---

### Task 2: Input loading: schema paths, journeys documents by content, duplicate diagnostics

**Closes:** "`--schema` on an Arazzo or unrecognized input is never opened"; "A journeys doc not named `journeys.md` is unrecognized"; "Duplicate journey ids are reported twice"; "private `_doc_personas()` call".

**Files:**
- Modify: `report/scripts/runreport/inputs.py` (`Bundle._doc_personas` at `:167`, `_check` at `:284-307`, `_load_one` at `:320-348`, `load_bundle` at `:360-383`, `_add_notes` at `:386-392`, `_diagnostics` at `:443-447`)
- Modify: `report/scripts/runreport/model.py:109` (one call site of the renamed method)
- Test: `tests/test_run_report_inputs.py`; one parametrize in `tests/test_run_report_cli.py:68-88`

**Verified today**

- `_load_one` returns before touching `spec.schema` for an Arazzo file (`inputs.py:339-340`), for a file with an unlisted suffix (`:325-326`) and for unrecognized YAML or JSON (`:341`, `:347`). Measured: `--input shop.arazzo.yaml --schema /nonexistent.json` exits 0. `tests/test_run_report_inputs.py:323-326` asserts this for an unrecognized file.
- `inputs.py:325` rejects any `.md` whose name is not `journeys.md`. Measured: a copy of the fixture named `customer-journeys.md` is listed as unrecognized, so no workflow links to a journey. `test-api-workflows:arazzo` hands "the journeys doc", whose path is configurable.
- A duplicated candidate id yields two lines (measured): `journeys.json:$.candidates[4].id: duplicate journey identifier 'J1' (first at $.candidates[0].id)` from `inputs.py:446-447`, and `journeys.json:$.candidates[4].id: duplicate journey id 'J1'` from `contractrefs.journey_errors` (`contractrefs.py:134-135`), called at `inputs.py:463-465`.
- `model.py:109` calls the private `bundle._doc_personas()` from another module.
- `inputs.py:388`, `:390` and `:392` hard-code `journeys.md`, `journeys.json` and `synthesis.exposure.json` in the notes.

**Behavior changes**

1. **Every schema path is opened.** `_load_one` starts with `schema_doc = _load_schema(spec.schema) if spec.schema is not None else None`, before the suffix check. `_check` takes the loaded document and the path (`_check(kind, name, data, schema_path, schema_doc)`) and no longer loads it; `base_dir` stays `schema_path.resolve().parent`. An unreadable, non-JSON or non-object schema raises `ReportInputError` (exit 2) for every input, whatever its kind.
2. **A schema that cannot be applied is noted.** `load_bundle` appends one line to `bundle.notes`, after the lines `_add_notes` writes, for each input that was given a schema and is unrecognized or Arazzo. Use the two note strings in Global Constraints (`<input name>` is `spec.path.name`, `<schema name>` is `spec.schema.name`). The Arazzo input stays `validated=False`.
3. **Journeys documents by content.** In `_load_one`, a `.md` file is read whatever its name:
   - named `journeys.md`: unchanged (the last fenced `json` block is required; a missing, empty or unterminated block is an error);
   - any other name: a journeys document only when `_last_json_block` succeeds and the result is a mapping carrying every key in `SIGNATURES["journeys-doc"]`. Any other outcome (no block, unterminated or empty block, invalid JSON, not a mapping, a key missing) returns the path as unrecognized without raising. Once recognized it goes through `_check` like `journeys.md`.

   Consequence to state in the report: a `.md` input that does not exist is now exit 2 (`cannot read input`), as a missing `.json` or `.yaml` input already is.
4. **Notes name the files actually used.** `_add_notes` builds its three strings from `bundle.inputs[...].name`: `f"journeys: using {doc.name} (confirmed); {plain.name} supplies trimmed candidates only"`, `f"personas: using the personas embedded in {doc.name} (confirmed)"`, `f"synthesis: using {exposure.name}"`. With the fixture's file names the strings are unchanged.
5. **Duplicate journey ids once.** Delete the `_identifier_diagnostics(journeys.get("candidates"), ...)` call and the `diagnostics.extend(dup)` after it (`inputs.py:446-447`). `contractrefs.journey_errors` keeps reporting the duplicate. Do not edit `contractrefs.py`.
6. **Public accessor.** Rename `Bundle._doc_personas` to `Bundle.embedded_personas` (same body; docstring "The personas embedded in the journeys document block, else None."). Update its four call sites: `inputs.py:193`, `:389`, `:443` and `model.py:109`. `rg -n "_doc_personas" report tests` must print nothing afterward.

**Tests** (in `tests/test_run_report_inputs.py` unless stated)

- Replace `test_schema_for_an_unrecognized_file_is_ignored` with:
  - `test_a_schema_path_must_be_readable_for_every_input`, parametrized over three inputs written into `tmp_path`: the fixture `shop.arazzo.yaml`, `extra.json` (`{"a": 1}`), `notes.txt`. `load_bundle([InputSpec(path, tmp_path / "does-not-exist.json")])` raises `ReportInputError` matching `does-not-exist\.json: cannot read input`. Fails today.
  - `test_a_schema_that_cannot_be_applied_is_noted`: `shop.arazzo.yaml` and `extra.json`, each with `SCHEMAS["stack.json"]`. Loads; `bundle.inputs["arazzo"].validated is False`; `bundle.unrecognized` names `extra.json`; `bundle.notes` equals the two note strings in input order. Fails today.
- In `tests/test_run_report_cli.py`, add two cases to the parametrize of `test_invalid_input_exits_2_and_preserves_output`: `"bad-schema-arazzo"` (`--input <full>/shop.arazzo.yaml --schema <full>/nope.schema.json`) and `"bad-schema-unrecognized"` (write `<full>/extra.json`, then `--input` it with the same missing schema). Both exit 2 with the previous output preserved. Fail today (exit 0).
- `test_journeys_doc_is_recognized_under_any_name`: copy `FULL / "journeys.md"` to `tmp_path / "customer-journeys.md"`; load it with `SCHEMAS["journeys.md"]`. `bundle.inputs["journeys-doc"].name == "customer-journeys.md"`, `validated is True`, `bundle.unrecognized == []`. Then load it with `journeys.json` and `personas.json`: `bundle.notes` contains `journeys: using customer-journeys.md (confirmed); journeys.json supplies trimmed candidates only` and `personas: using the personas embedded in customer-journeys.md (confirmed)`. Fails today.
- `test_renamed_journeys_doc_links_workflows`: `build_model(load_bundle([InputSpec(tmp_path / "customer-journeys.md"), InputSpec(tmp_path / "shop.arazzo.yaml")]))`; `{w.workflow_id: w.journey_id for w in model.workflows}` equals `{"J1": "J1", "J2-cancel-order": "J2", "J2-cancel-failure": "J2", "health-probe": None}`. Fails today (every value is `None`).
- `test_other_markdown_stays_unrecognized`, parametrized over file bodies **(guards the new branch; passes today)**: no fenced block; a fenced `yaml` block only; a `json` block holding `{"a": 1}`; a `json` block holding `[1]`; a `json` block holding `{not json`; an unterminated `json` block. Each, written as `notes.md`, is listed in `bundle.unrecognized` and raises nothing.
- `test_a_recognized_renamed_doc_is_still_validated`: `customer-journeys.md` whose block is `{"contract_version": "9.9.9", "candidates": [], "sources_read": []}` raises `ReportInputError` matching `customer-journeys\.md:\$\.contract_version: unsupported version`. Fails today.
- `test_duplicate_journey_id_is_reported_once`: append a copy of `candidates[0]` to `journeys.json`; exactly one diagnostic contains both `duplicate` and `'J1'`. Fails today (two).
- Existing tests that must keep passing unchanged: `test_unrecognized_inputs_are_listed` (`other.md` with `# hi` stays unrecognized), `test_journeys_doc_block_rules`, `test_journeys_doc_wins_and_keeps_trimmed_from_json`, `test_synthesis_exposure_is_preferred`.

**Steps**

- [ ] **Step 1:** Write the tests. Run `uv run pytest -q tests/test_run_report_inputs.py tests/test_run_report_cli.py`. Expected: the "Fails today" tests fail.
- [ ] **Step 2:** Implement changes 1 to 6.
- [ ] **Step 3:** Run the same command, then `rg -n "_doc_personas" report tests` (no output). Expected: PASS.
- [ ] **Step 4:** Run the gate (all five checks). The pinned digest must be unchanged.
- [ ] **Step 5:** Commit: `git add report/scripts/runreport/inputs.py report/scripts/runreport/model.py tests/test_run_report_inputs.py tests/test_run_report_cli.py` and `git commit -m "fix(report): open every schema path, recognize a journeys doc by content, report duplicate journey ids once (#146)"`.

---

### Task 3: Arazzo and OpenAPI reading: decoding, malformed path items, duplicates, workflow steps

**Closes:** "apis: percent-decoding of path keys; non-mapping path items; duplicate operationId/workflowId disambiguation; `read_operations` noise"; "A `workflowId`-only Arazzo step is listed as an unknown operation with an empty name"; "untested diagnostics (Task 5)".

**Files:**
- Modify: `report/scripts/runreport/apis.py` (`Step` at `:28-32`, `Coverage` at `:46-58`, `read_operations` at `:65-79`, `read_workflows` at `:124`, `_path_target` at `:140-148`, `coverage` at `:151-176`)
- Modify: `report/scripts/runreport/model.py` (`_index_workflows` at `:152-170`, `_dangling` at `:255-262`, `build_model` at `:265-276`)
- Modify: `report/scripts/runreport/plans.py:184-214` (Arazzo table and the unknown-steps list)
- Test: `tests/test_run_report_apis.py`, `tests/test_run_report_model.py`, `tests/test_run_report_system.py`

**Verified today** (each measured with a probe)

- `_path_target("x#/paths/~1orders~1%7Bid%7D/get")` returns `("/orders/%7Bid%7D", "get")`: a percent-encoded fragment (required by RFC 6901 section 6 for `{` and `}`) never matches, so the step is listed as unknown.
- `read_operations` skips a non-mapping path item silently (`apis.py:71-72`), counts `get: null` and `post: "s"` as operations (`:76-78`), and counts a method under an `x-` key of `paths` as an operation.
- `coverage` builds `by_id` with a dict comprehension (`apis.py:152`), so with a duplicated `operationId` the last operation wins silently, and both read the same in any list.
- A step with only `workflowId` (Arazzo allows a step to invoke another workflow) and a step naming nothing both produce `("w", "<step>", "")` in `unknown_steps` (`apis.py:167`); `plans.py:211` then renders an empty `<code></code>`.
- A duplicated `workflowId` keeps the first for anchors (`model.py` `_add`) and draws two table rows that read the same; nothing reports it.
- `model._dangling` checks ten reference kinds; `tests/test_run_report_model.py` covers four (`links[].dependency_id`, `scenarios[].journey_id`, `scenarios[].requirement_ids[]`, a requirement-axis `coverage_gaps[].id`).

**Behavior changes**

`apis.py`:

1. `Step` gains a fourth field, `workflow_ref: str | None = None`, filled by `read_workflows` from the step's own `workflowId` (string only).
2. `read_operations(spec, name, diagnostics: list[str] | None = None)`. When `diagnostics` is given, lines are appended to it; the return value is still the operation list. For each key of `paths`, in order:
   - starts with `x-`: skipped silently (a specification extension);
   - does not start with `/`: skipped, `"{name}:$.paths[{key!r}]: not a path (keys start with '/'); skipped"`;
   - value is not a mapping: skipped, `"{name}:$.paths[{key!r}]: expected object; path item skipped"`;
   - value has a string `$ref` and none of the eight method keys: `"{name}:$.paths[{key!r}]: path item is a $ref, which is not followed; its operations are not counted"`;
   - a method key whose value is not a mapping: not an operation, `"{name}:$.paths[{key!r}].{method}: expected object; operation skipped"`;
   - an `operationId` already seen: the operation is still returned, plus `"{name}:$.paths[{key!r}].{method}.operationId: duplicate operationId {id!r} (first at {METHOD} {path}); a step naming it is matched to the first"`.
3. `coverage`: `by_id` keeps the **first** operation for an `operationId`. A step with `workflow_ref` set and neither `operation_id` nor `operation_path` is skipped: it is neither covered nor unknown. A step naming none of the three stays in `unknown_steps` with `""`.
4. `_path_target` becomes `_path_targets(operation_path) -> list[tuple[str, str]]`: the fragment is percent-decoded with `urllib.parse.unquote` first, then split and unescaped as today (`~1` then `~0`); the undecoded reading follows as a second candidate when it differs. `coverage` uses the first candidate found in `by_path`.
5. `Coverage` gains `_shared: frozenset[str] = frozenset()` (the `operationId`s carried by more than one operation, set by `coverage`) and:

   ```python
   def display(self, op: Operation) -> str:
       """op.label, with the method and path added when another operation carries the same operationId."""
       if op.operation_id is not None and op.operation_id in self._shared:
           return f"{op.operation_id} ({op.method} {op.path})"
       return op.label
   ```

   Task 5 uses `display` in the uncovered-operations list; this task only adds and tests it.

`model.py`:

6. `_index_workflows` returns `list[str]`: the lines `read_operations` appended, plus one line per repeated `workflowId`: `"{arazzo.name}:$.workflows[{i}].workflowId: duplicate workflow identifier {id!r} (first at $.workflows[{first}].workflowId)"`. `build_model` sets `model.diagnostics = [*bundle.diagnostics, *_dangling(model), *api_lines]`.
7. `_dangling`, in the Arazzo block: for each workflow and each step index `j` with a `workflow_ref` that does not start with `$`, `check("workflow", True, ref, arazzo.name, f"$.workflows[{workflow.index}].steps[{j}].workflowId")`.

`plans.py`:

8. In the Arazzo table, a row whose `workflowId` was already drawn shows `<code>{id}</code> <span class="pill flag">duplicate id</span>` in its first cell (it still gets no `id` attribute).
9. In "Steps naming an operation the spec lacks", an entry with an empty operation reads `... step <code>{step}</code>: names no operation` instead of an empty `<code>`.

**Tests**

`tests/test_run_report_apis.py`:

- `test_operation_path_is_percent_decoded`: spec `{"paths": {"/a/{id}": {"get": {}}}}`, step `operationPath` `x#/paths/~1a~1%7Bid%7D/get`; no unknown step, one covered operation. Fails today.
- `test_a_literal_percent_path_key_still_matches` **(guards the fallback; passes today)**: path key `/a%20b`, step `x#/paths/~1a%20b/get`; covered.
- `test_malformed_path_items_are_skipped_and_reported`: `paths` of `{"/a": "oops", "x-ext": {"get": {}}, "notapath": {"get": {}}, "/b": {"get": None, "post": "s", "put": {}}, "/r": {"$ref": "#/x"}}` with a `diagnostics` list. Labels are `["PUT /b"]`; the list holds, in order, lines starting `s:$.paths['/a']: expected object`, `s:$.paths['notapath']: not a path`, `s:$.paths['/b'].get: expected object`, `s:$.paths['/b'].post: expected object`, `s:$.paths['/r']: path item is a $ref`; no line mentions `x-ext`. Also call `read_operations(spec, "s")` without the list: same labels, no error. Fails today.
- `test_duplicate_operation_ids_are_reported_and_the_first_wins`: `/c` and `/d` each `get` with `operationId` `dup`, plus `/e` `get` `only`. One diagnostic, exactly `s:$.paths['/d'].get.operationId: duplicate operationId 'dup' (first at GET /c); a step naming it is matched to the first`. A workflow step naming `dup` covers `GET /c` only. `cov.display(...)` gives `dup (GET /c)`, `dup (GET /d)` and `only`. Fails today.
- `test_a_step_that_invokes_a_workflow_is_not_an_unknown_operation`: steps `{"stepId": "s1", "workflowId": "other"}`, `{"stepId": "s2"}`, `{"stepId": "s3", "operationId": "nope"}`. `unknown_steps == (("w", "s2", ""), ("w", "s3", "nope"))` and `steps[0].workflow_ref == "other"`. Fails today.
- `test_path_item_noise_and_operation_path` must keep passing unchanged.

`tests/test_run_report_model.py` (the Arazzo fixture is YAML: edit it with `yaml.safe_load` and `yaml.safe_dump`, as `test_duplicate_workflow_ids_stay_distinct_in_the_list` does):

- Extend `test_duplicate_workflow_ids_stay_distinct_in_the_list`: `built.diagnostics` contains `shop.arazzo.yaml:$.workflows[4].workflowId: duplicate workflow identifier 'J1' (first at $.workflows[0].workflowId)`. Fails today.
- `test_step_workflow_references_are_checked`: append to `workflows[3]["steps"]` the steps `{"stepId": "sub", "workflowId": "nope"}`, `{"stepId": "ok", "workflowId": "J1"}`, `{"stepId": "rt", "workflowId": "$sourceDescriptions.other.x"}`. Exactly one diagnostic mentions `steps[`, and it is `shop.arazzo.yaml:$.workflows[3].steps[1].workflowId: unresolved workflow identifier 'nope'`. `built.coverage.unknown_steps` is still `(("health-probe", "probe", "getHealthz"),)`. Fails today.
- `test_every_dangling_reference_kind_is_diagnosed`, parametrized, one edit per case **(pins existing behavior; no red phase)**. Each case copies the full set, applies one edit, builds the model with `_bundle(tmp_path)` and asserts the expected line is in `diagnostics`:

  | Edit | Expected line |
  |---|---|
  | `scenarios.json`: `doc_code_conflicts[0].requirement_id = "R77"` | `scenarios.json:$.doc_code_conflicts[0].requirement_id: unresolved requirement identifier 'R77'` |
  | `scenarios.json`: `coverage_gaps[0].id = "J77"` (its axis is `journey`) | `scenarios.json:$.coverage_gaps[0].id: unresolved journey identifier 'J77'` |
  | `exposure.json`: `links[0].journey_id = "J77"` | `exposure.json:$.links[0].journey_id: unresolved journey identifier 'J77'` |
  | `resilience.json`: `findings[0].dependency_id = "service:gone"` | `resilience.json:$.findings[0].dependency_id: unresolved dependency identifier 'service:gone'` |
  | `chaos-plan.json`: `scenarios[0].dependency_id = "service:gone"` | `chaos-plan.json:$.scenarios[0].dependency_id: unresolved dependency identifier 'service:gone'` |
  | `chaos-plan.json`: in the first scenario `k` with a non-empty `exposed_journeys`, `exposed_journeys[0].journey_id = "J77"` | `chaos-plan.json:$.scenarios[k].exposed_journeys[0].journey_id: unresolved journey identifier 'J77'` |
  | `shop.arazzo.yaml`: `workflows[1].dependsOn = ["J1", "nope", "$sourceDescriptions.x.y"]` | `shop.arazzo.yaml:$.workflows[1].dependsOn[1]: unresolved workflow identifier 'nope'`, and no line names `dependsOn[2]` |

`tests/test_run_report_system.py`:

- `test_arazzo_table_flags_duplicate_ids_and_unnamed_operations`: copy the fixtures named in `NAMES` plus `openapi.json`; in `shop.arazzo.yaml` append a copy of `workflows[0]` and give `workflows[3]` the extra steps `{"stepId": "bare"}` and `{"stepId": "sub", "workflowId": "J1"}`; render as `render_edited` does. In the "Arazzo workflows" section: exactly one row contains `duplicate id`, and it has no `id` attribute; the text after "Steps naming an operation the spec lacks" contains `names no operation` and `bare`, and does not contain `sub`. Fails today.

**Steps**

- [ ] **Step 1:** Write the tests. Run `uv run pytest -q tests/test_run_report_apis.py tests/test_run_report_model.py tests/test_run_report_system.py`. Expected: the "Fails today" tests fail; the pinning tests pass.
- [ ] **Step 2:** Implement changes 1 to 9.
- [ ] **Step 3:** Run the same command. Expected: PASS.
- [ ] **Step 4:** Run the gate (all five checks). The pinned digest must be unchanged (the full fixture has no duplicate, no malformed path item and no workflow-invoking step).
- [ ] **Step 5:** Commit: `git add report/scripts/runreport/apis.py report/scripts/runreport/model.py report/scripts/runreport/plans.py tests/test_run_report_apis.py tests/test_run_report_model.py tests/test_run_report_system.py` and `git commit -m "fix(report): decode operation paths, report malformed and duplicate API entries, read workflow-invoking steps (#146)"`.

---

### Task 4: Route map, dependency graph and access colors

**Closes:** "Route map: stations show ids only (no short names); tracks are grey rather than cluster-colored; cycle tracks and long-id overlap; `role=img` on the map"; "Only `denied` access cells get a color"; "graph dedup"; "zero-journey render test".

**Files:**
- Modify: `report/scripts/runreport/layout.py` (add `track_path`)
- Modify: `report/scripts/runreport/html.py` (add `clip`)
- Modify: `report/scripts/runreport/journeys.py:15`, `:36-75` (`route_map`), `:169-172` (`journeys_section`)
- Modify: `report/scripts/runreport/system.py:14`, `:231-261` (`_graph`), `:366-373` (the `drawn` and `drawn_edges` lists). No other part of `system.py`: Task 5 owns the rest.
- Modify: `report/scripts/runreport/assets.py`: `STYLE` only (`:42-52`). `SCRIPT` belongs to Task 5.
- Test: `tests/test_run_report_journeys.py`, `tests/test_run_report_system.py`, `tests/test_run_report_page.py`; re-pin `tests/test_run_report_whole.py:23`

**Verified today**

- `journeys.py:62` draws only the journey id under a station; the name is in `aria-label` alone.
- `assets.py:47` strokes every `.track` with `var(--mute)`; `journeys.py:54` gives a track no cluster class.
- `journeys.py:47-54` draws a cycle-closing edge with the same curve as a forward edge, so the two edges of a two-journey cycle retrace each other, and an edge between two stations in one column is a straight line through the stations between them. `system.py:242-247` does the same for the dependency graph; the full fixture's graph has two such edges (`service:postgres-primary` back to `component:api` and `network:postgres-5432` back to the service).
- Station labels are centered text of any length at a column pitch of 180 (`journeys.py:15`) or 200 (`system.py:14`); a long id overlaps its neighbors.
- Both maps are `<svg role="img">` (`journeys.py:72`, `system.py:258`) wrapping `<a href>` links; `role="img"` hides its children from assistive technology. `tests/test_run_report_journeys.py:76` pins `role == "img"`.
- `system.py:366` de-duplicates `(id, label)` pairs, so one id drawn with two different names yields two stations and an empty row slot; `drawn_edges` (`:373`) keeps repeated pairs, drawing one track per repeat.
- `assets.py:50-51` colors only `.access-allowed` (ink, the default) and `.access-denied`; `conditional` and `unknown` have no rule. The spec asks for "cells colored by access" (spec line 177).
- A journeys contract with zero kept journeys renders an empty 140 by 100 `<svg>` labeled "Route map of 0 journeys and 0 dependencies" (measured). No test covers it.

**Behavior changes**

1. `html.py`:

   ```python
   def clip(text: str, limit: int) -> str:
       """text, or its first limit - 1 characters and an ellipsis when it is longer than limit. Not escaped."""
       return text if len(text) <= limit else text[: limit - 1] + "…"
   ```

2. `layout.py`:

   ```python
   def track_path(source: tuple[int, int], needed: tuple[int, int], forward: bool) -> str:
       """SVG path data for one depends-on edge, drawn from the needed station to the dependent one.

       forward: the needed station sits in an earlier column, which is every edge the layout used. Any other
       edge closes a cycle: it bows above its row, or to the right when both stations share a column, so it
       never retraces a forward track or runs through the stations between its ends. source == needed is a loop.
       """
       (x1, y1), (x2, y2) = source, needed
       if source == needed:
           return f"M {x1} {y1} C {x1 + 40} {y1 - 50} {x1 - 40} {y1 - 50} {x1} {y1}"
       if forward:
           mid = (x1 + x2) // 2
           return f"M {x2} {y2} C {mid} {y2} {mid} {y1} {x1} {y1}"
       if x1 == x2:
           return f"M {x2} {y2} C {x2 + 70} {y2} {x1 + 70} {y1} {x1} {y1}"
       return f"M {x2} {y2} C {x2} {y2 - 40} {x1} {y1 - 40} {x1} {y1}"
   ```

   An edge `(source, needed)` is forward exactly when `placed[needed][0] < placed[source][0]`.
3. `journeys.route_map`:
   - Constants `_COL, _ROW, _PAD_X, _PAD_Y = 190, 84, 95, 40`; id labels clip at 22 characters, names at 24.
   - No kept journey: return `<p>No journeys were kept.</p>` (no legend, no `<svg>`).
   - Each track is `<path class="track {cluster class of the dependent journey}" d="{track_path(...)}"/>`; a non-forward edge (including a self-edge) also gets class `back`. The cluster class comes from `_cluster_class(ctx, source)`.
   - Each station:

     ```html
     <a href="#journey-J2" aria-label="J2 Cancel an order"><title>J2 Cancel an order</title>
       <circle class="station c0" cx=".." cy=".." r="11"/>
       <text class="id" x=".." y="{y + 30}" text-anchor="middle">J2</text>
       <text class="name" x=".." y="{y + 46}" text-anchor="middle">Cancel an order</text></a>
     ```

     The `aria-label` and `<title>` carry the unclipped id and name; the two `<text>` elements carry the clipped ones. A journey whose `name` is not a string gets no name line, and its label is the id alone. Everything goes through `e()`.
   - The `<svg>` has `role="group"` (not `img`), keeping its `aria-label`.
   - When at least one track has class `back`, the legend gains `<span class="back">Dependency that closes a cycle</span>`.
4. `system._graph` and its caller:
   - `_ROW` becomes 72. Before layout, keep the first label seen per id (`dict.setdefault` over `drawn`) and de-duplicate `drawn_edges` with `dict.fromkeys`.
   - Tracks use `track_path` with the same forward rule and get class `back` when not forward; self-edges stay skipped. Tracks carry no cluster class.
   - This graph has no legend. When at least one track is `back`, `_graph` puts `<p>A dashed line is a dependency that closes a cycle.</p>` before its `<div class="mapbox">`.
   - Each station label is `clip(node, 26)`; `aria-label` and a `<title>` child carry `f"{node} {label}"` (just `node` when the label equals it).
   - The `<svg>` has `role="group"`.
5. `assets.STYLE`:
   - `.track{fill:none;stroke:var(--c,var(--mute));stroke-width:2;opacity:.7}` and a new `.track.back{stroke-dasharray:5 4}`.
   - `.routemap text.name{font-size:12px;fill:var(--mute)}`.
   - `.legend span.back::before{background:none;border-top:2px dashed var(--mute);height:0;border-radius:0}`.
   - Access colors, replacing lines `:50-51`: `.access-allowed .access-value{color:light-dark(#00704a,#3ccf8e)}`, `.access-conditional .access-value{color:light-dark(#8a6d1f,#d9b45a)}`, `.access-denied .access-value,.flag{color:var(--coral)}`, `.access-unknown .access-value,.access-other .access-value{color:var(--mute)}`. These reuse the `c0` and `c3` color values; the access value's text stays visible, so color is never the only signal.

**Tests**

`tests/test_run_report_journeys.py`:

- `test_track_path_shapes`: `track_path((190, 40), (0, 40), True) == "M 0 40 C 95 40 95 40 190 40"`; a self-edge returns the loop; `track_path((95, 40), (95, 208), False)` has both control points at x 165; `track_path((95, 40), (285, 40), False)` has both control points at y 0; for one pair of points the forward and non-forward results differ. Fails today (`ImportError`).
- Update `test_route_map_stations_and_tracks`: `role == "group"`; the station links' `aria-label`s are `["J1 Create an order", "J2 Cancel an order", "J4 Settle shipped orders"]`; each link holds one `<title>` and `<text>` elements with classes `id` and `name`; the two tracks carry `{"c0"}` and `{"c1"}` (J2 is in the first cluster, J4 in the second) and neither is `back`. Fails today.
- `test_cycle_closing_tracks_are_dashed_and_bowed`: with `render_edited`, set `J1.depends_on = ["J2"]`. Three tracks; exactly one has class `back`; its `d` equals `track_path` of its two stations with `forward=False`; the legend text contains `closes a cycle`. And the unedited fixture's legend does not. Fails today.
- `test_long_ids_and_names_are_clipped_with_the_full_text_kept`: with `names=["journeys.json"]`, rename `J4` to `"J4-" + "x" * 40` (in `candidates` and in `clusters[1].journey_ids`) and set its name to `"N" * 60`. Its `<text class="id">` is 22 characters ending in `…`; its `<text class="name">` is 24 ending in `…`; its `<title>` and `aria-label` contain the full id and the full name. Fails today.
- `test_zero_kept_journeys_render_without_a_map`, two cases: `candidates = []` with `clusters = []`; and every candidate set to `status: "trimmed"` with a `trim_reason`. The Journeys section has no `<svg>`, contains `No journeys were kept`, and the page has no element with class `render-failure`; in the second case the trimmed table still has four journey rows (`<tr>` elements whose id starts with `journey-`). Fails today (an empty `<svg>` is drawn).
- `test_route_map_survives_a_cycle` must keep passing unchanged.

`tests/test_run_report_system.py`:

- `test_dependency_graph_draws_each_node_and_edge_once`: with `render_edited`, append to `synthesis.exposure.json` a component `{"id": "service:postgres-primary", "name": "PG again", "role": "x"}` and a copy of `graph.edges[0]`. The graph `<svg>` has exactly three `circle.station` elements and exactly four `path.track` elements. Fails today (four stations, five tracks).
- `test_dependency_graph_marks_cycle_closing_edges_and_groups_links`: on the plain full render the graph `<svg>` has `role == "group"`, four tracks of which two have class `back`, every station link has a `<title>`, and the section text contains `A dashed line is a dependency that closes a cycle.` With `graph.edges` reduced to its first entry, that sentence is absent. Fails today.
- `test_dependency_graph_labels_are_clipped`: set `inventory.categories.network.dependencies[0].id` in `synthesis.exposure.json` to `"network:" + "n" * 40` (the graph draws components and inventory dependencies, so this is enough to draw the node). One station's `<text>` is 26 characters ending in `…`, and the `<title>` in the same link holds the full id. Fails today.

`tests/test_run_report_page.py`:

- In `test_shell_has_band_nav_and_ordered_sections`, count the document title inside `<head>` only: `len(page.root.all("head")[0].all("title")) == 1` (the maps now carry SVG `<title>` elements).
- `test_every_access_value_has_a_color`: read the `access` enum from `discover/references/contracts/access-matrix.schema.json` (`properties.cells.items.properties.access.enum`); for each value and for `other`, `STYLE` contains `.access-{value} .access-value` in a rule that sets `color:`; the colors of `allowed`, `conditional` and `denied` are three different strings. Fails today.

**Steps**

- [ ] **Step 1:** Write the tests. Run `uv run pytest -q tests/test_run_report_journeys.py tests/test_run_report_system.py tests/test_run_report_page.py`. Expected: the "Fails today" tests fail.
- [ ] **Step 2:** Implement changes 1 to 5.
- [ ] **Step 3:** Run the same command. Expected: PASS.
- [ ] **Step 4: Look at the result.** Render the full fixture and take a screenshot; read the PNG and check that names fit under stations, tracks are cluster-colored, the dashed tracks in the dependency graph do not run through a station, and the access matrix shows three distinct colors. Put this in a script outside the repo and pass it your checkout root (`git rev-parse --show-toplevel`):

  ```bash
  set -euo pipefail
  REPO="${1:?usage: bash look.sh <checkout root>}"; WORK="$(mktemp -d)"; F="$REPO/tests/fixtures/run_report/full"
  cd "$REPO"
  uv run --script report/scripts/project_report.py \
    --input "$F/journeys.json" --input "$F/personas.json" --input "$F/access-matrix.json" \
    --input "$F/synthesis.exposure.json" --out "$WORK/r.html"
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless --hide-scrollbars \
    --window-size=1400,4200 --screenshot="$WORK/r.png" "file://$WORK/r.html"
  echo "$WORK/r.png"
  ```

  If a label collides with a track or a neighbor, adjust the spacing constants (not the structure) and say what changed in the report.
- [ ] **Step 5:** Run `uv run pytest -q`. Only `test_render_is_deterministic_and_pinned` may fail; replace `PINNED_FULL_SHA256` with the digest it prints and run again. Then run the gate (all five checks).
- [ ] **Step 6:** Commit: `git add report/scripts/runreport/layout.py report/scripts/runreport/html.py report/scripts/runreport/journeys.py report/scripts/runreport/system.py report/scripts/runreport/assets.py tests/test_run_report_journeys.py tests/test_run_report_system.py tests/test_run_report_page.py tests/test_run_report_whole.py` and `git commit -m "fix(report): named, cluster-colored route map with visible cycles; access colors; graph de-duplication (#146)"`.

---

### Task 5: Page text and controls: collapsed lists, pointers, wording, link targets

**Closes:** "Uncovered operations are an inline list"; "A summary keyed by a trimmed journey is accepted but never rendered and not listed as replaced"; "Dependency anchors sit inside closed `<details>`"; "\"null (recorded)\" appears in the reading flow"; "Access-matrix cell pointers like `/cells[0,2]` are not RFC 6901"; "Health category pointer mismatch"; "isdigit lede heuristic"; "the vacuous \"exposure\" assertion".

**Consumes:** `Coverage.display(op)` in `report/scripts/runreport/apis.py` (added by Task 3). `html.clip` and the `STYLE` edits of Task 4 are already in place; do not touch them.

**Files:**
- Modify: `report/scripts/runreport/frame.py:19-62` (`figures`, `headline_and_lede`), `:120-125` (uncovered operations)
- Modify: `report/scripts/runreport/summaries.py:119-129`
- Modify: `report/scripts/runreport/assets.py`: `SCRIPT` only (`:84-86`)
- Modify: `report/scripts/runreport/system.py:27-38` (`shown`), `:283-297` (category rows), `:417-421` (health expectation). Not `_graph`.
- Modify: `report/scripts/runreport/people.py:63-87` (`_matrix`)
- Modify: `report/scripts/runreport/html.py:37-48` (`RawData.control`)
- Test: `tests/test_run_report_page.py`, `tests/test_run_report_summaries.py`, `tests/test_run_report_system.py`, `tests/test_run_report_journeys.py`, `tests/test_run_report_whole.py` (new tests, one assertion fix, re-pin)

**Verified today**

- `frame.py:120-125` lists every uncovered operation inline; a large API (the spec's example has about 75,000 lines) makes that list the longest thing on the page.
- `summaries.py:124` accepts any id `model.exists("journey", ...)` knows, and that index holds trimmed journeys too. Measured: a `journeys.J3` entry is accepted, `replaced` stays empty, and its text appears nowhere (only kept journeys get cards: `journeys.py:90`, `:146-160`).
- Dependency rows with `id="dependency-..."` sit inside closed `<details>` (`system.py:346`). A link to one relies on the browser opening the `<details>` for a fragment target. Chrome did in the #144 review; Safari and Firefox were not checked, and this plan does not assume either way.
- `system.shown()` returns `null (recorded)` (`system.py:33`); the full page shows it three times (measured). `system.py:419` passes `expectation["value"]` to `e()` directly, so a `null` there would print `None`.
- `people.py:86` writes the matrix row's pointer as `/cells[0,1,2]` (measured on all four rows), which is not a JSON pointer.
- Measured over the 96 raw-data controls of the full page: every pointer resolves to exactly the record shown, except the four matrix rows above, the two findings (a derived list, labeled as such) and the three category rows, whose record omits `dependencies` while the pointer names the whole category (`system.py:289-291`).
- `frame.py:56` decides which figures the templated lede mentions with `value[:1].isdigit() and "/" not in value`: it sniffs display strings instead of using the counts.
- `tests/test_run_report_whole.py:294` asserts `"exposure" in page.by_id("not-covered").text.lower()`, which is true of any page whose inputs table lists `exposure.json`.

**Behavior changes**

1. **Uncovered operations** (`frame.py`). The block body is wrapped in `<div id="uncovered-operations">`. It opens with `<p>{n} of {total} operations are reached by no workflow.</p>`. With 10 or fewer operations the list follows inline as today; with more it sits in `<details><summary>All {n} operations no workflow reaches</summary>...</details>`, closed. Each item is `<code>{e(model.coverage.display(op))}</code>`. Name the threshold `_INLINE_OPERATIONS = 10`.
2. **Lede from counts** (`frame.py`). Add `_counts(ctx) -> list[tuple[str, int | None]]` returning the six count figures in page order (`Journeys`, `Personas`, `Clusters`, `Dependencies`, `Scenarios`, `Arazzo workflows`), `None` when the producing output was not supplied. `figures()` formats them (`str(n)` or `NOT_RUN`) and appends `Operations covered`. `headline_and_lede` builds `ran` from `_counts` (`n is not None`). The output is identical to today's for every input.
3. **Trimmed-journey summaries** (`summaries.py`). In the `journeys` group, after the unknown-id check: when `key in model.trimmed`, append `f"journeys {key}: journey is trimmed; summaries are shown for kept journeys only"` to `prose.replaced` and skip the entry.
4. **Link targets inside closed `<details>`** (`assets.SCRIPT`). Append:

   ```js
   function reveal(){var id;try{id=decodeURIComponent(location.hash.slice(1))}catch(err){return}if(!id){return}var t=document.getElementById(id);if(!t){return}var opened=false;for(var p=t.parentElement;p;p=p.parentElement){if(p.tagName==="DETAILS"&&!p.open&&!p.classList.contains("raw")){p.open=true;opened=true}}if(opened){t.scrollIntoView()}}
   window.addEventListener("hashchange",reveal);reveal();
   ```

   The Content-Security-Policy hash is computed from `SCRIPT` (`page.py:12-13`, `:27-30`), so nothing else changes. Every `<details>` stays closed in the generated HTML.
5. **Null wording** (`system.py`). `shown()` returns `no value recorded` for `None`; update its docstring. In the health rows: an `expectation` that is present and `None` reads `no declaration found` (the synthesis schema defines `null` as "no declaration was found"); an `expectation` mapping shows `shown(expectation, "value")`.
6. **Matrix pointer** (`people.py`). The row's raw control gets `", ".join(f"/cells/{i}" for i, _ in mine) or "/cells"`. Also delete the repeated `bundle = ctx.model.bundle` at `people.py:68`.
7. **Category pointer note** (`html.py`, `system.py`). `RawData.control(record, contract, pointer, note: str | None = None)`: with a note, the source line reads `{contract} · {pointer} · {note}`. The category rows pass `note="dependencies omitted; each is listed in its own row"`. To let `raw_at` pass it through, add a keyword-only `note: str | None = None` to `raw_at` (`system.py:52-53`).

**Tests**

`tests/test_run_report_page.py`:

- `test_uncovered_operations_collapse_when_long`: copy the full set, write an OpenAPI file that is `openapi.json` plus 12 paths `/extra/{n}` each with a `get`, and render with it (build the bundle as `_context` does, passing your file as the OpenAPI path). Inside `#uncovered-operations`: the text has `14 of 17 operations are reached by no workflow.`; there is one `<details>` without `open`, whose `<summary>` is `All 14 operations no workflow reaches`, holding 14 `<li>`. On the plain full render: `2 of 5 operations are reached by no workflow.`, no `<details>` inside the block, two `<li>`. Fails today.
- `test_templated_lede_names_only_supplied_counts` **(pins existing behavior; no red phase)**: `names=["journeys.md"], openapi=None` gives a lede of exactly `This run produced 3 journeys, 4 personas, 2 clusters.`
- `test_inline_script_reveals_link_targets`: `SCRIPT` contains `"hashchange"`, `getElementById`, `"DETAILS"` and `scrollIntoView`. Fails today. `test_inline_assets_carry_no_network_reference` and `test_csp_pins_the_inline_style_and_script` must keep passing unchanged.

`tests/test_run_report_summaries.py`:

- `test_a_summary_for_a_trimmed_journey_is_replaced_and_listed`: with `_with(tmp_path, edit)`, add `data["journeys"]["J3"] = {"text": "Trimmed one.", "cites": []}`. `"J3" not in prose.journeys`; `prose.replaced == ["journeys J3: journey is trimmed; summaries are shown for kept journeys only"]`; the kept entries are still accepted. Fails today.

`tests/test_run_report_system.py`:

- Update `test_null_and_absent_fields_read_differently`: `no value recorded` replaces `null (recorded)` in both assertions.
- `test_null_never_reads_as_json_in_the_page`: on the full render, the page text contains neither `null (recorded)` nor a table cell whose text is `None`; a health row whose kind is `upstream_health` (the fixture has one with `expectation: null`) shows `no declaration found`. Fails today.
- `test_anchored_rows_in_closed_details_can_be_revealed`: on the full render, at least one element whose id starts with `dependency-` has a `<details>` ancestor; none of those ancestors has class `raw` or an `open` attribute; and no element with an `id` sits inside any `details.raw`. **(pins the structure the script relies on; passes today)**

`tests/test_run_report_journeys.py`:

- In `test_every_matrix_row_has_a_closed_raw_control_with_cell_evidence`, replace the `"/cells[" in raws[0].text` assertion: the control's `p.raw-src` text matches `^access-matrix\.json · /cells/\d+(, /cells/\d+)*$`. Fails today.

`tests/test_run_report_whole.py`:

- `test_every_raw_control_points_at_its_record`: render the full set with `summaries=FULL / "summaries.json"`. For every `details.raw`, split its `p.raw-src` text on `" · "` into contract, pointer and optional note, and parse its `<pre>` as JSON. Load the contract from `tmp_path / "in"` (`.json` with `json`, `.yaml` with `yaml.safe_load`, `.md` by its last fenced `json` block, as `tests/test_run_report_fixtures.py:26-29` does). Then:
  - every pointer (each one, when joined by `", "`) matches `^(/([^/~]|~[01])*)*$`;
  - contract `summaries (accepted findings)`: skip (a derived list, not a file); there are exactly two;
  - a `", "`-joined pointer list: pointer `k` resolves to `shown["cells"][k]`;
  - a note starting `dependencies omitted`: the resolved value without its `dependencies` key equals the shown record;
  - otherwise the resolved value equals the shown record.
  Assert at least 90 controls were checked. Resolve a pointer by splitting on `/`, unescaping `~1` then `~0`, and indexing lists with `int`. Fails today (the four matrix rows and three category rows).
- In `test_malformed_unvalidated_input_degrades_one_section`, replace the last assertion's `"exposure" in page.by_id("not-covered").text.lower()` with a check of the right block: find the `<h3>` whose text is `Sections that could not be rendered` inside `#not-covered`, take the first `<ul>` after it in `page.by_id("not-covered").all()` order, and assert its `<li>` texts equal `["exposure"]`. Keep the `page.by_id("journeys").all("details")` half. **(strengthens an assertion; no red phase)** To confirm it is no longer vacuous, temporarily drop the monkeypatched `boom` section and see the new assertion fail, then restore it; report that result.

**Steps**

- [ ] **Step 1:** Write the tests. Run `uv run pytest -q tests/test_run_report_page.py tests/test_run_report_summaries.py tests/test_run_report_system.py tests/test_run_report_journeys.py tests/test_run_report_whole.py`. Expected: the "Fails today" tests fail.
- [ ] **Step 2:** Implement changes 1 to 7.
- [ ] **Step 3:** Run the same command. Expected: everything passes except the pinned digest.
- [ ] **Step 4:** `rg -n "null \(recorded\)|cells\[" report tests` must print nothing. `rg -n "isdigit" report/scripts/runreport` must print nothing.
- [ ] **Step 5:** Replace `PINNED_FULL_SHA256` with the digest the failing test prints. Run the gate (all five checks).
- [ ] **Step 6:** Commit: `git add report/scripts/runreport/frame.py report/scripts/runreport/summaries.py report/scripts/runreport/assets.py report/scripts/runreport/system.py report/scripts/runreport/people.py report/scripts/runreport/html.py tests/test_run_report_page.py tests/test_run_report_summaries.py tests/test_run_report_system.py tests/test_run_report_journeys.py tests/test_run_report_whole.py` and `git commit -m "fix(report): collapse long lists, RFC 6901 pointers, plain null wording, reveal link targets (#146)"`.

**Manual check for the orchestrator (not an implementer gate):** open a rendered report in Safari and in Firefox, click a dependency link in a journey card ("Dependencies reached") whose target row is in a collapsed category, and confirm the category opens and the row scrolls into view. The script makes this independent of each browser's own fragment handling; this check confirms the script runs there.

---

### Task 6: Skill text, README, and the tests that read them

**Closes:** "`report:project`: bracket `[--open]`; handle exit 2 in the Check step; say the summarizer writes nothing else; note that `summaries.json` is overwritten on a re-run and can collide"; "`report:profile`: reflow the ragged wraps; the README bullet says schema paths are \"saved\""; "Long lines in `chaos-plan/SKILL.md` and `integration-test-plan/SKILL.md`, Phases 1-2"; "The real-parser command test only parses the stack shape"; "The chaos hook test counts an exact phrase".

**Files:**
- Modify: `report/skills/project/SKILL.md` (Inputs `:22-49`, Summaries `:58-80`, Check `:82-90`, Render `:92-97`)
- Modify: `report/skills/profile/SKILL.md:15-46` and `:57` (reflow only)
- Modify: `README.md:190`
- Modify: `test-integration/skills/chaos-plan/SKILL.md:52-60`, `:122-127` (reflow only)
- Modify: `test-integration/skills/integration-test-plan/SKILL.md:40-41`, `:51-54`, `:116-123`, `:244-253` (reflow only)
- Test: `tests/test_report_skills.py`, `tests/test_report_hooks.py`

Do not change any frontmatter (`name`, `description`, `argument-hint`): the Codex manifests are generated from it.

**Verified today**

- `report/skills/project/SKILL.md:94` writes `--open` without brackets while `:96` says to pass it "unless the caller gave `--no-open`".
- The Check step (`:88-90`) handles exit 1 only.
- `:66-67` says the summarizer "writes `summaries.json` beside the report output, reads only those files"; it does not say it writes nothing else, that a re-run overwrites the file, or what to do when an unrelated `summaries.json` is already there.
- `report/skills/profile/SKILL.md:22-42` has lines of 13, 26 and 8 characters next to lines of 109 to 117 (the schema-path sentences were inserted without re-wrapping); `:57` is 94 characters.
- `README.md:190` says profile "saves the six contracts and their schema paths"; the schema paths are reported by each discover skill and handed on, never saved (`report/skills/profile/SKILL.md:22-45`).
- Commit `47f491a` left lines over each file's wrap width: `chaos-plan/SKILL.md:53` (142), `:60` (137) and `:127` (132) in a file wrapped at 120; `integration-test-plan/SKILL.md:40` (117), `:52` (120), `:248` (96), `:253` (109), and the older `:120` (127), in a file wrapped at 92.
- `tests/test_report_skills.py:95-113` deletes every bracketed part of the skill's command and tests one `stack.json` input.
- `tests/test_report_hooks.py:97` asserts `chaos.count("for its schema path") == 3`.

**Changes to `report/skills/project/SKILL.md`** (wrap new text at the file's width, about 78)

1. Inputs, after "A file without a schema is rendered and marked \"not validated\".": add that every `--schema` path must be a readable JSON schema even when it cannot be applied; a schema handed for an Arazzo file or an unrecognized input is not applied and the report lists it under "Source notes"; an unreadable schema is exit 2.
2. Inputs table: the `journeys.md` row becomes `` `journeys.md`, or any other `.md` whose last fenced `json` block is a journeys contract ``, kind unchanged.
3. Summaries: the sentence about the subagent becomes: it writes `summaries.json` beside the report output and nothing else, reads only those files, and replies with the path. Add: per-journey entries are for kept journeys; an entry for a trimmed journey is replaced like an unresolved cite. Add: a re-run in the same session overwrites the `summaries.json` it wrote. If a `summaries.json` that this session did not write already sits beside the output, never open or overwrite it (this skill reads only the files it was handed): have the subagent write `<report file stem>.summaries.json` instead, which is this report's own file and may be overwritten, and say so in the reply.
4. Check: state all three outcomes. Exit 0: go on to Render. Exit 1 (the summaries file is missing, unreadable, not JSON or schema-invalid; the errors are printed): dispatch once more, handing over the errors; if it fails again, render without `--summaries` and say so in the reply. Exit 2 (a flag, an input, a schema or the OpenAPI file is wrong, not the summaries): report the error and stop, because Render would fail the same way.
5. Render: the command ends `[--title <text>] [--open]`. Keep "Pass `--open` unless the caller gave `--no-open`. Exit 2 means nothing was written: report the error and do not relocate the output." Add one sentence: when the error starts with `unexpected`, run the same command again with `RUN_REPORT_TRACEBACK=1` to get the traceback on stderr.

**Other text changes**

6. `README.md:190`: replace "saves the six contracts and their schema paths, then renders them with `project`" with "saves the six contracts, then hands them to `project` with the schema path each skill reported".
7. Reflow only, changing no word: `report/skills/profile/SKILL.md` steps 0 to 7 and the first bullet under `## Rules` to at most 80 columns; the listed lines of `chaos-plan/SKILL.md` to at most 120; the listed lines of `integration-test-plan/SKILL.md` to at most 92. Do not touch table rows or indented command lines. Start the quoted sentence "The run report was skipped: the `report` plugin is not installed." on a line of its own where that keeps the line within the width, so the quotation is not split.

**Tests**

`tests/test_report_skills.py`:

- Replace `test_project_command_parses_with_the_real_parser` with a version parametrized over heading (`## Check`, `## Render`) and three input shapes: one input with its schema (`stack.json`); two inputs, the second without a schema, plus the OpenAPI file (`stack.json`, `shop.arazzo.yaml`, `openapi.json`); every fixture input, each with its schema when `pairs` gives one, plus the OpenAPI file. Instead of deleting bracketed parts, expand the skill's command:

  ```python
  GROUP = "--input <file> [--schema <schema>]..."


  def expand(command, inputs, openapi, summaries, out):
      """Fill the skill's command line: one --input group per input, and every optional part resolved."""
      assert GROUP in command, command
      filled = " ".join(
          f"--input {shlex.quote(str(path))}" + (f" --schema {shlex.quote(str(schema))}" if schema else "")
          for path, schema in inputs
      )
      command = command.replace(GROUP, filled)
      command = command.replace("[--openapi <file>]", f"--openapi {shlex.quote(str(openapi))}" if openapi else "")
      command = command.replace("[--summaries <summaries.json>]", "--summaries <summaries.json>")
      command = command.replace("<summaries.json>", shlex.quote(str(summaries)))
      command = command.replace("<file.html>", shlex.quote(str(out)))
      command = command.replace("[--title <text>]", "--title Example").replace("[--open]", "")
      tokens = shlex.split(command)
      assert tokens[:4] == ["uv", "run", "--script", "${CLAUDE_PLUGIN_ROOT}/scripts/project_report.py"]
      argv = tokens[4:]
      assert not any("<" in token or "[" in token for token in argv), argv
      assert "--open" not in argv, "the Render command must write [--open] in brackets"
      return argv
  ```

  Each case asserts `cli.main(argv) == 0`; the Render cases also assert the output file exists. The Render cases fail today (`--open` is unbracketed); the multi-input cases are new coverage.
- `test_project_skill_states_exit_codes_and_summaries_rules`: on the whitespace-flattened file, the text between `## Check` and `## Render` contains `Exit 1` and `Exit 2`; the text between `## Summaries` and `## Check` contains `nothing else`, `overwrites` and `.summaries.json`; the Render section contains `[--open]` and `RUN_REPORT_TRACEBACK`; the Inputs section contains `Source notes`. Fails today.
- `test_readme_does_not_say_schema_paths_are_saved`: the `### report` section of `README.md` does not contain `and their schema paths` and contains `schema path each skill reported`. Fails today.
- `test_skill_prose_lines_fit_their_wrap_width`: for `(report/skills/profile/SKILL.md, 80)`, `(test-integration/skills/integration-test-plan/SKILL.md, 92)` and `(test-integration/skills/chaos-plan/SKILL.md, 120)`, no checked line is longer than the width. Not checked: the frontmatter (everything up to the second `---` line); table rows (lines starting with `|`); command and usage lines (lines indented by four or more spaces whose stripped text starts with `uv run` or `/`); and, in chaos-plan only, everything from `## What the plan says` on (single-line bullets that predate #144, out of scope). With this rule the only offenders today are profile `:23`, `:25`, `:33`, `:35`, `:38`, `:42`, `:57`; integration-test-plan `:40`, `:52`, `:120`, `:248`, `:253`; chaos-plan `:53`, `:60`, `:127` (measured). Fails today.

`tests/test_report_hooks.py`:

- In `test_discover_skills_are_asked_for_their_schema_path`, replace `assert chaos.count("for its schema path") == 3` with a check tied to each invocation:

  ```python
  steps = section(HOOKS["chaos-plan"], "2. **Work dir and inputs.**", "4. **Environment profile.**")
  for skill in ("synthesize", "resilience", "exposure"):
      assert re.search(rf"`discover:{skill}`[^.;]{{0,80}}schema path", steps), skill
  ```

  The pattern requires "schema path" in the same clause as the invocation (no period or semicolon between, at most 80 characters). **(replaces a brittle assertion; no red phase)** To confirm it still guards the text, temporarily delete "and ask it for its schema path" from `chaos-plan/SKILL.md:53`, see it fail for `synthesize`, and restore the text; report that result.

**Steps**

- [ ] **Step 1:** Write the tests. Run `uv run pytest -q tests/test_report_skills.py tests/test_report_hooks.py`. Expected: the "Fails today" tests fail.
- [ ] **Step 2:** Make text changes 1 to 7.
- [ ] **Step 3: Prove the reflows changed no word.** Put this in a script file outside the repo and pass it your checkout root (`git rev-parse --show-toplevel`), before committing; all three lines must say `same words`:

  ```bash
  set -euo pipefail
  cd "${1:?usage: bash same_words.sh <checkout root>}"
  for f in report/skills/profile/SKILL.md test-integration/skills/chaos-plan/SKILL.md \
           test-integration/skills/integration-test-plan/SKILL.md; do
    if diff <(git show "HEAD:$f" | tr -s '[:space:]' ' ') <(tr -s '[:space:]' ' ' < "$f") >/dev/null; then
      echo "same words: $f"
    else
      echo "WORDS CHANGED: $f"; exit 1
    fi
  done
  ```

- [ ] **Step 4:** Run the gate (all five checks; several tests across the suite read these files, and the Codex manifests are generated from the skills' frontmatter). The pinned digest must be unchanged.
- [ ] **Step 5:** Commit: `git add report/skills/project/SKILL.md report/skills/profile/SKILL.md README.md test-integration/skills/chaos-plan/SKILL.md test-integration/skills/integration-test-plan/SKILL.md tests/test_report_skills.py tests/test_report_hooks.py` and `git commit -m "docs(report): exit codes, summaries rules and bracketed --open in report:project; reflow hook text (#146)"`.

---

### Task 7: Remaining test gaps and the final gate

**Closes:** "Negative `validate()` tests (Task 1)"; "`tests/fixtures/exposure/gate_skills.json`: the shared placeholder evidence \"README.md:88\"".

**Files:**
- Test: `tests/test_itest_contracts.py` (class `TestScenarioContract`, after `:126`)
- Test: `tests/test_exposure_gate.py` (after `test_the_labeled_repo_gate_input_matches_the_tree`, `:356-360`)
- Modify: `tests/exposure_gate.py:40-42` (one comment)
- Not changed: `tests/fixtures/exposure/gate_skills.json`

**Verified today**

- The #144 plan's Task 1 added `doc_code_conflicts[]` and `coverage_gaps[]` to `test-integration/references/contracts/scenario.schema.json`. `tests/test_itest_contracts.py:102-126` checks the schema's shape and that the example validates; nothing checks that `validate()` rejects a bad entry. Neither array's `items` sets `additionalProperties`, so an extra key is allowed.
- Every journey in `gate_skills.json` lists `README.md:88` as its second evidence entry. That is deliberate: `docs/superpowers/plans/2026-11-30-journey-exposure.md:226` says "Every journey's `evidence` also lists `README.md:88`, which must be ignored." The resolver ignores it because `README.md` has no function nodes (`discover/scripts/exposurelib/entrypoints.py:50-54`), and `check_expect_text` reads only evidence in the journey's `expect_node` file (`tests/exposure_gate.py:187`). No recorded result depends on the line number. So the data is right; what is missing is anything that says so.

**Changes**

1. In `tests/test_itest_contracts.py`, add to `TestScenarioContract` **(pins existing behavior; no red phase)**:

   ```python
   def _example(self):
       return json.loads((CONTRACTS / "examples" / "scenario.example.json").read_text(encoding="utf-8"))


   def test_validate_rejects_bad_conflicts_and_gaps(self):
       cases = [
           ("doc_code_conflicts", lambda items: items[0].__setitem__("verdict", "stale"), "not in enum"),
           (
               "doc_code_conflicts",
               lambda items: items[0].pop("requirement_id"),
               "missing required property 'requirement_id'",
           ),
           ("doc_code_conflicts", lambda items: items[0].__setitem__("doc_claim", 5), "expected type string"),
           ("doc_code_conflicts", lambda items: items.__setitem__(0, "R1"), "expected type object"),
           ("coverage_gaps", lambda items: items[0].__setitem__("axis", "persona"), "not in enum"),
           ("coverage_gaps", lambda items: items[0].__setitem__("verdict", "fine"), "not in enum"),
           ("coverage_gaps", lambda items: items[0].pop("id"), "missing required property 'id'"),
           ("coverage_gaps", lambda items: items[0].__setitem__("note", 5), "expected type string"),
       ]
       for key, edit, needle in cases:
           with self.subTest(key=key, needle=needle):
               doc = self._example()
               edit(doc[key])
               errors = validate(doc, self.schema)
               self.assertEqual(len(errors), 1, errors)
               self.assertIn(f"$.{key}[0]", errors[0])
               self.assertIn(needle, errors[0])


   def test_validate_rejects_non_array_conflicts_and_gaps(self):
       for key in ("doc_code_conflicts", "coverage_gaps"):
           with self.subTest(key=key):
               doc = self._example() | {key: {}}
               self.assertEqual(validate(doc, self.schema), [f"$.{key}: expected type array, got dict"])
   ```

   If a case does not hold as written, the schema is looser than the #144 plan said: stop and report it; do not edit the schema (no contract change in this plan).
2. In `tests/exposure_gate.py`, extend the comment at `:40-42` above `GATE_INPUT`: each journey in `gate_skills.json` carries one Markdown evidence entry (`README.md:88`) on purpose; it is a non-code distractor the resolver must ignore, and its line number is never read.
3. In `tests/test_exposure_gate.py`, add **(pins existing behavior; no red phase)**:

   ```python
   def test_every_repo_gate_journey_carries_one_non_code_distractor():
       root = Path(__file__).resolve().parents[1]
       gate = json.loads((root / "tests" / "fixtures" / "exposure" / "gate_skills.json").read_text(encoding="utf-8"))
       for journey in gate["journeys"]:
           file = journey["expect_node"]["file"]
           others = [e for e in journey["evidence"] if e.rsplit(":", 1)[0] != file]
           assert len(others) == 1, journey["id"]
           path = others[0].rsplit(":", 1)[0]
           assert path.endswith(".md") and (root / path).is_file(), journey["id"]
   ```

**Steps**

- [ ] **Step 1:** Add the tests and the comment. Run `uv run pytest -q tests/test_itest_contracts.py tests/test_exposure_gate.py`. Expected: PASS (these pin existing behavior).
- [ ] **Step 2:** Show each new test can fail: temporarily change one expected substring in `test_validate_rejects_bad_conflicts_and_gaps` and one journey's `README.md:88` to `README.txt:88` in a scratch copy of the assertion input (do not edit the fixture file), observe the failure, and restore. Report both results.
- [ ] **Step 3: Final gate for the branch.** Run all five and show the output:

  ```bash
  uv run ruff check .
  uv run ruff format --check .
  uv run pytest -q
  uv run scripts/gen_codex_manifests.py --check
  bash scripts/verify-marketplace.sh
  ```

- [ ] **Step 4:** Confirm nothing out of bounds changed on the branch: `git diff --stat main...HEAD -- '*.schema.json' '*/plugin.json' .claude-plugin docs/ARCHITECTURE.md report/scripts/runreport/contractrefs.py tests/fixtures/exposure/gate_skills.json` prints nothing.
- [ ] **Step 5:** Commit: `git add tests/test_itest_contracts.py tests/test_exposure_gate.py tests/exposure_gate.py` and `git commit -m "test: negative scenario-contract cases; pin the gate input's non-code distractor (#146)"`.

---

## Issue checklist mapping

Each checklist line of #146 is split at its semicolons. "Verified at" is where the finding was confirmed in the code as it stands on this branch.

| # | Checklist item | Verified at | Task | Outcome |
|---|---|---|---|---|
| 1 | `--schema` on an Arazzo or unrecognized input is never opened; nonexistent path exits 0 | `runreport/inputs.py:325-326`, `:339-341`, `:347`; `tests/test_run_report_inputs.py:323-326` pins it | 2 | Fix: every schema path is opened; unreadable is exit 2; an unapplied schema is noted |
| 2 | A journeys doc not named `journeys.md` is unrecognized | `runreport/inputs.py:325` | 2 | Fix: recognized by content; notes name the real file |
| 3 | apis: percent-decoding of path keys | `runreport/apis.py:140-148` | 3 | Fix |
| 4 | apis: non-mapping path items | `runreport/apis.py:71-72` | 3 | Fix: skipped and reported |
| 5 | apis: duplicate operationId/workflowId disambiguation | `runreport/apis.py:152`; `runreport/model.py:66-69` | 3 (and `display` used in 5) | Fix: first wins, reported, labeled apart |
| 6 | apis: `read_operations` noise | `runreport/apis.py:70-78` | 3 | Fix. Read as: `x-` keys, keys that are not paths, non-mapping operations and `$ref` path items were counted or dropped silently |
| 7 | A `workflowId`-only Arazzo step is an unknown operation with an empty name | `runreport/apis.py:167`; `runreport/plans.py:211` | 3 | Fix |
| 8 | `--check-summaries` exit code when the summaries file is missing | `runreport/summaries.py:50-53`; `project_report.py:96-101` | 1 (test), 6 (skill text) | No code change: exit 1 is kept, because the file being checked is what failed. Now tested and documented |
| 9 | Unknown-flag tests | `project_report.py:23-27`, `:45` | 1 | No code change: unknown flags already exit 2. Tests added |
| 10 | Report file is written mode 0600 | `runreport/output.py:32-34` | 1 | Fix per Eric's decision: mode follows the umask |
| 11 | Last-resort handler drops the traceback | `project_report.py:113-114` | 1 (and one sentence in 6) | Fix: `RUN_REPORT_TRACEBACK` |
| 12 | Duplicate journey ids are reported twice | `runreport/inputs.py:446-447` and `runreport/contractrefs.py:134-135` | 2 | Fix: the `inputs.py` call is removed |
| 13 | Route map: stations show ids only | `runreport/journeys.py:62` | 4 | Fix: clipped name line, full text in `<title>` and `aria-label` |
| 14 | Route map: tracks grey rather than cluster-colored | `runreport/assets.py:47`; `runreport/journeys.py:54` | 4 | Fix for the route map. The dependency graph (`runreport/system.py:247`) has no clusters, so its tracks stay neutral |
| 15 | Route map: cycle tracks | `runreport/journeys.py:47-54`; `runreport/system.py:242-247` | 4 | Fix in both maps: dashed and bowed; explained in the route map's legend and in a sentence above the dependency graph |
| 16 | Route map: long-id overlap | `runreport/journeys.py:15`, `:62`; `runreport/system.py:14`, `:254` | 4 | Fix in both maps: clipped labels |
| 17 | Route map: `role=img` on the map | `runreport/journeys.py:72`; `runreport/system.py:258` | 4 | Fix in both maps: `role="group"` |
| 18 | Uncovered operations are an inline list | `runreport/frame.py:120-125` | 5 | Fix: count sentence; collapsed above 10 |
| 19 | A summary keyed by a trimmed journey is accepted, never rendered, not listed | `runreport/summaries.py:119-129` | 5 (and skill text in 6) | Fix: replaced and listed |
| 20 | Dependency anchors sit inside closed `<details>` | `runreport/system.py:346` | 5 | Fix: the inline script opens the enclosing `<details>`; manual browser check listed |
| 21 | Only `denied` access cells get a color | `runreport/assets.py:50-51` | 4 | Fix |
| 22 | "null (recorded)" in the reading flow | `runreport/system.py:33`, `:419` | 5 | Fix: "no value recorded"; "no declaration found" for a null health expectation |
| 23 | Access-matrix cell pointers are not RFC 6901 | `runreport/people.py:86` | 5 | Fix: `/cells/0, /cells/2` |
| 24 | Health category pointer mismatch | `runreport/system.py:289-291` | 5 | Fix. Read as: in "Dependencies and health", a category row's record omits `dependencies` while its pointer names the whole category (the only pointer mismatch a whole-page probe found besides item 23). The source line now says so, and a whole-page test checks every pointer |
| 25 | Graph dedup | `runreport/system.py:366`, `:373` | 4 | Fix: one station per id, one track per edge |
| 26 | isdigit lede heuristic | `runreport/frame.py:56` | 5 | Fix: the lede uses the counts |
| 27 | Private `_doc_personas()` call | `runreport/model.py:109`; `runreport/inputs.py:167` | 2 | Fix: public `embedded_personas()` |
| 28 | `report:project`: bracket `[--open]` | `report/skills/project/SKILL.md:94` | 6 | Fix |
| 29 | `report:project`: handle exit 2 in the Check step | `report/skills/project/SKILL.md:88-90` | 6 | Fix |
| 30 | `report:project`: say the summarizer writes nothing else | `report/skills/project/SKILL.md:66-67` | 6 | Fix |
| 31 | `report:project`: `summaries.json` overwritten on a re-run; collision beside `--out` | `report/skills/project/SKILL.md:66-67` | 6 | Fix: stated; a file this session did not write is never opened or overwritten, and a fallback name is used |
| 32 | `report:profile`: reflow the ragged wraps | `report/skills/profile/SKILL.md:22-42`, `:57` | 6 | Fix |
| 33 | README bullet says schema paths are "saved" | `README.md:190` | 6 | Fix |
| 34 | Long lines in `chaos-plan/SKILL.md` and `integration-test-plan/SKILL.md`, Phases 1-2 | `chaos-plan/SKILL.md:53`, `:60`, `:127`; `integration-test-plan/SKILL.md:40`, `:52`, `:120`, `:248`, `:253` | 6 | Fix, including the run-report steps the same commit left long |
| 35 | Negative `validate()` tests (Task 1) | `tests/test_itest_contracts.py:102-126` | 7 | Tests added |
| 36 | Untested diagnostics (Task 5) | `runreport/model.py:193-262`; `tests/test_run_report_model.py:78-103` | 3 | Tests added for the seven uncovered reference kinds |
| 37 | Zero-journey render test | `runreport/journeys.py:36-75` | 4 | Test added; the empty map becomes "No journeys were kept." |
| 38 | The vacuous "exposure" assertion | `tests/test_run_report_whole.py:294` | 5 | Fix |
| 39 | The real-parser command test only parses the stack shape | `tests/test_report_skills.py:95-113` | 6 | Fix: three shapes, optional parts expanded |
| 40 | The chaos hook test counts an exact phrase | `tests/test_report_hooks.py:97` | 6 | Fix: one clause-scoped check per invocation |
| 41 | `gate_skills.json`: the shared placeholder evidence "README.md:88" | `tests/fixtures/exposure/gate_skills.json` (ten journeys); `docs/superpowers/plans/2026-11-30-journey-exposure.md:226`; `discover/scripts/exposurelib/entrypoints.py:50-54` | 7 | No change to the data: the entry is a deliberate distractor the resolver must ignore. A comment and a test now say so |

## Contract schemas and `docs/ARCHITECTURE.md`

No task edits a contract schema or `docs/ARCHITECTURE.md`, and no version moves.

Three items come close and were kept on the safe side on purpose:

- **Trimmed-journey summaries (item 19).** The rule is written in `report/skills/project/SKILL.md`, not in the `journeys` description of `report/references/contracts/summaries.schema.json` ("Per-journey prose keyed by journey id."), which stays true.
- **Summaries file name (item 31).** The default stays `summaries.json` beside the report, which is what `docs/ARCHITECTURE.md:283` says. The fallback name applies only on a collision.
- **Journeys documents by content (item 2).** `docs/ARCHITECTURE.md:175` already says `report:project` consumes whatever saved output it is handed; the recognized-file table lives in the skill, which Task 6 updates.

One mismatch was noticed and is left alone because fixing it means editing a schema's text: the top-level description in `summaries.schema.json` says the file is written to `<run_dir>/summaries.json`, while the skill says "beside the report output". These differ when `--out` is outside the run directory.

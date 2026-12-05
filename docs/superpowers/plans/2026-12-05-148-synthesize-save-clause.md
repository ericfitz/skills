# Synthesize Save Clause and #145 Review Follow-ups Implementation Plan (#148)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the nine items of #148: `discover:synthesize` saves `synthesis.json` and its consumers read the saved file instead of rewriting its reply; `apis.py` says `missing` for an absent key; six prose and test follow-ups from the #145 whole-branch review.

**Architecture:** No new module, contract, schema or script. `discover:synthesize` gains an "Output location" section and a save-validate-reply step; five skills that took its reply take the saved file's path; `apis.py` gains the `_absent_or` helper `contractrefs.py` already has; four prose fixes in `test-integration`; one test split.

**Base and verification:** written against `2fe8725` (the tip of #147, now `main`). **Branch from local `main` once #149 and #150 are merged.** Those two touch only `test-api-workflows/` files, `README.md` (line 184), `tests/test_openapi_*.py` and `tests/fixtures/exposure/gate_skills.json`: none is a file this plan edits or cites, and `gate_skills.json` pins no `file:line` in a file this plan edits (its only non-script pin is `README.md:88`, which this plan does not touch). Every change below was applied to a `git archive` export of `2fe8725` outside the repository, one task per commit: the fail-before and pass-after results quoted are observed at `2fe8725` (#149 and #150 add tests, so the suite totals will be higher; the failing test names are what matter), and with all four tasks applied the five done-gate commands passed (`3689 passed, 1 skipped`; 16 Codex manifests in sync; `verify-marketplace.sh` `FAIL: 0`). The export was not re-run on top of #149 and #150.

## Global Constraints

- **No version moves.** No `version` in any `plugin.json` or `marketplace.json`, no `contract_version`, no schema file.
- **No derived-artifact steps.** No plugin or skill is added, removed or renamed and no frontmatter changes: do not touch `scripts/verify-marketplace.sh`, the Codex manifests or `README.md`. `docs/ARCHITECTURE.md` changes in Tasks 2 and 3 only, prose and one table cell; **the Mermaid graph is unchanged (no node or edge changes, no re-render)** and tests pin its edge strings.
- **Cite by content, not line number.** Line numbers are from `2fe8725`. If the text has moved, make the same change under the named heading or step. If you cannot find the text, stop and report.
- **Wrap widths are tested:** 120 columns in `chaos-plan/SKILL.md`, 92 in `integration-test-plan/SKILL.md` (`tests/test_report_skills.py::test_skill_prose_lines_fit_their_wrap_width`). The replacement text below already fits; keep its line breaks.
- **Exact literals:** the file is `synthesis.json`; an absent key reads `<path>: missing`; a present value of the wrong type keeps `<path>: expected array|object|string`.
- Discovery skills stay read-only against the target: a contract is saved in the run dir, never in the repo.
- `uv run` everything; `rg` with an explicit path; American English. Stage only the files a task names; never `git add -A`; no pull request, merge or push. End each commit message with the attribution lines your dispatch gives you.
- A task that cannot be completed as written stops and reports. It does not weaken a test or edit a file the task does not name.
- Run the tasks in order, one at a time in one working tree (Task 3 depends on Task 2; each done gate is the whole suite).

### Done gate (run all five after each task; show the result)

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run scripts/gen_codex_manifests.py --check
bash scripts/verify-marketplace.sh
```

## Decisions (human-made)

**Decided by Eric on 2026-12-05: Option A.** Recorded here as a human architectural decision.

**Decision 1: where `discover:synthesize` saves, and what its reply carries.** This sets a path one plugin hands another (`discover` to `test-integration:chaos-plan`), so it is a human decision. The issue says "hand it the run dir, as #145 does for `discover:journeys`", but the two skills differ: journeys has no directory of its own, while synthesize always has one, printed by `depscan.py` and keyed on repository root plus commit (`discover/scripts/depscanlib/run.py:93-99`), where it already saves the six envelopes, `stack.json`, `topology.json` and `ids.json`. Exposure uses that same directory; chaos-plan's `<work_dir>` is a different one, and chaos-plan may not run a `discover` script to find the scan's.

- **Option A (recommended; Tasks 2 and 3 are written for it).** Synthesize always saves `<run_dir>/synthesis.json` in its own run dir, validates the saved file, and replies with the path and a summary, never the contract text. Nothing is handed. Exposure reads `<run_dir>/synthesis.json` (same directory). Chaos-plan takes the path synthesize reports and passes it as `--synthesis`, exactly as it already does for `resilience.json` and `exposure.json`; nothing is copied into `<work_dir>`. One directory per run, and chaos-plan's existing "look for `synthesis.json` beside the resilience file" now finds it after any discover run. Cost: `discover:resilience`, `discover:dependency-report` and `discover:dependency-model` ("take what it emits") must take the path too (Task 2 does this); a standalone `/discover:synthesize` no longer prints the contract; and the file is shared, so any later synthesize run for the same repository and commit replaces the file an earlier step read. Chaos-plan held a private copy in `<work_dir>` until now, and its step 3 invokes `discover:exposure`, which would re-run synthesize: Task 3 has chaos-plan hand exposure the synthesis file to prevent that.
- **Option B (the issue's literal wording).** "Handed a run dir, save `<dir>/synthesis.json` and reply with the path; otherwise emit the contract as the reply." Exposure hands its run dir, chaos-plan hands `<work_dir>`. Cost: synthesize works in two directories in a chaos-plan run, and the three discover consumers above keep rewriting a large reply into a file (the pattern this issue removes).

If Eric picks B: in Task 2 use the journeys clause verbatim with `synthesis.json` and drop the resilience, dependency-report and dependency-model edits; in Task 3 exposure step 2 says "handing it the run dir" and chaos-plan step 2 says "handing it `<work_dir>`" and keeps `<work_dir>/synthesis.json`. Re-verify the pinned phrases before dispatch.

No other item needs a design decision.

## Decisions this plan makes (flag to the reviewer)

- **`apis.py` scope (Task 1).** The issue names `workflows`. The same absent-key message exists in the same file for `paths` (`apis.py:77`), `workflowId` (`:151`) and `stepId` (`:158`); all four are fixed (Definition of Done B, as #145 did for string ids). A document or entry that is not a mapping keeps today's `expected ...` message (`tests/test_run_report_apis.py:135` pins it for `[]`). `steps` and `dependsOn` are optional and unchanged.
- **Exposure step 2 keeps one hand-written branch (Task 3).** Only a contract *handed as text* is still written with the file-writing tool; a handed file is copied with `cp`; an invoked synthesize is never rewritten.
- **Exposure step 2 order and guard (Task 3).** The run dir is found before synthesize is invoked (it was after), and one new sentence covers a `--ref` whose branch moved between the two scans: the reported file's directory is the run dir.
- **Chaos-plan step 3 hands exposure the synthesis file (Task 3).** Not in the issue; needed so exposure does not re-run synthesize and replace the shared file after resilience read it.
- **Chaos-plan step 2 wording (Task 3).** "When a file is still missing, invoke `discover:synthesize`" becomes "When the synthesis file is still missing": synthesize is no longer re-run when only the resilience file is missing.
- **Phase 1 order (Task 4).** The run dir is created before `discover:stack` is invoked, so stack can save `<run_dir>/stack.json`. `discover:stack` already saves when handed a run dir (`discover/skills/stack/SKILL.md:30-34`); it is not edited.

## Issue #148 item mapping

| # | Item | Evidence at `2fe8725` | Task |
|---|---|---|---|
| 1 | `discover:synthesize` gains a save clause | `discover/skills/synthesize/SKILL.md:165-175` (step 6 "Emit the contract"); no "Output location" section | 2 |
| 2 | exposure and chaos-plan read the saved file | `discover/skills/exposure/SKILL.md:54-63`; `test-integration/skills/chaos-plan/SKILL.md:52-57` | 3 |
| 3 | `apis.py`: absent `workflows` reads missing | `report/scripts/runreport/apis.py:143-145` | 1 |
| 4 | critique: "emit an empty `assessed` list" reads as an early emit | `test-integration/skills/critique/SKILL.md:45-46` | 4 |
| 5 | Phase 6: nothing says what to do when a saved file is absent | `integration-test-plan/SKILL.md:175-179` | 4 |
| 6 | Phase 3: "the path" is singular; orphaned short line | `integration-test-plan/SKILL.md:87-90` | 4 |
| 7 | `test_contract_refs.py` mutates `J` twice in sequence | `tests/test_contract_refs.py:347-368` (both list tests) | 1 |
| 8 | `<run_dir>/stack.json` is handed on but never saved | `integration-test-plan/SKILL.md:40-48` (run dir created after stack), `:254` | 4 |
| 9 | exposure step 3 names no path for journeys in a `--ref` run | `discover/skills/exposure/SKILL.md:67` | 3 |

### Task 1: `apis.py` says "missing" for an absent key; `test_contract_refs.py` mutates one document per check

**Files:** `report/scripts/runreport/apis.py`, `tests/test_run_report_apis.py`, `tests/test_contract_refs.py`. **Closes:** items 3, 7.

- [ ] **Step 1: tests first.** In `tests/test_run_report_apis.py`, in `test_structural_errors_name_file_and_field` change `read_operations({"openapi": "3.0.0"}, "openapi.json")` to `read_operations({"openapi": "3.0.0", "paths": []}, "openapi.json")` (it stays a wrong-type case), and append:

```python
# Missing versus wrong type (#148)


@pytest.mark.parametrize(
    "doc,message",
    [
        ({}, "a.yaml:$.workflows: missing"),
        ({"workflows": None}, "a.yaml:$.workflows: expected array"),
        ([], "a.yaml:$.workflows: expected array"),
        ({"workflows": [{"steps": []}]}, "a.yaml:$.workflows[0].workflowId: missing"),
        ({"workflows": [{"workflowId": 7}]}, "a.yaml:$.workflows[0].workflowId: expected string"),
        ({"workflows": ["x"]}, "a.yaml:$.workflows[0].workflowId: expected string"),
        ({"workflows": [_wf("x", [{"operationId": "o"}])]}, "a.yaml:$.workflows[0].steps[0].stepId: missing"),
        ({"workflows": [_wf("x", [{"stepId": None}])]}, "a.yaml:$.workflows[0].steps[0].stepId: expected string"),
    ],
)
def test_an_absent_required_key_reads_missing_and_a_wrong_type_reads_expected(doc, message):
    with pytest.raises(ReportInputError) as caught:
        read_workflows(doc, "a.yaml", [])
    assert str(caught.value) == message


@pytest.mark.parametrize(
    "spec,message",
    [
        ({"openapi": "3.0.0"}, "openapi.json:$.paths: missing"),
        ({"paths": None}, "openapi.json:$.paths: expected object"),
        ([], "openapi.json:$.paths: expected object"),
    ],
)
def test_an_absent_paths_key_reads_missing(spec, message):
    with pytest.raises(ReportInputError) as caught:
        read_operations(spec, "openapi.json")
    assert str(caught.value) == message
```

- [ ] **Step 2: fail-before.** `uv run pytest tests/test_run_report_apis.py -q` gives `4 failed, 23 passed`: the four `missing` cases (`doc0`, `doc3`, `doc6`, `spec0`).
- [ ] **Step 3: change `apis.py`.** Add above `read_operations`:

```python
def _absent_or(doc: object, key: str, expected: str) -> str:
    """The message for a required key with no usable value: "missing" when a mapping lacks the key."""
    return "missing" if isinstance(doc, dict) and key not in doc else f"expected {expected}"
```

  and use it at the four raises, leaving every condition as it is: `f"{name}:$.paths: {_absent_or(spec, 'paths', 'object')}"`, `f"{name}:$.workflows: {_absent_or(doc, 'workflows', 'array')}"`, `f"{base}.workflowId: {_absent_or(wf, 'workflowId', 'string')}"`, `f"{base}.steps[{j}].stepId: {_absent_or(st, 'stepId', 'string')}"`. `f"{base}.steps: expected array"` is unchanged (`steps` defaults to `[]`).
- [ ] **Step 4: pass-after.** Same command: `27 passed`.
- [ ] **Step 5: `tests/test_contract_refs.py`.** In `test_missing_required_list_reads_missing` and `test_wrong_type_list_still_reads_expected_array`, remove the `kept = load("journeys")` line and the second `J` mutation with its assert (`del J["candidates"]` / `J["candidates"] = {}`), pass `load("journeys")` where `kept` was, and move each removed pair into its own test taking a fresh `J`: `test_missing_candidates_reads_missing(J)` and `test_wrong_type_candidates_still_reads_expected_array(J)`, with the same `at(...) == [...]` asserts. No production change. `uv run pytest tests/test_contract_refs.py -q`: `86 passed` (84 before).
- [ ] **Step 6: sensitivity check, then revert.** Temporarily make `_absent_or` in `discover/scripts/contractrefs.py` return `f"expected {expected}"` always: `uv run pytest tests/test_contract_refs.py -q` must give `3 failed, 83 passed` (`test_missing_required_list_reads_missing`, `test_missing_candidates_reads_missing`, `test_missing_required_id_reads_missing`). Restore the file (`git diff --stat discover/` is empty).
- [ ] **Step 7:** done gate, then commit the three files: `fix(report): apis.py reports an absent required key as missing; contract-refs list tests mutate one document per check (#148)`.

### Task 2: `discover:synthesize` saves `synthesis.json`; the three `discover` skills that invoke it take the path

**Files:** `discover/skills/synthesize/SKILL.md`, `discover/skills/resilience/SKILL.md`, `discover/skills/dependency-report/SKILL.md`, `discover/skills/dependency-model/SKILL.md`, `docs/ARCHITECTURE.md`, `tests/test_dependency_model_coupling.py`. **Closes:** item 1. **Needs:** Decision 1 = Option A.

- [ ] **Step 1: test first.** Append to `tests/test_dependency_model_coupling.py` a class `TestSynthesisIsSavedAndReadFromTheRunDir(unittest.TestCase)` with three tests, each on `collapse_ws(body(skill_path(name)))`:
  - `test_synthesize_has_an_output_location_clause`: `text.index("## Output location") < text.index("## Procedure")`; contains ``Save the contract as `<run_dir>/synthesis.json` ``, `reply with that path and the summary, never the contract text`, `Never write into the target repo`, ``validate the saved file (`validate.py synthesis <run_dir>/synthesis.json` ``, `Then reply with the path and a short prose summary`; does not contain `6. Emit the contract`.
  - `test_discover_consumers_read_the_saved_file`: `resilience` contains ``take the `synthesis.json` path it reports``; `dependency-report` contains ``read the `synthesis.json` it saves`` and ``read the saved `synthesis.json` whose path it reports``; `dependency-model` contains ``Hand it the `synthesis.json` path from step 1``; none of the three contains `take what it emits` or `take the contract it emits`.
  - `test_architecture_names_the_saved_synthesis_file`: the `docs/ARCHITECTURE.md` line starting ``| `synthesize` |`` contains ``` `synthesis` contract at `<run_dir>/synthesis.json` ```.
- [ ] **Step 2: fail-before.** `uv run pytest tests/test_dependency_model_coupling.py -q`: the three new tests fail and nothing else (pytest counts failed subtests too: `8 failed, 49 passed`).
- [ ] **Step 3: `synthesize/SKILL.md`.** Insert before `## Procedure` (line 45):

```markdown
## Output location

Save the contract as `<run_dir>/synthesis.json`, in the run dir the shared scan
printed (the directory the six envelopes are saved in), and reply with that path
and the summary, never the contract text. This skill always has a run dir: if
you were handed the envelopes without it, run `depscan.py` with `--write` again
on the same path and `--ref`, which prints the same run dir. A second run
replaces the file. Never write into the target repo.
```

  In step 6 (lines 165-175) change `6. Emit the contract:` to `6. Assemble the contract:` and replace `Follow with a short prose summary: service and component` with:

```markdown
   Save it as `<run_dir>/synthesis.json` and validate the saved file
   (`validate.py synthesis <run_dir>/synthesis.json`, exit 0 = valid); fix what
   it names and save again until it passes. Then reply with the path and a
   short prose summary: service and component
```

  Leave the frontmatter, line 18 ("Validate the output ... before returning it") and the rest of step 6 as they are.
- [ ] **Step 4: the three consumers.**
  - `resilience/SKILL.md:43-44`: `and take what it emits.` becomes ``and take the `synthesis.json` path it reports: it saves the contract in the run dir, so never rewrite it from the reply.``
  - `dependency-report/SKILL.md:34`: `and take the contract it emits.` becomes ``and read the `synthesis.json` it saves (it replies with the path, not the contract text).`` Line 42: `and take the contract it emits.` becomes ``and read the saved `synthesis.json` whose path it reports.``
  - `dependency-model/SKILL.md:16-17`: ``them, and emits the `synthesis` contract.`` becomes ``them, saves the `synthesis` contract as `synthesis.json` in its run dir and replies with that path.`` Line 19: `Hand it the synthesis contract from step 1` becomes ``Hand it the `synthesis.json` path from step 1``.
- [ ] **Step 5: `docs/ARCHITECTURE.md`.** In the ``| `synthesize` |`` catalog row (line 224) the output cell ``| `synthesis` contract |`` becomes ``| `synthesis` contract at `<run_dir>/synthesis.json` |``. In the paragraph at line 242, ``emitting the `synthesis` contract.`` becomes ``emitting the `synthesis` contract, saved as `<run_dir>/synthesis.json`; a skill that invokes it takes the path it reports.``
- [ ] **Step 6: pass-after.** `uv run pytest tests/test_dependency_model_coupling.py tests/test_resilience_skill.py tests/test_shortcut_skills.py -q`: `76 passed`.
- [ ] **Step 7:** done gate, then commit the six files: `feat(discover): synthesize saves synthesis.json in its run dir and replies with the path; resilience, dependency-report and dependency-model take the path (#148)`.

### Task 3: exposure and chaos-plan read the saved `synthesis.json`; exposure names the journeys path

**Files:** `discover/skills/exposure/SKILL.md`, `test-integration/skills/chaos-plan/SKILL.md`, `docs/ARCHITECTURE.md`, `tests/test_exposure_coupling.py`, `tests/test_chaos_skill.py`. **Closes:** items 2, 9. **Needs:** Task 2.

- [ ] **Step 1: tests first.**
  - `tests/test_exposure_coupling.py`: replace `test_skill_writes_the_synthesis_contract_with_the_file_writing_tool_as_exact_json` with `test_skill_reads_the_synthesis_that_synthesize_saved`. On `step2` (same split as today) assert these phrases: ``invoke `discover:synthesize` by name with the same `--ref` ``, ``saves its contract as `<run_dir>/synthesis.json` ``, `never rewrite the contract from the reply`, `use the reported file's directory as the run dir`, ``copy a file with `cp` (unless it is already that file)``, `write a contract handed as text with the file-writing tool as exact JSON`; and `"take what it emits" not in step2`, `step2.count("file-writing tool") == 1`.
  - In `test_skill_hands_journeys_the_run_dir_and_reads_the_saved_file` replace the first phrase with ``invoke `discover:journeys` by name, handing it the run dir and `<scan_root>` as its path`` and add ``for a `--ref` run that is the snapshot, never the live tree``.
  - `tests/test_chaos_skill.py`: append `test_step_two_takes_the_synthesis_path_that_synthesize_reports`. With `step2 = text().split("2. **Work dir and inputs.**", 1)[1].split("3. **Exposure.**", 1)[0]` assert: ``When the synthesis file is still missing, invoke `discover:synthesize` by name``, ``it saves its contract as `synthesis.json` in its own run dir and replies with that path and a summary``, `take the path it reports as the synthesis file and never rewrite the contract from the reply`, ``with `--synthesis <synthesis.json>` and take the `resilience.json` path it reports``; and `"file-writing tool" not in step2`, `"<work_dir>/synthesis.json" not in raw()`. With `step3` sliced the same way between `3. **Exposure.**` and `4. **Environment profile.**`, assert ``hand it the synthesis file so that it does not run `discover:synthesize` again``.
- [ ] **Step 2: fail-before.** `uv run pytest tests/test_exposure_coupling.py tests/test_chaos_skill.py -q`: `3 failed, 89 passed` (the two exposure tests and the new chaos test).
- [ ] **Step 3: exposure step 2** (lines 54-63). Replace the whole step with:

```markdown
2. Obtain the `synthesis` contract. Find the run dir, the directory
   `synthesize` saves its envelopes and its contract in; this prints it and
   writes nothing into the repo:

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/depscan.py <path> [--ref <ref>] --write

   Handed no contract, invoke `discover:synthesize` by name with the same
   `--ref`. It saves its contract as `<run_dir>/synthesis.json` and replies
   with that path and a summary: use the saved file as it is, and never
   rewrite the contract from the reply. If the path it reports is in another
   directory, the ref moved between the two scans: use the reported file's
   directory as the run dir.
   Handed a contract instead, `mkdir -p <run_dir>` and put it at
   `<run_dir>/synthesis.json`: copy a file with `cp` (unless it is already
   that file), or write a contract handed as text with the file-writing tool
   as exact JSON.
   Either way, validate it with `uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py synthesis <run_dir>/synthesis.json`.
   The scan root is `<path>`, or `<run_dir>/snapshot` for a `--ref` run.
```

  `mkdir -p`, the full `uv run --script` form and the step markers are pinned by other tests: keep them. The read-only paragraph before "Usage" already lists `synthesis.json`; do not change it.
- [ ] **Step 4: exposure step 3** (line 67). ``Otherwise invoke `discover:journeys` by name, handing it the run dir. It`` becomes ``Otherwise invoke `discover:journeys` by name, handing it the run dir and `<scan_root>` as its path (for a `--ref` run that is the snapshot, never the live tree). It``. Re-wrap near 80 columns.
- [ ] **Step 5: chaos-plan step 2** (lines 52-57, "Then the inputs" to the end of the step). Replace with, keeping these line breaks:

```markdown
   Then the inputs: use the files given. A missing synthesis file is looked for as `synthesis.json` beside the
   resilience file. When the synthesis file is still missing, invoke `discover:synthesize` by name (same path and
   `--ref`) and ask it for its schema path: it saves its contract as `synthesis.json` in its own run dir and replies
   with that path and a summary, so take the path it reports as the synthesis file and never rewrite the contract
   from the reply. Then, when there is no resilience file, invoke `discover:resilience` by name, asking it for its
   schema path, with `--synthesis <synthesis.json>` and take the `resilience.json` path it reports. The plan and
   report still go to `<work_dir>`.
```

  `tests/test_report_hooks.py:96-98` needs `schema path` within 80 characters after `` `discover:synthesize` `` and `` `discover:resilience` `` with no `.` or `;` between: the text above keeps that. Steps 5, 9 and 10 and the `--synthesis` flag are unchanged; step 10 hands on "the synthesis file this run used", which is now the reported path. In step 3, replace the last two lines (from "When it runs, take") with:

```markdown
   When it runs, hand it the synthesis file so that it does not run `discover:synthesize` again, then take the
   `exposure.json` path it reports and pass that file as `--exposure`. Without an exposure file, omit `--exposure`
   and say in the summary that scenarios are ordered by status alone.
```
- [ ] **Step 6: `docs/ARCHITECTURE.md`** (paragraph at lines 192-194). ``by name when a contract is missing. It executes nothing.`` becomes ``by name when a contract is missing, taking the path of the file each one saves in its own run dir. It executes nothing.``
- [ ] **Step 7: pass-after.** `uv run pytest tests/test_exposure_coupling.py tests/test_chaos_skill.py tests/test_report_hooks.py tests/test_report_skills.py -q`: `130 passed`.
- [ ] **Step 8:** done gate, then commit the five files: `fix(discover,test-integration): exposure and chaos-plan read the synthesis.json that synthesize saved; exposure hands journeys the scan root (#148)`.

### Task 4: `test-integration` prose follow-ups (critique step 1; integration-test-plan Phases 1, 3 and 6)

**Files:** `test-integration/skills/critique/SKILL.md`, `test-integration/skills/integration-test-plan/SKILL.md`, `tests/test_itest_coupling.py`. **Closes:** items 4, 5, 6, 8.

- [ ] **Step 1: tests first.** Add four tests to `TestCrossPluginCoupling` in `tests/test_itest_coupling.py` (sections are sliced by heading and whitespace-collapsed, as the neighboring tests do):
  - `test_critique_emits_an_empty_assessed_list_as_output_location_says`: critique step 1 (between `1. Select the integration and e2e test files.` and `2. Read each file`) contains ``empty `assessed` list: emit it as Output location says``; the whole file does not contain ``emit an empty `assessed` list``.
  - `test_phase1_creates_the_run_dir_first_and_stack_saves_there`: in Phase 1, `index("mktemp -d") < index("Invoke `discover:stack`")`, and it contains ``Hand it the run dir: it saves its contract as `<run_dir>/stack.json` ``.
  - `test_phase3_reply_carries_each_saved_files_path`: Phase 3 contains `each saved file's path and a short summary (the journeys subagent saves two files)`; the raw (uncollapsed) Phase 3 text does not contain `"and the subagent\n"`.
  - `test_phase6_names_a_missing_saved_file_and_reruns_its_phase`: the Phase 6 intro (up to `1. **Boundary selection.**`) contains `If one of the four is absent, name the missing file and re-run that Phase 3 discovery`, `never rebuild a contract from a subagent's summary`, `never start step 1 without all four`.
- [ ] **Step 2: fail-before.** `uv run pytest tests/test_itest_coupling.py -q`: `4 failed, 19 passed` (the four new tests).
- [ ] **Step 3: critique step 1** (lines 45-46) becomes:

```markdown
1. Select the integration and e2e test files. If there are none, the contract has an
   empty `assessed` list: emit it as Output location says, and say so plainly. That is a
   finding, not a failure.
```

- [ ] **Step 4: Phase 1** (lines 40-48). Replace the three paragraphs with:

```markdown
First create a run dir with `mktemp -d "${TMPDIR:-/tmp}/integration-test-plan-XXXXXX"`,
outside the repository. It is the run dir of this phase and of every discovery phase
below.

Invoke `discover:stack` for the target path, and ask it for its schema path. Hand it the
run dir: it saves its contract as `<run_dir>/stack.json`, which the Run report step hands
on. Every other phase depends on knowing the ecosystem, and its contract carries the repo
inventory that all later phases use.

If its `confidence` is `low`, say so before continuing — everything downstream inherits
that uncertainty.
```

  The sentence ``Invoke `discover:stack` for the target path, and ask it for its schema path`` is pinned by `tests/test_report_hooks.py:92`: keep it contiguous.
- [ ] **Step 5: Phase 3** (lines 87-91, from "Each skill saves" to "The reply also carries"):

```markdown
discover skill it invokes for its schema path. Each skill saves its contract in the run
dir under the file name in the table, and the subagent replies with each saved file's
path and a short summary (the journeys subagent saves two files), never the contract
text: the contracts are too large to pass through a conversation. The reply also carries
```

- [ ] **Step 6: Phase 6 intro** (lines 176-179, after "in the main" on line 176):

```markdown
session. If one of the four is absent, name the missing file and re-run that Phase 3
discovery, handed the run dir, before going on: never rebuild a contract from a
subagent's summary, and never start step 1 without all four. `standup_notes` is in the
topology contract, `integration_separation` in the conventions contract, the state
affordances in the state contract, and the verdicts the gap map uses in the critique
contract.
```

- [ ] **Step 7: pass-after.** `uv run pytest tests/test_itest_coupling.py tests/test_report_hooks.py tests/test_report_skills.py -q`: `61 passed`.
- [ ] **Step 8:** done gate, then commit the three files: `docs(test-integration): critique emits an empty list as Output location says; integration-test-plan saves stack.json, names each saved file and handles a missing one (#148)`.

## State (Definition of Done D), for `<run_dir>/synthesis.json`

- **Second run:** the run dir is keyed on repository root plus commit, or `worktree` (`depscanlib/run.py:97-98`), so a re-run replaces the file in place, including under a consumer that read it earlier in the same session. Orchestrators therefore hand the file on (dependency-model to dependency-report, chaos-plan to resilience and exposure) rather than letting the next skill re-run synthesize.
- **Overlapping runs** in one run dir are not supported, as `discover/skills/exposure/SKILL.md` already states.
- **Leftovers of a failed run:** a `synthesis.json` from an earlier run can remain. A skill that invokes synthesize uses the path reported by that invocation, after its step 6 validated the file. Chaos-plan's existing "beside the resilience file" lookup can now pick up an older `synthesis.json`; `chaos_plan.py generate` is the check that the pair agrees.

## Same pattern elsewhere (listed, not fixed)

- `tests/test_contract_refs.py:371-396` (the two id tests) make two mutations in one document but check both from a single call at two independent paths; left as they are.
- `apis.py`: an entry that is not a mapping reads `.workflowId: expected string` rather than `expected object`; unchanged.
- `discover/skills/stack/SKILL.md:30-34` and `topology/SKILL.md:30-34` use the older clause shape ("Emit the contract as your reply ... also save it"); small contracts, permitted by `docs/ARCHITECTURE.md:16`.
- `docs/ARCHITECTURE.md:196` says stack and topology "stay in the reply" when "invoked directly": checked, still true of a standalone invocation; integration-test-plan and `report:profile` hand a run dir. Unchanged.

## Review checklist (for the task reviewer)

- Definition of Done A: the five done-gate commands ran after each task and their output is shown, with fail-before and pass-after.
- Task 1: every condition in `apis.py` is unchanged, only messages differ; the sensitivity edit to `contractrefs.py` is reverted and the two copies are still identical (`cmp discover/scripts/contractrefs.py report/scripts/runreport/contractrefs.py`).
- Task 2: no frontmatter, schema or version changed; the Mermaid block in `docs/ARCHITECTURE.md` is byte-identical.
- Task 3: exposure still says nothing is written into the target; chaos-plan has no line over 120 columns and no `<work_dir>/synthesis.json`.
- Task 4: no line of `integration-test-plan/SKILL.md` exceeds 92 columns; `discover:stack` is not edited.
- No file outside each task's list changed.

## Follow-ups for the main session (not part of this plan)

- Ask Eric Decision 1 before dispatching Task 2. Tasks 1 and 4 do not depend on it.

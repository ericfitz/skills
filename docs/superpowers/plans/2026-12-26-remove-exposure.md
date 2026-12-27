# Remove `discover:exposure` and graphify: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Delete the exposure skill and everything that exists only to serve it, leaving every other skill working as it does today without an exposure file.

**Architecture:** Consumers first (resilience, chaos-plan, report), the producer and its run-file rows last, so that each commit passes the exit criteria.

**Tech Stack:** Python (standard library scripts run with uv), JSON Schema, pytest, bash.

**Spec:** `docs/superpowers/specs/2026-12-26-remove-exposure-design.md`

## Global Constraints

- Delete; do not replace. No compatibility code, no migration, no message saying exposure is absent.
- No plugin version and no `contract_version` value changes.
- Dated files under `docs/superpowers/` and the existing ADRs are not edited.
- A test for deleted behavior is deleted. A test that only uses an exposure file as its sample for behavior that stays is pointed at another file.
- Each task ends with all five commands under "Exit criteria" in `CLAUDE.md` passing, then one commit.
- Line numbers below are from commit 28def3d; search by name if they have moved.

## Review Focus

- A run that still holds `synthesis.exposure.json` from before: resilience ignores it (Task 1).
- A run that still holds `exposure.json` and `synthesis.exposure.json`: the report renders from `synthesis.json` and does not mention them (Task 3).
- A plan with a proposed scenario whose mode was not accepted is still refused, though the function that held the rule is gone (Task 2).
- A new chaos plan is still recognized by the report, whose list of required keys names two removed ones (Task 2).
- `journeys.json` and `docs/journeys.md` still validate and still appear in the report (Tasks 3 and 4).

---

### Task 1: Resilience stops reading exposure

**Files:**
- Modify: `discover/scripts/resiliencelib/{evidence,check,render}.py`, `discover/scripts/resilience_{evidence,check,report}.py`, `discover/skills/resilience/SKILL.md`, `discover/references/contracts/{resilience,synthesis}.schema.json`, `discover/references/contracts/examples/resilience.example.json`, `tests/fixtures/run_report/full/resilience.json`
- Test: `tests/test_resilience_*.py`; `tests/test_exposure_enrich.py` (delete the two tests at 313 and 330 that feed the enriched copy to resilience, and `reader_inputs` if then unused); `tests/test_runfiles_pipeline.py` (drop `synthesis.exposure.json` from `SYNTH`)

**Interfaces:**
- Produces: `load_run_inputs(run) -> tuple[dict, dict]` (synthesis, scan); `build_worklist(synthesis, scan, modes)`; `check_documents(contract, synthesis, scan, modes, *, scan_root=...)`. The `exposure` parameter goes from each; other parameters keep their names and order.

- [ ] **Step 1: Write the failing test** in `tests/test_resilience_run.py`, using that file's existing run helpers: `test_a_leftover_synthesis_exposure_file_is_ignored`. Write `synthesis.exposure.json` with the content `{"not": "a synthesis"}` straight into the run directory (`Path.write_text`, not the resolver), run `resilience_evidence.py`, assert exit 0 and that the output has no `exposure` key and no item has `journeys`.
- [ ] **Step 2: Run it.** `uv run pytest -q tests/test_resilience_run.py -k leftover`. Expected: FAIL.
- [ ] **Step 3: Remove** from `evidence.py` `_without_journeys`, `_journeys`, the stale-copy check, the `label` parameter of `_check_health` if only one value is left, the item's `journeys` and the worklist's `exposure`; from `check.py` the journeys comparison (330-332); from `render.py` the journeys paragraph; from the resilience schema the `exposure` input flag (and its `required` entry) and the finding's `journeys`. In the synthesis schema's `required_for` description drop only the clause about journeys. Update the skill text and the two JSON examples.
- [ ] **Step 4: Update the other resilience tests** and run `uv run pytest -q tests -k resilience`. Expected: PASS.
- [ ] **Step 5: Exit criteria, then commit** `refactor(discover): resilience no longer reads exposure`.

### Task 2: Chaos plans without journeys

**Files:**
- Modify: `test-integration/scripts/chaos_plan.py`, `test-integration/scripts/chaoslib/{inputs,generate,check,render,protocol}.py`, `test-integration/skills/chaos-plan/SKILL.md`, `test-integration/references/contracts/chaos-plan.schema.json` and its example, `test-integration/.claude-plugin/plugin.json` (description only; then `uv run scripts/gen_codex_manifests.py`)
- Modify, because they read the plan: `report/scripts/runreport/{inputs,model,plans,journeys}.py`, `tests/fixtures/run_report/full/chaos-plan.json`
- Test: `tests/test_chaos_*.py`, `tests/chaos_fixtures.py`, `tests/chaos_run.py`, `tests/test_run_report_*.py`; `tests/test_report_hooks.py` (91-97 slice the skill by the old step numbers and require `discover:exposure`); `tests/test_runfiles_pipeline.py` (drop `exposure.json` from the `chaos_plan.py generate` row)

**Interfaces:**
- Produces: `sort_key(scenario) -> tuple[int, str]` = (status index, id); `build_plan` without its `exposure` parameter, the rest unchanged; `VERIFY_STEPS: list[str]` in `generate.py`; a scenario's `priority` is `{"rank": int}`.

- [ ] **Step 1: Write the failing tests** in `tests/test_chaos_generate.py`:
  - `test_scenarios_are_ordered_by_status_then_id`: findings given in shuffled order, with two of equal status, come out `gap` before `covered` and by id within a status; ranks are 1..n; each `priority` equals `{"rank": n}`.
  - `test_the_plan_has_no_journey_fields`: none of `journey_ordering`, `journeys` at the top level, `exposure_contract_version`, `journey_source` in `inputs`, `exposure_basis`, `exposed_journeys`, `journey_baseline` in a scenario.
- [ ] **Step 2: Run them.** `uv run pytest -q tests/test_chaos_generate.py -k "status_then_id or no_journey_fields"`. Expected: FAIL.
- [ ] **Step 3: Generator and contract.** Remove `read_exposure`, `_exposure`, `_top` (both copies), `proven_rank`, `rationale_for`, `journey_baseline_for`, `NO_EXPOSURE_REASON`, `JOURNEY_BASELINE_SKIPPED_NOTE`, `CRITICALITIES`, `LINK_STATUSES`, `JOURNEY_SOURCES`, and the fields the spec lists. `verify_steps_for(bool)` becomes `VERIFY_STEPS`, today's three steps for a scenario without journeys. The schema's `scenarios` description states the order as status (`gap` first, `covered` last), then id. The command's summary line loses `journey_ordering`.
- [ ] **Step 4: Protocol text** (`protocol.py`). Step 2 begins: "Before each injection, observe normal behavior: confirm that the scenario's expected signals are currently quiet. If a signal is not quiet, do not inject; tell the user. Then choose the injection method" and continues unchanged. Step 4 begins: "While the fault is active, compare what you observe with the scenario's expected_signals. Judge by pass_criterion:" and continues unchanged.
- [ ] **Step 5: Checker.** Remove `_check_exposure`, first moving its rule "a proposed scenario's mode must be in inputs.accepted_proposed" into `_check_identity` with the same message; keep that rule's test. `_check_priority(scenarios, out)` keeps the rank and order checks. Also remove the ordering, journeys and exposure-version block of `_check_top`, the `journey_baseline` half of `_check_baseline_and_restore`, and the exposed-journeys wording of the verify-steps error.
- [ ] **Step 6: Page.** `render.py` loses the ordering banner and facts, the "Exposed journeys" part, the baseline note and the criticality and rationale text. The scenario summary keeps the rank.
- [ ] **Step 7: Report.** In `inputs.py` drop `journey_ordering` and `journeys` from the `chaos-plan` signature; in `model.py` drop `chaos_of_journey` and both `exposed_journeys` loops; in `journeys.py` drop the "Chaos scenarios" row; in `plans.py` drop the "Criticality" and "Exposed journeys" columns.
- [ ] **Step 8: Skill text.** Remove step 3 (Exposure) and renumber the steps and every reference to a step number. Rewrite the skill's own copy of protocol steps 2 and 4 (193-208) to match `protocol.py`. Remove the "Exposure statuses" paragraph, the exposure mentions in the description, intro, outputs and summary, and "rationale" from the list of compared texts. The ordering bullet becomes: "Scenarios are ordered by status (`gap` first, `covered` last), then id." The "A plan generated before..." paragraph becomes: "A plan made by an older version of this skill can fail `check` (exit 1) and be refused by the report (exit 2), because `contract_version` is unchanged. Regenerate it with `generate ... --force`; a plan that already holds results cannot be regenerated without losing them, so keep it as a record."
- [ ] **Step 9: Update the other tests** and run `uv run pytest -q tests -k "chaos or run_report"`. Expected: PASS.
- [ ] **Step 10: Exit criteria, then commit** `refactor(test-integration): chaos plans no longer use journeys`.

### Task 3: The report drops exposure

**Files:**
- Modify: `report/scripts/runreport/{inputs,runinputs,model,system,journeys,render,summaries}.py`, `report/skills/project/SKILL.md`, `report/references/contracts/summaries.schema.json` and its example, `tests/fixtures/run_report/full/summaries.json`
- Delete: `tests/fixtures/run_report/full/{exposure,synthesis.exposure}.json`
- Test: `tests/test_run_report_*.py`, `tests/run_report_fixtures.py`, `tests/test_report_skills.py`, `tests/test_report_hooks.py`, `tests/fixtures/run_report/summaries/bad-cite.json`; `tests/test_runfiles_pipeline.py` (drop both keys from the `project_report.py` row, and add a one-line `NOT_READ_BY_A_SCRIPT` entry for each exposure key nobody reads any more; Task 4 deletes it)

**Interfaces:**
- Produces: `resilience_section(ctx)` in `system.py`, registered as `("resilience", "Resilience", resilience_section)`; summary key `resilience` in place of `exposure`.

- [ ] **Step 1: Write the failing test** in `tests/test_run_report_inputs.py`: `test_leftover_exposure_files_are_ignored`. Take a run that holds the fixture's sealed contracts, write `exposure.json` and `synthesis.exposure.json`, each holding `{}`, straight into the run directory, load the bundle, and assert that neither is in `bundle.inputs` and that `bundle.synthesis()` equals `synthesis.json`.
- [ ] **Step 2: Run it.** `uv run pytest -q tests/test_run_report_inputs.py -k leftover`. Expected: FAIL.
- [ ] **Step 3: Remove** the `exposure` and `synthesis-exposure` kinds, their signatures, versions and labels, `_SCHEMA_FROM`, the "synthesis: using" note, `Bundle.synthesis_kind()` (its callers use `"synthesis"`), `links_of_journey` and the "Dependencies reached" row, `_exposure_block`, and `_statistics` and `_LINK_WORDING` if nothing else uses them. The section's default summary reads "Resilience: output supplied." or "Resilience: output not supplied."
- [ ] **Step 4: Update the other tests.** Graph tests in `test_run_report_system.py` that load `synthesis.exposure.json` load `synthesis.json`. Run `uv run pytest -q tests -k report`. Expected: PASS.
- [ ] **Step 5: Exit criteria, then commit** `refactor(report): drop the exposure section`.

### Task 4: Delete the skill, its run files and its documentation

**Files:**
- Delete: `discover/skills/exposure/`, `discover/scripts/{exposure,exposure_report,pathguard}.py`, `discover/scripts/exposurelib/`, `discover/scripts/reportlib/exposure.py`, `discover/references/contracts/exposure.schema.json`, `discover/references/contracts/examples/exposure.example.json`, `tests/test_exposure_*.py`, `tests/exposure_{fixture,gate}.py`, `tests/fixtures/exposure/`, `tests/test_pathguard.py`
- Modify: `scripts/runfiles.py` (then `uv run scripts/gen_runfiles.py`), `discover/requirements.json`, `scripts/verify-marketplace.sh`, `pyproject.toml`, `README.md`, `docs/ARCHITECTURE.md`, `discover/references/running-discovery.md`, `test-api-workflows/skills/arazzo/SKILL.md`, the Codex manifests (`uv run scripts/gen_codex_manifests.py`)
- Test: `tests/test_runfiles_*.py`, `tests/runfiles_structure.py` (the `ARGUMENTS` rows at 303-311), `tests/test_chaos_skill.py` (599 and 620), `tests/test_resilience_skill.py` (221), `tests/test_journeys_gate_doc.py`, `tests/discover_origins.py`, `tests/test_discover_origins.py`, `tests/test_dependency_model_{coupling,references}.py`

- [ ] **Step 1: Change `tests/test_runfiles_table.py` first:** drop the five exposure rows, and drop `synthesis.exposure.json` and `exposure.json` from the `derived` lists of `resilience.json` and `chaos-plan.json`. Run it. Expected: FAIL.
- [ ] **Step 2: Remove the same rows** from `scripts/runfiles.py`, regenerate the copies, run it again. Expected: PASS.
- [ ] **Step 3: Delete the files listed above.** Before deleting an exposure test, check whether it is the only test of something that stays (`contractrefs`, `reportlib`, the run-file resolver). Move such a test to that feature's test file and name it in the task report.
- [ ] **Step 4: Repoint shared tests.** `test_journeys_gate_doc.py` keeps its `contractrefs.journey_errors` assertions; `test_restored_journey_keeping_trim_reason_is_rejected` uses `journey_errors` instead of `load_journeys`. `test_runfiles_lifecycle.py` 298-306 uses `resilience.html` and `resilience.json`. `test_runfiles_core.py` 376 needs another dotted key: `arazzo.vacuum.json`. In `test_runfiles_pipeline.py` remove only the exposure stages.
- [ ] **Step 5: Documentation and lists.** Remove the skill from `verify-marketplace.sh` (the skill list and both script lines), `exposurelib` from `pyproject.toml`, the graphify entry and the exposure mention in the `uv` entry's `why` from `requirements.json`, and the skill from `README.md`, `ARCHITECTURE.md` (node, edges, catalog, prose, the `pathguard.py` mention), `running-discovery.md` and the arazzo ordering note. Correct what the README (227) and `ARCHITECTURE.md` (267) say about chaos-plan's priority: it comes from the finding's status, not from journeys. In the README's list of removed flags `--exposure` stays. Render the Mermaid graph with the command in `CLAUDE.md` and confirm it exits 0.
- [ ] **Step 6: Search.** Run `rg -il --hidden -g '!.git' -g '!HANDOFF.md' 'graphify|exposure|exposed_journeys|journey_ordering|journey_baseline'`. Outside `docs/superpowers/` and `docs/adr/`, account for every file in the task report; only the leftovers the spec's "Done when" allows, and the new tests that name the removed fields and leftover files, may remain.
- [ ] **Step 7: Exit criteria, then commit** `feat(discover)!: remove the exposure skill and graphify`.

### After the last task (main session)

- [ ] `branch-reviewer` and `graybeard` on the whole branch, then ask Eric about merging and pushing `main`.
- [ ] After `main` is pushed: correct the note on issue #204 that suggests reusing exposure's call graph.

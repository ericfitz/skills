# Remove `discover:exposure` and graphify

Status: approved by Eric, 2026-12-26.

## Decision (Eric, 2026-12-26)

graphify is no longer used. `discover:exposure` needs it and has no fallback, so the skill is removed rather than
moved to another engine. What is lost: journey-to-dependency links, and the ordering of chaos scenarios by the
criticality of the journeys that reach a dependency. This section is the record of the decision; there is no ADR.

## Rule

Remove the feature, every branch that exists only to serve it, and every message that says it is absent. Consumers
otherwise behave as they do today when a run has no exposure file. Nothing replaces the feature.

## Changes

1. **discover.** Delete `skills/exposure/`, `scripts/exposure.py`, `scripts/exposure_report.py`,
   `scripts/exposurelib/`, `scripts/reportlib/exposure.py`, `scripts/pathguard.py` (only `exposure.py` uses it), the
   exposure schema and its example, and the graphify entry in `requirements.json`. The rest of `reportlib` stays: the
   resilience and dependency reports use it. `discover:journeys` stays: other skills use it.
2. **discover:resilience.** It stops reading `synthesis.exposure.json`. The worklist's `exposure` flag and item
   `journeys`, the contract's `exposure` input flag and finding `journeys[]`, the stale-copy check and the rendering
   of journeys go. The synthesis schema's description of `required_for` stops mentioning journey ids.
3. **test-integration:chaos-plan.** `generate` stops reading `exposure.json`; the skill's exposure step goes.
   - Removed from the contract: `inputs.exposure_contract_version`, `inputs.journey_source`, `journey_ordering`,
     `journeys`, and per scenario `exposure_basis`, `exposed_journeys`, `journey_baseline`, `priority.criticality`
     and `priority.rationale` (without journeys it only repeats the status).
   - Scenarios are ordered by status, then id. The schema's description of `scenarios`, which the page prints, says so.
   - The run protocol and verify steps no longer mention journeys. The page loses the ordering banner and facts, the
     "Exposed journeys" part and the baseline note. The command's summary loses `journey_ordering`.
   - The rule that a proposed scenario's mode must be in `inputs.accepted_proposed` stays; it moves out of
     `_check_exposure`.
4. **report:project.** The exposure input, `synthesis.exposure.json` and the exposure block go, with the journey
   card's "Dependencies reached" and "Chaos scenarios" rows, which nothing else fills. The keys the report requires
   of a chaos plan match the new contract. The section "Exposure and resilience" becomes "Resilience", and its
   summary key `exposure` becomes `resilience`. The chaos-plan table loses its journeys and criticality columns.
5. **Run files.** `scripts/runfiles.py` loses its five exposure rows and the two `derived` references to them; all
   copies are regenerated with `scripts/gen_runfiles.py`.
6. **Derived files and docs.** `verify-marketplace.sh`, `pyproject.toml`, the description in
   `test-integration/.claude-plugin/plugin.json`, the Codex manifests, `README.md`, `docs/ARCHITECTURE.md` (graph
   re-rendered), `running-discovery.md` and the arazzo skill's ordering note. Dated specs, plans, decisions and
   existing ADRs are history and stay as written.
7. **Tests.** Delete the exposure tests, their fixtures, `exposure_fixture.py`, `exposure_gate.py` and
   `test_pathguard.py`. A test that only uses an exposure file as its sample for behavior that stays is pointed at
   another file, not deleted. `test_journeys_gate_doc.py` keeps its `journey_errors` checks. One test covers the new
   scenario order.
8. **Issue #204** suggests reusing exposure's call graph. When this lands, correct that note.

## Defaults

- Existing runs: leftover exposure files are ignored, because every lookup goes through the run-file table and no row
  names them. No migration.
- A chaos plan, `resilience.json` or `summaries.json` made before this change may fail the new schemas; generate it
  again. No compatibility code. The chaos-plan skill keeps its warning that regenerating loses recorded results.
- Contract and plugin versions do not change until Eric declares a release.

## Done when

- `rg -i --hidden -g '!.git' 'graphify|exposure|exposed_journeys|journey_ordering|journey_baseline'` finds only: dated
  documents under `docs/superpowers/`, existing ADRs, the list of removed flags in `README.md`, the tests that ban the
  old `--exposure` flag, the tests that name removed fields or leftover files, and unrelated uses of the word. The untracked `HANDOFF.md` does not count.
- The five CI checks pass.

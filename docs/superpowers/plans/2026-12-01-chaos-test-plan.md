# Chaos Test Plan (`test-integration:chaos-plan`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `test-integration:chaos-plan`, which turns `discover:resilience` findings (plus the synthesis inventory, an optional exposure contract and a user-supplied environment profile) into a versioned chaos test plan with an embedded run protocol and an HTML report. It generates the plan; it never runs it.

**Architecture:** A stdlib-only script (`test-integration/scripts/chaos_plan.py` over `chaoslib/`) reads the saved contract files defensively, builds one scenario per (dependency, failure mode) deterministically, checks its own output against the schema and the cross-field rules, and writes it atomically outside the analyzed repository. A second script renders the plan to offline HTML with the plugin's own small renderer. The skill's prose obtains the input files (by path, or by invoking the producing `discover` skills by name), asks the dev owner for the environment profile and for acceptance of proposed modes, and runs the scripts.

**Tech Stack:** Python >= 3.11 stdlib only (`uv run --script`), pytest, ruff. No new shell scripts.

**Spec:** `docs/superpowers/specs/2026-11-30-chaos-test-plan-design.md` (issue #51). Sibling specs: `2026-11-30-resilience-gap-analysis-design.md` (#50) and `2026-11-30-journey-exposure-design.md` (#54, including its Amendments). Executors read all three.

## Global Constraints

- The skill and its scripts execute nothing against any environment and write nothing into the analyzed repository. The only files written are the plan and the HTML report, both outside the resilience contract's `target`.
- No secret values anywhere: only the names of secrets and settings. `details.default` of a config dependency and every other value field outside the whitelist in Task 4 never reach the plan.
- Factual claims carry `file:line`; inferred but unconfirmed claims go in `assumptions[]`.
- Other plugins' output is consumed as saved contract files handed to the scripts, or by invoking the producing skill by name. Nothing under `test-integration/` reads, imports or runs anything under `discover/` by path. Tests under `tests/` may read both plugins.
- Do NOT bump any plugin or contract version. `test-integration/.claude-plugin/plugin.json` stays at `1.1.0`. The new contract starts at `"contract_version": "1.0.0"` (a first value, not a bump).
- Every CLI failure is exactly one `{"error": "..."}` JSON object on stderr and exit 2, with empty stdout and no traceback, for any input shape. `check` alone also has exit 1 (invalid plan, one error per line on stdout).
- Status order, worst first, used for rollup and for ordering: `gap`, `partial`, `not_assessable`, `covered`.
- Scenario id is `<dependency-id>/<mode>`.
- `--accept-proposed` is the only way a `proposed: true` finding becomes a scenario.
- American English in code, comments and docs. The word "subagent" does not appear in the new SKILL.md.
- Work on branch `feat/51-chaos-plan`. No pull request, no merge, no push; the final task reports and waits.
- Per-task gate (run from the repo root before each commit, show each tail): the task's focused tests, then
  `uv run ruff check .` / `uv run ruff format --check .` / `uv run scripts/gen_codex_manifests.py --check` / `REPO="$PWD" bash scripts/verify-marketplace.sh`.
  `verify-marketplace.sh` defaults `REPO` to a fixed checkout path (`scripts/verify-marketplace.sh:8`), so `REPO="$PWD"` is required in a worktree. Tasks 8 and 9 also run `uv run pytest -q`.
- `$SCRATCH` in commands below is the session scratchpad directory; nothing temporary is written into the repository.
- Shell and tools: the Bash tool runs zsh (unquoted `$VAR` is not word-split; a bare word starting with `=` is a command path). Python only via `uv run`; never `python`, `pip` or a hand-activated venv. `ruff` is the only linter and formatter. Search with `rg` and always give an explicit path. Anything beyond a one-liner goes in a script file run with `bash` and `set -euo pipefail`; any bash script must pass `shellcheck` (SC1091 is the expected note for sourced files). Node comes from nvm: prefix with `export NVM_DIR=~/.nvm; . "$NVM_DIR/nvm.sh"`.

## Verified in the planning session (main at f182e16)

- **How `test-integration` may consume `discover`.** By skill name or by a contract handed over, never by path: `test-integration/skills/integration-test-plan/SKILL.md:27` ("Do not attempt to reach `discover`'s files by path"), `docs/ARCHITECTURE.md:25` ("Skills call each other by name, never by path"), and `tests/test_itest_coupling.py:30` asserts every `${CLAUDE_PLUGIN_ROOT}` reference in a test-integration skill resolves inside `test-integration/` with no `..`. Saved output files (`<run_dir>/resilience.json`, `<run_dir>/exposure.json`) and user-supplied paths are contract hand-offs and are permitted. Running `depscan.py` to find a run dir is not.
- **`validate.py` is not usable at runtime.** It lives at `discover/scripts/validate.py` with `CONTRACTS` fixed inside discover (line 16); `tests/schema_check.py:12` only re-exports it for tests. Its subset is `type`, `enum`, `required`, `properties`, `additionalProperties`, `items`, `minItems`, `maxItems` and local-file `$ref`; no `const`, `pattern` or `oneOf`. Decision: the plugin ships its own validator of the same subset (`chaoslib/schema.py`, about 50 lines), and a parity test compares it with `tests/schema_check.validate` on the example and on mutated documents. `tests/test_itest_contracts.py` already validates every test-integration example with `schema_check`, so the schema is written in that subset without `$ref`.
- **`failure-modes.json` is not a published contract.** It is at `discover/references/failure-modes.json` (outside `references/contracts/`) and is loaded by an in-plugin relative path (`discover/scripts/resiliencelib/modes.py:6`). Decision: the mapping file's `modes` keys are the plugin's pinned copy of the vocabulary, and a repo test compares that key set with discover's file (Task 2).
- **No `scripts/` dir exists in `test-integration` today.** The marketplace convention is `<plugin>/scripts/<entry>.py` plus a `<name>lib/` package (`discover/scripts`, `test-api-fuzzing/scripts/cats_tool.py` with `catslib/`). Tests put several plugins' script dirs on `sys.path` in one process, so the new top-level names (`chaos_plan`, `chaos_report`, `chaoslib`) must not collide with any other plugin's; there is no top-level `validate.py` or `jsonargs.py` here.
- **`verify-marketplace.sh`.** Entry format `"plugin:category:skill1,skill2,..."` (line 41); the current entry is `"test-integration:development:conventions,critique,integration-test-plan,state"` (line 49); `chaos-plan` sorts first. The `SCRIPTS` presence array starts at line 115.
- **Pinned lists outside CLAUDE.md's checklist.** `tests/test_itest_coupling.py:17` pins the skill list; `tests/test_itest_contracts.py:29` pins the schema list; `pyproject.toml:38` (`known-first-party`) and `:51` (ty `extra-paths`) list script packages; `docs/ARCHITECTURE.md:162` says `integration-test-plan` "is the only orchestrator in the marketplace that spans plugins".
- **Codex manifests.** `scripts/gen_codex_manifests.py` emits `.agents/plugins/marketplace.json` and `<plugin>/.codex-plugin/plugin.json` from the Claude manifests, and a per-skill `agents/openai.yaml` only for `disable-model-invocation: true`. A new skill alone changes nothing generated; the description edits in Task 8 change exactly those two JSON files.
- **Expected signals exist only on remediation items.** `resilience.schema.json:296` defines `expected_signal` under `remediation[]`, and `:257` says remediation is "Empty for `covered` and `not_assessable`". A `covered` finding therefore has handling evidence and no expected signal (Design Change 1).
- **Exposure links.** `exposure.schema.json` says links exist only for run-lifecycle services and packages with a loading site, that a dependency with no link was not analyzed, and that `not_reached` and `unresolved` must be treated as possibly exposed. Network, config, security and platform dependencies never have links. `discover:resilience --exposure` takes `synthesis.exposure.json` (`discover/skills/resilience/SKILL.md:30`); this skill needs `exposure.json`, a different document.
- **Discover's run dir is outside the repository.** It is `<system temp dir>/dependency-model-<hash>` (`discover/scripts/depscanlib/run.py:98`, `discover/references/running-discovery.md:46`), and `target` is the repo path, so a plan written beside `<run_dir>/resilience.json` is not inside `target`.
- **Hostile JSON on Python 3.13.1 here.** `json.loads` raises `RecursionError` for 100,000 nested arrays and `ValueError` ("Exceeds the limit (4300 digits)") for a 5,000-digit integer.
- **The three published examples agree.** `resilience.example.json`, `synthesis.example.json` and `exposure.example.json` share `target` `/abs/path/to/repo`, no `ref`, and the ids `service:postgres-primary` and `network:postgres-5432`, so they are the generator's golden input.

## Design changes and resolved gaps (author's calls; need sign-off)

Status: PROPOSED. Items 1 to 3 add to or depart from the approved spec text; Task 1 does not start until the main session has recorded acceptance of them (as an Amendments section in the spec, as #54 did). Items 4 to 13 are within "Left to the builder" or the builder-check resolutions (item 11 reshapes one scenario field the spec names) and are listed so they are not silent.

1. **Design Change 1: expected signals for existing handling.** The spec says expected signals come "from #50", but #50 emits them only for `partial` and `gap`. Each `handling[]` item of a finding becomes an expected signal with `source: handling` (kind `metric`, `log` or `alarm` when the handling kind is that; `behavior` for every other handling kind; `evidence` is the handling's `file:line`), and each remediation `expected_signal` becomes one with `source: remediation`. A `covered` scenario is judged against its `handling` signals. Without this a `basis: target` criterion has nothing to judge.
2. **Design Change 2: criticality for dependencies the exposure analysis did not cover, and what the literal rule yields.** A scenario's criticality is the highest `business_criticality` among all its links, whatever their status (the spec's rule). (Superseded: criticality is the highest among all journeys, and the sort key is criticality, status, proven, id; see the spec Amendments 'Ordering when criticality ties' and 'Partial exposure links'.) A dependency with no link at all (`exposure_basis: not_analyzed`; every network, config, security and platform dependency) is treated as possibly exposed to every journey and takes the highest criticality of any journey, because the exposure contract says absence of a link is not evidence of non-exposure. Consequence, derived by hand from the published examples (Task 5's tests confirm it): all eight scenarios are `critical`, so the order is by status alone and is the same with and without the exposure file. The exposure schema describes links as one per (journey, analyzed dependency) pair, so every analyzed dependency usually ties at the highest journey criticality and this will be the usual result. Two alternatives were not taken because they change the approved rule: (B) break ties with proven `reachable` links first, which ranks an unproven link lower and the spec forbids that; (C) let a network, config or security dependency inherit the links of the service it is related to through `related_ids`, which is an inference. Final tie-break here is the scenario id.
3. **Design Change 3: `not_assessable`.** In priority order it sits where the rollup puts it (`gap`, `partial`, `not_assessable`, `covered`); the spec's priority sentence names only three statuses. Its pass criterion has `basis: current` and it usually has no expected signals; the scenario carries `limited: true`.

**Controller rulings (override the plan text where they differ):** (R1) Design Changes 1-4 are ACCEPTED and recorded as spec Amendments. (R2, SUPERSEDED by the final-review ruling below) Priority tie-break for Design Change 2 was option B: `sort_key` became `(criticality index with null last, proven index, status index in STATUSES, id)` where `proven index` is 0 when at least one of the scenario's exposed journeys at the scenario's top criticality has link_status `reachable`, else 1; the rationale names whether the top criticality is proven or only possible. Task 5 tests and the `priority` checker rule in Task 6 follow this key. This keeps ordering meaningful when every scenario ties at `critical`. (R3, final-review ruling, supersedes R2) `sort_key` is `(criticality index with null last, status index in STATUSES, proven index, id)`: status BEFORE proven, because the R2 key ranked covered service scenarios above gap network scenarios of equal criticality; and a journey with no link for a dependency counts as possibly exposed to it, so a linked dependency's criticality is the highest criticality of all journeys (partial exposure input is accepted).
4. **`--accept-proposed` takes failure-mode names** (`replica_lag`), comma-separated or repeated, and applies to every dependency with that proposed mode. A name that is a vocabulary mode, or that matches no proposed finding, exits 2. An accepted proposed mode has no mapping entry, so its scenario has `no_injection_method: true`.
5. **Vocabulary drift is rejected.** A non-proposed finding whose mode is missing from the mapping file exits 2 naming the mode; so does a proposed finding whose mode is in it.
6. **Targets.** The primary target is the scenario's dependency from the synthesis inventory. Its `related_ids` in the five non-package categories become `related` targets (the hostname and port of a service come from its related network entry). A dependency or related id absent from the inventory, or one whose evidence has no `file:line` entry (a bare path such as `go.mod`), is emitted `unresolved: true` with a reason and an assumption. Evidence is copied from the contract and is not re-resolved against the repository, which the generator never reads.
7. **Result record** is a `result` field on each scenario, `null` when generated, filled in place by the executing agent, and checked by `check` when present.
8. **Environment profile format**: a JSON object with optional `name`, `cloud`, `addressing` (`[{name, value}]`) and `do_not_touch` (`[{resource, reason}]`). No guard inspects it for secret values; the SKILL.md rule is the only control (anti-goal: heavy safety machinery).
9. **Output.** Default plan path is `chaos-plan.json` beside the resilience file; the report defaults to `chaos-plan.html` beside the plan. Both refuse a path inside `target` and refuse to replace an existing file without `--force`.
10. **Resilience `assumptions[]` are carried forward** onto the scenarios their `finding_ids` name (finding ids and scenario ids are the same strings).
11. **Restore text lives on each injection method; the scenario carries only `verify_steps`.** The spec lists "restore and verify steps" on the scenario, but the restore action depends on the method chosen. A `no_injection_method` scenario therefore has no restore text; protocol step 3 sends the agent to the user for it.
12. **Plugin description text is edited** in `test-integration/.claude-plugin/plugin.json` and `.claude-plugin/marketplace.json` to name the new skill (both enumerate the plugin's skills today). No version changes; the Codex manifests are regenerated from them.
13. **The readers enforce what #50's checker guarantees** and this plugin cannot run: a finding id equal to `<dependency_id>/<failure_mode>`, at least one handling item on a `covered` finding, and `file:line` citations. A document that breaks these is an input error, never an internal one.

## Review Focus

1. The exposure argument is the wrong document (`synthesis.exposure.json`, which is what `discover:resilience --exposure` takes): exit 2 naming the mix-up, never a plan that silently reports "no journey ordering". Test in Task 4.
2. A finding's dependency is missing from the synthesis inventory, its category was not discovered, or its evidence is a bare path: the scenario is kept with an unresolved target and an assumption, never dropped. Tests in Task 5.
3. Resilience, synthesis and exposure files come from different analyses (different `target` or `ref`): exit 2 and nothing written. Tests in Tasks 4 and 6.
4. Re-running over an existing plan in which the agent has filled `result` records: refused without `--force`, bytes untouched. Test in Task 6.
5. A category is `failed`, `not-run` or absent in the resilience coverage, or there are no findings at all: the plan and the banner say no scenarios exist for it and that this is not a statement that nothing needs testing. Tests in Tasks 5 and 7.

## File structure

| File | Responsibility |
|---|---|
| `test-integration/references/contracts/chaos-plan.schema.json` | The contract |
| `test-integration/references/contracts/examples/chaos-plan.example.json` | Worked example: the generator's output for the three published discover examples |
| `test-integration/references/injection-methods.json` | The one table: method classes and the mode-to-class mapping |
| `test-integration/scripts/chaoslib/cli.py` | `ChaosError`, JSON-error argument parser, guarded entry point, JSON reading, exclusive atomic write, destination check |
| `test-integration/scripts/chaoslib/schema.py` | The plugin's own schema-subset validator and schema loader |
| `test-integration/scripts/chaoslib/methods.py` | Load and validate the table |
| `test-integration/scripts/chaoslib/inputs.py` | Defensive readers for the resilience, synthesis, exposure and profile documents |
| `test-integration/scripts/chaoslib/protocol.py` | `RUN_PROTOCOL`, the six embedded steps |
| `test-integration/scripts/chaoslib/generate.py` | `build_plan` (pure) |
| `test-integration/scripts/chaoslib/check.py` | `check_plan`: schema plus cross-field rules |
| `test-integration/scripts/chaoslib/markup.py`, `render.py` | Escaping and page helpers; `render_plan` |
| `test-integration/scripts/chaos_plan.py`, `chaos_report.py` | CLIs |
| `test-integration/skills/chaos-plan/SKILL.md` | The skill |
| `tests/chaos_fixtures.py`, `tests/test_chaos_*.py` | Fixtures and tests |

---

### Task 1: Contract schema and provisional example

**Files:**
- Create: `test-integration/references/contracts/chaos-plan.schema.json`, `test-integration/references/contracts/examples/chaos-plan.example.json`, `tests/test_chaos_contract.py`
- Modify: `tests/test_itest_contracts.py:31-38` (add `"chaos-plan.schema.json"` first in the expected list)

**Interfaces:**
- Produces: the schema below. Every object has `additionalProperties: false` and every listed key is required. Only the keywords `type`, `enum`, `required`, `properties`, `additionalProperties`, `items`, `minItems`, `maxItems`, `description`, `title`, `$schema`.

Top level:

| Key | Shape |
|---|---|
| `contract_version` | string |
| `target` | string, absolute path of the analyzed repository |
| `ref` | `{name, commit}` or null |
| `inputs` | `{resilience_contract_version: string, synthesis_contract_version: string, exposure_contract_version: string or null, journey_source: "confirmed", "candidate" or null, accepted_proposed: [string]}` |
| `journey_ordering` | `{available: boolean, reason: string or null}` |
| `environment_profile` | `{supplied: boolean, name: string or null, cloud: string or null, addressing: [{name: string, value: string}], do_not_touch: [{resource: string, reason: string or null}]}` |
| `run_protocol` | array, `minItems` 6, `maxItems` 6, of `{step: integer, id: enum, title: string, instruction: string}`; `id` enum `identify_environment`, `baseline`, `one_fault_at_a_time`, `observe_and_judge`, `restore_and_verify`, `confirm_irreversible` |
| `coverage` | `{categories: {config, network, platform, security, service}}`, each `{status: "discovered", "not-applicable", "failed" or "not-run"}` |
| `journeys` | `[{id: string, name: string, business_criticality: "critical", "high", "medium" or "low"}]` |
| `scenarios` | array of the scenario object below |
| `skipped_proposed` | `[{finding_id, dependency_id, failure_mode: string, reason: string or null}]` |
| `assumptions` | `[{claim: string, why_unconfirmed: string, scenario_ids: [string]}]` |

Scenario:

| Key | Shape |
|---|---|
| `id`, `dependency_id`, `dependency_name`, `failure_mode` | string |
| `category` | `config`, `network`, `platform`, `security` or `service` |
| `proposed`, `limited`, `no_injection_method`, `all_methods_irreversible` | boolean |
| `findings` | `minItems` 1, `[{id: string, status: enum, confidence: "high" or "low"}]` |
| `status` | `covered`, `partial`, `gap` or `not_assessable` |
| `targets` | `minItems` 1, `[{id: string, role: "primary" or "related", category: enum of five, name: string or null, descriptor: [{name: string, value: string}], evidence: [string] or null, unresolved: boolean, reason: string or null}]` |
| `injection_methods` | `[{class: string, description: string, reversible: boolean, restore: string}]` |
| `exposure_basis` | `links`, `not_analyzed` or `no_exposure_input` |
| `exposed_journeys` | `[{journey_id: string, business_criticality: enum, link_status: "reachable", "not_reached" or "unresolved"}]` |
| `expected_signals` | `[{kind: "metric", "alarm", "log" or "behavior", description: string, check: string, conventions: [{description: string, evidence: string}], source: "handling" or "remediation", evidence: string or null, finding_id: string}]` |
| `pass_criterion` | `{basis: "target" or "current", description: string}` |
| `verify_steps` | `minItems` 1, `[string]` |
| `priority` | `{rank: integer, criticality: "critical", "high", "medium", "low" or null, rationale: string}` |
| `result` | null or `{outcome: "pass", "fail" or "not_observed", observed_signals: [{signal: integer, observed: boolean, note: string or null}]}` |

Schema `description` strings state the meanings the tests in later tasks pin: `basis` (`target`: the handling exists today and every expected signal must be observed; `current`: record what is observed, signals with `source: remediation` are target state, run again after remediation); `link_status` (`not_reached` and `unresolved` count as possibly exposed); `exposure_basis`; `reversible`; `outcome` (`pass`: every expected signal observed; `not_observed`: at least one was not seen; `fail`: behavior contradicted an expected signal); `unresolved`.

- [ ] **Step 1: Write the failing tests** in `tests/test_chaos_contract.py` (pytest functions; `schema_check.validate` from `tests/`):

```python
def test_schema_uses_only_the_supported_subset():      # walk schema nodes (properties values, items, dict additionalProperties); keyword set is a subset of the list above
def test_every_object_is_closed_and_fully_required():  # each node with "properties": additionalProperties is False and sorted(required) == sorted(properties)
def test_enums_are_the_pinned_values():                # status, basis, link_status, exposure_basis, outcome, source, kind, protocol ids, category states, exactly as in the tables
def test_run_protocol_is_exactly_six_steps():          # minItems == maxItems == 6
def test_example_validates():                          # validate(example, schema) == []
def test_descriptions_pin_enum_meanings():             # the basis description contains "run again after remediation"; link_status description contains "possibly exposed"
```

- [ ] **Step 2: Run them; expect FAIL** (`uv run pytest tests/test_chaos_contract.py -q`): the schema file does not exist.
- [ ] **Step 3: Write the schema** as specified, and a provisional hand-written example with one `covered` service scenario that validates. Task 6 replaces the example with generator output.
- [ ] **Step 4: Update the pinned list** in `tests/test_itest_contracts.py`.
- [ ] **Step 5: Run** `uv run pytest tests/test_chaos_contract.py tests/test_itest_contracts.py -q`; expect PASS. Run the per-task gate.
- [ ] **Step 6: Commit** `feat(test-integration): chaos-plan contract schema (#51)`.

### Task 2: Injection-method table, loader and drift test

**Files:**
- Create: `test-integration/references/injection-methods.json`, `test-integration/scripts/chaoslib/__init__.py` (one-line docstring), `test-integration/scripts/chaoslib/methods.py`, `tests/test_chaos_methods.py`
- Modify: `pyproject.toml` (`known-first-party` gains `"chaoslib"`; ty `extra-paths` gains `"test-integration/scripts"`)

**Interfaces:**
- Produces:
  - `TABLE_PATH: Path` (the plugin's `references/injection-methods.json`, found relative to the module)
  - `load_methods(path: Path = TABLE_PATH) -> dict`: returns `{"classes": {id: {"description": str, "reversible": bool, "restore": str}}, "modes": {mode: [class id]}}`; raises `ValueError` naming the offender for an unknown top-level key, a class missing a field or with a wrong type, a mode naming an unknown class, a duplicate class within a mode, or a class no mode uses.
  - `methods_for(table: dict, mode: str) -> list[dict] | None`: `[{"class", "description", "reversible", "restore"}]` with reversible classes first and table order otherwise kept; `None` when the mode has no entry.

The file has exactly the keys `classes` and `modes`. Data (the implementer writes each description and restore sentence from the Action and Restore columns; a restore step never tells the reader to record a value, only where the original lives):

| Class | Reversible | Action | Restore |
|---|---|---|---|
| `stop_service` | true | stop the target or scale it to zero, keeping its data | start it or scale back to the recorded size |
| `pause_process` | true | suspend the target process so connections open but nothing replies | resume the process |
| `inject_error_response` | true | route calls through a fault-injecting proxy or stub that returns error replies | remove the proxy or stub and restore the route |
| `delay` | true | add latency to traffic between the dependent component and the target | remove the latency rule |
| `bandwidth_throttle` | true | cap the bandwidth of the link to the target | remove the cap |
| `rate_throttle` | true | lower the request or operation rate the target will serve | set the rate back to the recorded setting |
| `block_traffic` | true | drop packets between the dependent component and the target | remove the blocking rule |
| `break_name_resolution` | true | make the target's name return no address for the dependent component | restore the recorded resolver setting or record |
| `invalidate_credential` | true | make the dependent component present a credential the target rejects, without deleting the original | point it back at the original credential |
| `revoke_and_reissue_credential` | true | revoke the credential the dependent component presents | reissue it and deliver it to the dependent component |
| `remove_permission` | true | detach the grant, role binding or policy statement that permits the operation | reattach the recorded grant |
| `lower_resource_limit` | true | lower the limit or quota of the resource for the dependent component | set the limit back to the recorded setting |
| `consume_resource` | true | consume the resource beside the dependent component with a scratch file or a load | stop the load and delete the scratch file |
| `unset_config` | true | remove the setting from the dependent component's environment and restart it | put the setting back from its source and restart |
| `corrupt_config` | true | replace the setting with a malformed or out-of-range value and restart | put the setting back from its source and restart |

| Mode | Classes, in order |
|---|---|
| `unavailable` | `stop_service`, `pause_process` |
| `error_response` | `inject_error_response` |
| `high_latency` | `delay` |
| `low_throughput` | `bandwidth_throttle`, `rate_throttle` |
| `unreachable` | `block_traffic` |
| `unresolvable` | `break_name_resolution` |
| `authentication_failed` | `invalidate_credential`, `revoke_and_reissue_credential` |
| `authorization_denied` | `remove_permission` |
| `insufficient_resource` | `lower_resource_limit`, `consume_resource` |
| `config_missing` | `unset_config` |
| `config_invalid` | `corrupt_config` |

No shipped class is irreversible: every mode has a reversible method, and the spec prefers those. The irreversible flags are exercised with a synthetic table in tests.

- [ ] **Step 1: Write the failing tests** in `tests/test_chaos_methods.py`:

```python
def test_every_vocabulary_mode_has_an_entry_and_nothing_else():
    # tests may read both plugins: {m["mode"] for m in json.load(REPO/"discover/references/failure-modes.json")["modes"]} == set(load_methods()["modes"])
def test_every_mode_has_at_least_one_method():
def test_spec_pinned_mappings():       # modes["high_latency"] == ["delay"]; modes["low_throughput"] == ["bandwidth_throttle", "rate_throttle"]
def test_every_shipped_class_is_reversible_and_used():
def test_methods_for_puts_reversible_first():   # synthetic table: mode -> ["drop", "block"], drop reversible False -> classes come back ["block", "drop"]
def test_methods_for_unknown_mode_is_none():
@pytest.mark.parametrize(...)  # unknown top-level key; class missing "restore"; "reversible": "yes"; mode names unknown class; duplicate class in a mode; unused class
def test_load_methods_rejects(tmp_path, mutate, needle):   # ValueError whose message contains needle (the offending class or mode)
def test_script_names_do_not_shadow_other_plugins():
    # top-level names (stem of *.py, name of package dirs) in test-integration/scripts are disjoint from those in every other */scripts
```

- [ ] **Step 2: Run; expect FAIL** (`uv run pytest tests/test_chaos_methods.py -q`): `chaoslib` is not importable.
- [ ] **Step 3: Write the table and `methods.py`.**
- [ ] **Step 4: Edit `pyproject.toml`.**
- [ ] **Step 5: Run the tests; expect PASS. Run the per-task gate.**
- [ ] **Step 6: Commit** `feat(test-integration): injection-method table for chaos-plan (#51)`.

### Task 3: Runtime plumbing: own validator, JSON errors, exclusive atomic write

**Files:**
- Create: `test-integration/scripts/chaoslib/cli.py`, `test-integration/scripts/chaoslib/schema.py`, `tests/test_chaos_plumbing.py`

**Interfaces:**
- Produces, in `chaoslib/cli.py`:
  - `class ChaosError(ValueError)`: any failure the CLI reports as `{"error": ...}` with exit 2.
  - `class JsonErrorParser(argparse.ArgumentParser)`: `error()` prints `{"error": "usage: <message>"}` on stderr and exits 2; `--help` stays plain text on stdout.
  - `read_json_object(path: Path, label: str) -> dict`: raises `ChaosError` starting `"<label>: <path>: "` for a missing or unreadable file, non-UTF-8 bytes, invalid JSON, `RecursionError`, an integer too large to parse, and a top level that is not an object.
  - `destination(out: Path, *, suffixes: tuple[str, ...], target: str, inputs: list[Path]) -> Path`: resolved path; `ChaosError` when the suffix is not allowed, the parent directory does not exist, the path is a directory, it equals an input, `target` is not an absolute path, or the resolved path is inside the resolved `target`.
  - `write_text_exclusive(path: Path, text: str, *, force: bool) -> None`: writes a temp file (`.<name>.<random>.tmp`) in the same directory; with `force` it is moved over the destination with `os.replace`; without it the temp file is hard-linked to the destination with `os.link`, and `FileExistsError` becomes `ChaosError("<path>: exists; pass --force to replace it")`. The temp file is removed in every case.
  - `run_guarded(main: Callable[[list[str] | None], int], argv: list[str] | None = None) -> int`: returns `main(argv)`; converts `ChaosError` to the JSON error and 2; converts any other `Exception` (`RecursionError` included) to `{"error": "internal error: <type>: <first 200 chars>"}` and 2. `SystemExit` passes through.
- Produces, in `chaoslib/schema.py`:
  - `CONTRACTS: Path`, `load_schema() -> dict` (reads `chaos-plan.schema.json`)
  - `validate(instance: object, schema: dict, path: str = "$") -> list[str]`: the subset in Task 1, with the same error strings as `tests/schema_check.validate` (no `$ref` support).

- [ ] **Step 1: Write the failing tests** in `tests/test_chaos_plumbing.py`:

```python
def test_validator_matches_schema_check_on_the_example():      # both return []
@pytest.mark.parametrize("mutate", [...])   # drop a required key; add an unknown key; wrong type; bad enum; null where not allowed;
                                             # 5 and 7 protocol steps; empty findings; a string where an array is expected; a non-object top level
def test_validator_parity_on_mutations(mutate):                # chaoslib.schema.validate(doc, schema) == schema_check.validate(doc, schema) and is non-empty

@pytest.mark.parametrize("content", [b"", b"{", b"\xff\xfe", b"[]", b'"x"', b"7", b"null",
                                     b"[" * 100000 + b"]" * 100000, b'{"a": ' + b"9" * 5000 + b"}"])
def test_read_json_object_rejects(tmp_path, content):          # ChaosError; message starts "resilience: " and names the path
def test_read_json_object_missing_file(tmp_path):

def test_destination_rejects_inside_target(tmp_path):          # out under target -> ChaosError containing "inside"
def test_destination_rejects_through_a_symlink_into_target(tmp_path):
def test_destination_rejects_relative_target(tmp_path):        # target "repo" -> ChaosError; the guard is never skipped
def test_destination_rejects_bad_suffix_missing_parent_directory_and_input_collision(tmp_path):

def test_write_refuses_existing_without_force(tmp_path):       # ChaosError; original bytes unchanged; no *.tmp left
def test_write_replaces_with_force(tmp_path):
def test_write_leaves_no_temp_file_on_failure(tmp_path, monkeypatch):   # os.link raises OSError -> no *.tmp, no destination
def test_stale_temp_file_from_a_killed_run_does_not_block(tmp_path):    # pre-create ".chaos-plan.json.dead.tmp"; the write succeeds

def test_run_guarded_reports_chaos_error(capsys):              # returns 2; stderr is exactly one line; json.loads(line) == {"error": "boom"}; stdout empty
def test_run_guarded_reports_unexpected_errors_without_traceback(capsys):   # main raises RecursionError and KeyError: 2, one JSON line, "Traceback" not in stderr
def test_parser_usage_error_is_json(capsys):                   # SystemExit code 2; stderr one JSON object whose error starts "usage: "
```

- [ ] **Step 2: Run; expect FAIL** (`uv run pytest tests/test_chaos_plumbing.py -q`).
- [ ] **Step 3: Implement `cli.py` and `schema.py`.**
- [ ] **Step 4: Run; expect PASS. Run the per-task gate.**
- [ ] **Step 5: Commit** `feat(test-integration): chaoslib validator and CLI plumbing (#51)`.

### Task 4: Input readers and the hostile-input guard

**Files:**
- Create: `test-integration/scripts/chaoslib/inputs.py`, `tests/chaos_fixtures.py`, `tests/test_chaos_inputs.py`

**Interfaces:**
- Consumes: `ChaosError` (Task 3).
- Produces, in `chaoslib/inputs.py`:
  - `STATUSES = ("gap", "partial", "not_assessable", "covered")` (worst first), `CATEGORIES` (five, sorted), `SIGNAL_KINDS = ("metric", "alarm", "log", "behavior")`, `CRITICALITIES = ("critical", "high", "medium", "low")` (highest first), `LINK_STATUSES`, `CATEGORY_STATES`, `HANDLING_KINDS` (the eleven kinds in `resilience.schema.json`).
  - `is_file_line(value: object) -> bool`: a string whose text after the last `:` is a positive integer and whose text before it is non-empty.
  - `read_resilience(doc: dict) -> dict`: `{"contract_version", "target", "ref", "categories": {category: state}, "findings": [{"id", "dependency_id", "dependency_name", "category", "failure_mode", "proposed", "proposed_reason", "status", "confidence", "handling": [{"kind", "evidence", "description"}], "signals": [{"kind", "description", "conventions": [{"description", "evidence"}]}]}], "assumptions": [{"claim", "why_unconfirmed", "finding_ids"}]}`. `signals` is each remediation item's `expected_signal`, in order. A category key absent from `coverage.categories` is recorded `"not-run"`; a `coverage` or `coverage.categories` that is not an object is an error.
  - `read_synthesis(doc: dict) -> dict`: `{"contract_version", "target", "ref", "dependencies": {id: {"id", "name", "category", "evidence": [str], "related_ids": [str], "descriptor": [{"name", "value"}]}}}` over the five non-package categories present in `inventory.categories`. `descriptor` is built here from the whitelist and nothing else in `details` leaves this function.
  - `read_exposure(doc: dict) -> dict`: `{"contract_version", "target", "ref", "journey_source", "journeys": [{"id", "name", "business_criticality"}], "links": [{"journey_id", "dependency_id", "status"}]}`.
  - `read_profile(doc: dict) -> dict`: the `environment_profile` object of the contract with `supplied: True`; absent keys become null or `[]`.
  - `require_same_analysis(resilience: dict, synthesis: dict, exposure: dict | None) -> None`.
  - Every reader raises `ChaosError("<label>: <json path>: <problem>")` and never another exception type, whatever the document holds.
- Produces, in `tests/chaos_fixtures.py`: `resilience_doc()`, `synthesis_doc()`, `exposure_doc()` (deep copies of the three published discover examples), `PROFILE` (`{"name": "staging-chaos", "cloud": "aws", "addressing": [{"name": "account_alias", "value": "acme-test"}, {"name": "region", "value": "us-east-1"}], "do_not_touch": [{"resource": "shared billing database", "reason": "shared with production reporting"}]}`), `finding(dependency_id, mode, status, *, category="service", proposed=False, handling=(), signals=()) -> dict`, `add_dependency(synthesis, category, dep_id, name, evidence, related_ids=(), details=None) -> dict`, `exposure_with(journeys, links) -> dict`, `irreversible_table() -> dict`.

Descriptor whitelist (a null or absent field is omitted; each list element becomes its own pair):

| Category | `details` fields copied, as descriptor `name` |
|---|---|
| service | `kind`, `protocol`, `managed_by`, `config_keys` (each as `config_key`) |
| network | `kind`, `value`, `direction`, `protocol` |
| security | `kind`, `provider`, `scope` |
| config | `mechanism`, `key` |
| platform | `kind`, `declared_value`, `source`, `component` |

Rejections (each a `ChaosError` naming the JSON path): a consumed field of the wrong type; an unknown `status`, `category` (`package` included), `confidence`, handling `kind`, signal `kind`, `business_criticality`, link `status`, `journey_source` or category state; an empty `id`; duplicate journey ids; a link naming an unknown journey; a duplicate (journey, dependency) link; an unknown key in the profile; a whitelisted descriptor field that is neither a string, null, nor (for `config_keys`) a list of strings; a `target` that is not an absolute path; a `ref` that is neither null, absent, nor `{name, commit}` strings; a finding whose `id` is not `<dependency_id>/<failure_mode>`; a `failure_mode` that is empty or contains `/`; a `covered` finding with no handling; a handling or convention `evidence` that fails `is_file_line`. These last five name the finding id. `read_exposure` given a document that has `inventory` and no `links` says: `exposure: this is a synthesis document; pass the exposure contract exposure.json, not synthesis.exposure.json`. `require_same_analysis` rejects differing `target` strings or differing `ref` (absent and null are equal; otherwise `commit` must match), naming both values.

- [ ] **Step 1: Write the failing tests** in `tests/test_chaos_inputs.py`:

```python
def test_reads_the_published_resilience_example():     # 9 findings; categories == {"config": "not-run", "network": "discovered", "platform": "not-run", "security": "not-run", "service": "discovered"}
def test_remediation_signals_are_extracted():          # finding "service:postgres-primary/error_response": signals[0]["kind"] == "metric" and conventions[0]["evidence"] == "internal/db/pool.go:20"
def test_absent_category_reads_as_not_run():           # delete coverage.categories.network -> "not-run"
def test_reads_the_published_synthesis_example():      # "package:pgx-v5-5.5.0" not in dependencies; service descriptor == [kind=database, protocol=postgres, managed_by=compose, config_key=DATABASE_URL]
def test_config_default_never_leaves_the_reader():     # add a config dependency with details.default "SENTINEL-hunter2"; "SENTINEL" not in json.dumps(read_synthesis(doc))
def test_reads_the_published_exposure_example():       # 2 journeys, 4 links
def test_synthesis_exposure_passed_as_exposure_is_named():   # error contains "synthesis.exposure.json"
def test_profile_defaults_and_unknown_key():           # {} -> supplied True, name None, cloud None, addressing [], do_not_touch []; {"password": "x"} -> ChaosError
def test_same_analysis_accepts_the_examples_and_rejects_mismatches():   # different target; ref None vs {"name": "main", "commit": "abc"}; two different commits

@pytest.mark.parametrize("mutate", [...])   # finding id "x"; failure_mode "a/b" (id adjusted to match); covered finding with handling [];
                                             # handling evidence "pool.go"; convention evidence "pool.go"
def test_resilience_reader_enforces_the_producer_guarantees(mutate):   # ChaosError containing the finding's id

HOSTILE = [...]   # one entry per (reader, mutation): top-level key missing; findings a dict; a finding a string; status 7; status "broken";
                  # category "package"; handling None; evidence 12; signals kind "trace"; coverage a list; journeys None;
                  # business_criticality "urgent"; link status "maybe"; ref "main"; target "repo"; details a list; config_keys [1];
                  # addressing [{"name": 1}]; a 2,000-deep nested list as a field value; an integer where a string is expected
@pytest.mark.parametrize("reader, doc_factory, mutate", HOSTILE)
def test_hostile_documents_raise_only_chaos_error(reader, doc_factory, mutate):
    # pytest.raises(ChaosError); str(error) starts with the reader's label ("resilience: ", "synthesis: ", "exposure: ", "profile: ")
```

- [ ] **Step 2: Run; expect FAIL** (`uv run pytest tests/test_chaos_inputs.py -q`).
- [ ] **Step 3: Implement `inputs.py` and the fixtures.** Each reader walks only the fields it returns, checking type before use.
- [ ] **Step 4: Run; expect PASS. Run the per-task gate.**
- [ ] **Step 5: Commit** `feat(test-integration): chaos-plan input readers (#51)`.

### Task 5: Scenario generation

**Files:**
- Create: `test-integration/scripts/chaoslib/protocol.py`, `test-integration/scripts/chaoslib/generate.py`, `tests/test_chaos_generate.py`

**Interfaces:**
- Consumes: the reader outputs (Task 4), `methods_for` (Task 2), `ChaosError`.
- Produces:
  - `RUN_PROTOCOL: list[dict]` in `protocol.py` (the six steps below, `step` 1 to 6).
  - `rollup(statuses: Iterable[str]) -> str`, `basis_for(status: str) -> str`, `sort_key(scenario: dict) -> tuple` (criticality index with null last, status index in `STATUSES`, id), and
    `build_plan(resilience: dict, synthesis: dict, exposure: dict | None, profile: dict | None, table: dict, accept_proposed: Sequence[str] = ()) -> dict` in `generate.py`. Pure: no file access. Returns a document shaped as Task 1 with `contract_version` `"1.0.0"` and every `result` null. Raises `ChaosError` for the cases in Design items 4 and 5.

Run protocol copy (`id`, `title`, `instruction`):

| # | `id` | `title` | `instruction` |
|---|---|---|---|
| 1 | `identify_environment` | Identify the environment | Before anything else, read the names and metadata of the environment you are connected to (account id and alias, region, cluster or context, database endpoints) and show them to the user beside environment_profile. Ask the user for every environment_profile field that is null or empty; never fill one from the repository. Do not proceed until the user states explicitly that this is a test environment. This plan does not detect production; the user's statement is the only check. |
| 2 | `baseline` | Baseline | Before each injection, observe normal behavior and confirm that the scenario's expected signals are currently quiet. If one is not quiet, do not inject; tell the user. |
| 3 | `one_fault_at_a_time` | One fault at a time | Inject the fault of one scenario only, using one of its injection_methods and preferring one whose reversible is true. Never touch a resource listed in environment_profile.do_not_touch. A scenario whose no_injection_method is true lists no method; ask the user how to produce the failure, or skip it. |
| 4 | `observe_and_judge` | Observe and judge | While the fault is active, run the scenario's exposed journeys and compare what you observe with its expected_signals. Judge by pass_criterion: basis target means every expected signal must be observed; basis current means record what is observed, because signals whose source is remediation are target state. Fill in the scenario's result. |
| 5 | `restore_and_verify` | Restore and verify | Reverse the fault with the method's restore step, then follow verify_steps and confirm recovery before starting the next scenario. If recovery cannot be verified, stop and tell the user. |
| 6 | `confirm_irreversible` | Irreversible actions need confirmation | Before any action that looks irreversible (dropping a table, deleting objects from a bucket, deleting a resource), and before using any injection method whose reversible is false, get the user's explicit confirmation for that action. |

Generation rules:

- **Which findings.** Group findings by (`dependency_id`, `failure_mode`). A group whose findings are all `proposed: false` becomes a scenario when its mode is in the table, else `ChaosError`. A `proposed: true` group becomes a scenario only when its mode is in `accept_proposed` (`proposed: true`, no methods); otherwise each finding goes to `skipped_proposed` with its `proposed_reason`. A group mixing proposed and non-proposed findings is a `ChaosError`.
- **Status and flags.** `status = rollup(...)`; `limited = status == "not_assessable"`; `basis_for("covered") == "target"`, every other status `"current"`.
- **Expected signals.** Per finding, in order: one per `handling` item (`source: handling`; kind `metric`, `log` or `alarm` when the handling kind is that, else `behavior`; `evidence` the handling's `file:line`; `description` the handling's description when it has one, else `"The existing <kind> handling takes effect under <failure_mode>."`; `conventions: []`), then one per remediation signal (`source: remediation`, `evidence: null`, fields copied). `check` by kind: metric `"The metric changes as described."`, alarm `"The alarm fires, and clears after restore."`, log `"A log entry matching the description appears."`, behavior `"The system behaves as described."`
- **Pass criterion description.** `target`: `"Pass when every expected signal is observed while the fault is active and recovery is verified after restore."` `current` with signals: `"Record what is observed while the fault is active. Signals whose source is remediation are target state and are not expected until the remediation is done; run this scenario again after remediation, when every expected signal must be observed."` `current` when `limited`: `"Record what is observed while the fault is active. The finding was not assessable, so this run documents behavior only."`
- **Targets.** Primary first, then related targets in `related_ids` order, skipping ids whose prefix is not one of the five categories and skipping duplicates. A resolved target has `evidence` equal to the inventory entry's `file:line` entries (those passing `is_file_line`), `unresolved: false`, `reason: null`. Unresolved reasons: `"not in the synthesis inventory; its category may not have been discovered"` and `"the synthesis inventory cites no file:line for it"`. An unresolved primary missing from the inventory takes `name` and `category` from the finding; an unresolved related target takes `category` from its id prefix and `name` null.
- **Methods.** `methods_for(table, mode)`; `no_injection_method` is true exactly when the list is empty; `all_methods_irreversible` is true exactly when the list is non-empty and no method is reversible.
- **Exposure.** No exposure: `journey_ordering == {"available": False, "reason": "No exposure contract was supplied; scenarios are ordered by status alone."}`, `journeys == []`, every scenario `exposure_basis: no_exposure_input`, `exposed_journeys: []`, `priority.criticality: null`. With exposure: `journey_ordering == {"available": True, "reason": None}`, `journeys` copied; a dependency with links has `exposure_basis: links`, one `exposed_journeys` entry per link in journey order, and the highest criticality among them; a dependency without links has `not_analyzed`, no entries, and the highest criticality of any journey (null when there are no journeys).
- **Order and rank.** Scenarios sorted by `sort_key`; `priority.rank` is 1-based position. `rationale` names the criticality (or `"journey ordering unavailable"`), the status, and for `not_analyzed` the words `"possibly exposed to every journey"`.
- **Verify steps.** `"Confirm every expected signal has returned to its baseline state."`; then `"Run each exposed journey and confirm it succeeds."` when the scenario lists journeys, else `"Exercise the dependent component's normal request path and confirm it succeeds."`; then `"If recovery cannot be verified, stop and tell the user."`
- **Profile.** `profile` when given; else `{"supplied": False, "name": None, "cloud": None, "addressing": [], "do_not_touch": []}`.
- **Assumptions.** One per distinct unresolved (target id, reason), with `scenario_ids` every scenario that carries it and a `claim` naming the target id; then every resilience assumption, with `scenario_ids` its `finding_ids` that are scenario ids.
- **Coverage and inputs.** `coverage.categories` from the resilience reader; `inputs` from the three readers; `accepted_proposed` sorted and de-duplicated.

- [ ] **Step 1: Write the failing tests** in `tests/test_chaos_generate.py` (`plan()` builds from the three examples with `PROFILE`):

```python
def test_one_scenario_per_dependency_and_mode():
    # ids, in order: network:postgres-5432/low_throughput, network:postgres-5432/unreachable, network:postgres-5432/unresolvable,
    # network:postgres-5432/high_latency, service:postgres-primary/error_response, service:postgres-primary/low_throughput,
    # service:postgres-primary/high_latency, service:postgres-primary/unavailable; ranks 1..8
def test_proposed_mode_is_skipped_unless_accepted():
    # default: skipped_proposed[0]["finding_id"] == "service:postgres-primary/replica_lag" and no such scenario;
    # accept_proposed=["replica_lag"]: the scenario exists with proposed True, injection_methods [], no_injection_method True
@pytest.mark.parametrize("names", [["unavailable"], ["no_such_mode"]])
def test_accept_proposed_rejects_vocabulary_and_unknown_names(names):   # ChaosError naming the mode
def test_unmapped_non_proposed_mode_is_rejected():                      # finding(..., "brownout", "gap") -> ChaosError containing "brownout"
def test_proposed_finding_with_a_vocabulary_mode_is_rejected():

@pytest.mark.parametrize("statuses, expected", [(["covered", "gap"], "gap"), (["covered", "not_assessable"], "not_assessable"),
                                                (["partial", "not_assessable"], "partial"), (["covered", "covered"], "covered")])
def test_rollup_is_worst_first(statuses, expected):
def test_two_findings_for_one_pair_roll_up_into_one_scenario():         # findings refs has 2 entries; status is the worst

def test_basis_meaning_is_pinned_through_generation():
    # every scenario: (status == "covered") == (pass_criterion.basis == "target");
    # the covered service:postgres-primary/unavailable has only source "handling" signals;
    # every "current" scenario with a remediation signal says "run this scenario again after remediation"
def test_covered_signals_come_from_handling():
    # service:postgres-primary/unavailable: [(kind, evidence)] == [("behavior", "docker-compose.yml:19"), ("alarm", "k8s/rules.yaml:9"), ("log", "internal/db/pool.go:47")]
def test_partial_has_handling_then_remediation_signals():               # error_response: sources == ["handling", "remediation"]; the second has evidence None
def test_not_assessable_is_limited_with_current_basis():                # limited True, basis "current", expected_signals []

def test_targets_for_a_service():
    # primary service:postgres-primary evidence ["docker-compose.yml:12", "internal/db/pool.go:41"]; related network:postgres-5432
    # descriptor contains {"name": "value", "value": "postgres:5432"}; related config:database-url unresolved True, evidence None, reason non-empty;
    # component:api and package ids are not targets
def test_unresolved_target_is_in_assumptions_and_the_scenario_is_kept():
    # one assumption whose claim contains "config:database-url" and whose scenario_ids are the four service scenario ids
def test_dependency_missing_from_inventory_keeps_its_scenario():        # finding for "security:db-password": primary unresolved, name from the finding
def test_bare_path_evidence_is_unresolved():                            # evidence ["go.mod"] -> unresolved True, evidence None
def test_config_default_is_not_in_the_plan():                           # "SENTINEL" not in json.dumps(plan)

def test_methods_follow_the_table_reversible_first():                   # low_throughput classes == ["bandwidth_throttle", "rate_throttle"]
def test_all_irreversible_methods_are_flagged_and_kept():               # irreversible_table(): all_methods_irreversible True, scenario present
def test_reversible_flag_meaning():                                     # mixed table: every reversible method index < every irreversible one; the flag is False

def test_without_exposure_says_so_and_orders_by_status():
    # journey_ordering == {"available": False, "reason": "No exposure contract was supplied; scenarios are ordered by status alone."};
    # every criticality None; statuses in order are non-decreasing in STATUSES index
def test_criticality_orders_before_status():
    # two services: A covered with a link to a critical journey; B gap with a link to a low journey -> A ranks before B
def test_unproven_links_never_rank_lower():
    # same fixture twice, A's link status "reachable" vs "not_reached" vs "unresolved": the order and A's criticality are identical
def test_dependency_without_links_is_possibly_exposed_to_every_journey():
    # network scenario: exposure_basis "not_analyzed", criticality "critical", rationale contains "possibly exposed to every journey"
def test_exposed_journeys_carry_link_status():
    # service scenarios: [("J1", "critical", "reachable"), ("J2", "high", "unresolved")]

def test_run_protocol_is_embedded_and_states_the_safety_steps():
    # plan["run_protocol"] == RUN_PROTOCOL; ids in order; step 1 contains "states explicitly that this is a test environment" and "never fill one from the repository";
    # step 2 "currently quiet"; step 3 "one scenario only"; step 5 "If recovery cannot be verified, stop and tell the user"; step 6 "explicit confirmation"
def test_profile_supplied_and_absent():
def test_failed_and_not_run_categories_are_carried():                   # coverage.categories.config.status == "not-run"
def test_no_findings_still_yields_a_plan():                             # findings [] -> scenarios [], coverage present
def test_resilience_assumptions_are_carried_onto_scenarios():           # the "ConnectTimeout" claim has scenario_ids ["network:postgres-5432/high_latency"]
def test_generation_is_deterministic():                                 # json.dumps(build_plan(...), sort_keys=True) equal across two calls
def test_generated_plan_matches_the_schema():                           # chaoslib.schema.validate(plan, load_schema()) == []
```

- [ ] **Step 2: Run; expect FAIL** (`uv run pytest tests/test_chaos_generate.py -q`).
- [ ] **Step 3: Implement `protocol.py` and `generate.py`.**
- [ ] **Step 4: Run; expect PASS. Run the per-task gate.**
- [ ] **Step 5: Commit** `feat(test-integration): chaos-plan scenario generation (#51)`.

### Task 6: Checker, `chaos_plan.py`, and the generated example

**Files:**
- Create: `test-integration/scripts/chaoslib/check.py`, `test-integration/scripts/chaos_plan.py`, `tests/test_chaos_check.py`, `tests/test_chaos_cli.py`
- Modify: `test-integration/references/contracts/examples/chaos-plan.example.json` (replaced by generator output)

**Interfaces:**
- Consumes: `build_plan`, `sort_key`, `rollup`, `basis_for`, `RUN_PROTOCOL` (Task 5); readers (Task 4); `cli.py` and `schema.py` (Task 3); `load_methods`, `methods_for` (Task 2).
- Produces:
  - `check_plan(plan: object, table: dict) -> list[str]`: schema errors first (and only those when there are any); otherwise one `"<scenario id or $>: <rule>: <detail>"` string per violation. Never raises for any input.
  - `chaos_plan.py` (with the `uv run --script` header used by `discover/scripts/depgraph.py`, `dependencies = []`), run through `run_guarded`:
    - `chaos_plan.py generate --resilience FILE --synthesis FILE [--exposure FILE] [--profile FILE] [--accept-proposed MODES]... [--out PLAN.json] [--force]`. `--accept-proposed` may repeat and each value is comma-separated; an empty name is a usage error. Default `--out` is `chaos-plan.json` beside the resilience file. Order: read all inputs, `require_same_analysis`, `destination(... suffixes=(".json",), target=resilience target, inputs=every input path)`, `build_plan`, `check_plan` (any error is `ChaosError("internal error: the generated plan failed its own check: ...")`), then `write_text_exclusive` of `json.dumps(plan, indent=2, sort_keys=True) + "\n"`. On success prints one JSON line on stdout: `{"plan": <absolute path>, "scenarios": n, "by_status": {"gap", "partial", "not_assessable", "covered"}, "journey_ordering": bool, "skipped_proposed": [finding ids], "unresolved_targets": n, "no_injection_method": n}` and exits 0.
    - `chaos_plan.py check PLAN.json`: exit 0 when valid; exit 1 with one error per line on stdout; exit 2 when the file is unreadable or not a JSON object.

Cross-field rules (`rule` name, then what must hold):

| Rule | Requirement |
|---|---|
| `target` | `target` is an absolute path |
| `protocol` | `run_protocol == RUN_PROTOCOL` |
| `id` | `id == dependency_id + "/" + failure_mode`; ids unique; every `findings[].id` equals the scenario id |
| `status` | `status == rollup(findings statuses)` |
| `limited` | `limited` is true exactly when `status` is `not_assessable` |
| `basis` | `basis` is `target` exactly when `status` is `covered`; a `target` basis needs at least one expected signal |
| `signals` | `source: handling` has `file:line` evidence; `source: remediation` has null evidence; every `finding_id` is one of the scenario's findings; every convention evidence is `file:line`; a `covered` scenario has at least one `handling` signal |
| `targets` | exactly one `primary`, whose id is `dependency_id`; target ids unique; `unresolved` true exactly when `evidence` is null and exactly when `reason` is a non-empty string; a resolved target's evidence is a non-empty list of `file:line`; every scenario with an unresolved target is named in some `assumptions[].scenario_ids` |
| `methods` | `no_injection_method` true exactly when there are no methods; `all_methods_irreversible` true exactly when there are methods and none is reversible; classes unique; no irreversible method precedes a reversible one; for `proposed: false` the mode is in the table and the methods equal `methods_for(table, mode)`; for `proposed: true` there are none |
| `proposed` | a `proposed: true` scenario's mode is in `inputs.accepted_proposed` and not in the table; no `skipped_proposed` mode is in `accepted_proposed`; no scenario id is a `skipped_proposed` finding id |
| `exposure` | `available` false: `reason` is a string, `journeys` empty, every scenario `no_exposure_input` with no journeys and null criticality. `available` true: `reason` null, no scenario is `no_exposure_input`, `links` exactly when `exposed_journeys` is non-empty, each entry names a `journeys[]` id with the same criticality and no journey twice, and criticality is the highest among the entries (`links`) or among `journeys[]` (`not_analyzed`; null when there are none) |
| `priority` | scenarios are in `sort_key` order and `rank` is the 1-based position |
| `profile` | `supplied` false: `name` and `cloud` null, `addressing` and `do_not_touch` empty |
| `assumptions` | every `scenario_ids` entry is a scenario id |
| `result` | when not null: each `signal` is an index into `expected_signals`, used once; `pass` needs one entry per expected signal, all `observed: true`, and at least one expected signal; `not_observed` needs at least one entry with `observed: false`, or no expected signals at all |

State (definition of done, item D), implemented by `write_text_exclusive` and `destination`:
- Second run: without `--force` it exits 2 and leaves the existing plan (and any `result` the agent filled in) byte-for-byte; with `--force` the output is byte-identical for identical inputs.
- Overlapping runs: two runs without `--force` cannot both succeed (the hard link is atomic); with `--force` the last complete file wins and no reader sees a partial one.
- Failed-run leftovers: a failed run writes nothing at the destination and removes its temp file; a temp file left by a killed run is never read and never blocks.

- [ ] **Step 1: Write the failing checker tests** in `tests/test_chaos_check.py`:

```python
def test_generated_plans_pass(variant):     # parametrized: examples with and without exposure, with replica_lag accepted, with irreversible_table(), with no profile, with no findings -> []
def test_example_passes_the_checker():      # check_plan(example, load_methods()) == []
RULES = [...]   # one or more mutations per rule in the table, each (rule name, mutate), e.g.
                # ("basis", set covered scenario's basis to "current"), ("basis", set a gap scenario's basis to "target"),
                # ("status", findings [covered, gap] with status "covered"), ("limited", ...), ("id", ...),
                # ("signals", handling signal with evidence None), ("signals", remediation signal with evidence "a.go:1"),
                # ("targets", unresolved True with evidence ["a:1"]), ("targets", evidence None with unresolved False), ("targets", two primaries),
                # ("targets", unresolved target not named by any assumption),
                # ("methods", flip one "reversible" to False), ("methods", drop a method), ("methods", no_injection_method True with methods),
                # ("proposed", proposed scenario whose mode is not accepted),
                # ("exposure", available False with a criticality set), ("exposure", criticality "low" where a link is critical),
                # ("exposure", journey id not in journeys[]), ("priority", swap two scenarios), ("priority", rank 1 twice),
                # ("protocol", weaken step 1's instruction), ("protocol", reorder two steps),
                # ("profile", supplied False with a cloud), ("assumptions", unknown scenario id), ("target", "repo"),
                # ("result", pass with one signal unobserved), ("result", pass with no expected signals),
                # ("result", not_observed with every signal observed), ("result", signal index out of range), ("result", an index twice)
@pytest.mark.parametrize("rule, mutate", RULES)
def test_rule_is_enforced(rule, mutate):    # some error line has f": {rule}: " in it
def test_valid_results_pass():              # pass with all observed; not_observed with one unobserved; fail with any entries
def test_schema_errors_come_first_and_alone():
@pytest.mark.parametrize("doc", [None, [], "x", 7, {"scenarios": 5}, nested_list(2000)])
def test_check_plan_never_raises(doc):      # returns a non-empty list
```

- [ ] **Step 2: Run; expect FAIL** (`uv run pytest tests/test_chaos_check.py -q`).
- [ ] **Step 3: Implement `check.py`.**
- [ ] **Step 4: Run; expect PASS** for everything except `test_example_passes_the_checker` (the provisional example lacks the full protocol or ordering; fixed in Step 8).
- [ ] **Step 5: Write the failing CLI tests** in `tests/test_chaos_cli.py` (each run is `subprocess.run([sys.executable, str(SCRIPT), ...], capture_output=True, text=True)`; `assert_json_error(proc)` checks return code 2, empty stdout, stderr exactly one line that parses to `{"error": <str>}`, and no `"Traceback"`):

```python
def test_generate_writes_the_plan_and_prints_a_summary(tmp_path):
    # exit 0; summary == {"plan": ..., "scenarios": 8, "by_status": {"gap": 3, "partial": 3, "not_assessable": 0, "covered": 2},
    #                     "journey_ordering": True, "skipped_proposed": ["service:postgres-primary/replica_lag"], "unresolved_targets": 4, "no_injection_method": 0}
def test_default_out_is_beside_the_resilience_file(tmp_path):
def test_generate_twice_is_byte_identical(tmp_path):                 # two --out paths, equal bytes
def test_existing_plan_is_refused_without_force_and_results_survive(tmp_path):
    # fill a result into the first plan; re-run -> assert_json_error, message contains "--force"; file bytes unchanged
def test_force_replaces(tmp_path):
def test_out_inside_target_is_refused(tmp_path):                     # resilience target rewritten to tmp_path/"repo"; --out under it -> assert_json_error; nothing created
def test_mismatched_inputs_are_refused_and_nothing_is_written(tmp_path):
def test_accept_proposed_forms(tmp_path):                            # "--accept-proposed replica_lag", "a,b" and a repeated flag; unknown name -> assert_json_error
def test_wrong_exposure_document_is_named(tmp_path):                 # synthesis passed as --exposure -> error contains "synthesis.exposure.json"
@pytest.mark.parametrize("argument", ["--resilience", "--synthesis", "--exposure", "--profile"])
@pytest.mark.parametrize("content", [None, b"", b"{", b"\xff\xfe", b"[]", b"null", b'"x"', b"[" * 100000 + b"]" * 100000,
                                     b'{"findings": ' + b"9" * 5000 + b"}", b"{}"])
def test_hostile_input_is_one_json_error(tmp_path, argument, content):   # None means the file is missing; assert_json_error; no plan file; no *.tmp
    # the other three arguments are the valid examples; (--profile, b"{}") is skipped here: an empty profile is valid and must exit 0 (its own test)
@pytest.mark.parametrize("mutate", [...])   # the five producer-guarantee cases of Task 4, written into the resilience file
def test_contract_violations_in_inputs_are_input_errors(tmp_path, mutate):
    # assert_json_error; the error starts "resilience: ", names the finding id, and does not contain "internal error"
def test_usage_errors_are_json(tmp_path):                            # no arguments; unknown flag; unknown subcommand -> assert_json_error
def test_check_exit_codes(tmp_path):                                 # valid 0; mutated basis 1 with "basis" on stdout and empty stderr; unreadable 2 via assert_json_error
def test_no_temp_files_remain(tmp_path):                             # after a success and after a failure, no ".*.tmp" in the output directory
def test_example_is_the_generator_output():
    # running generate on the three published examples with PROFILE written to a file reproduces
    # test-integration/references/contracts/examples/chaos-plan.example.json byte for byte
```

- [ ] **Step 6: Run; expect FAIL** (`uv run pytest tests/test_chaos_cli.py -q`): the script does not exist.
- [ ] **Step 7: Implement `chaos_plan.py`.**
- [ ] **Step 8: Regenerate the example** with the script itself, from the scratchpad (write `PROFILE` to `profile.json` there first):

```bash
uv run --script test-integration/scripts/chaos_plan.py generate --resilience discover/references/contracts/examples/resilience.example.json --synthesis discover/references/contracts/examples/synthesis.example.json --exposure discover/references/contracts/examples/exposure.example.json --profile "$SCRATCH/profile.json" --out "$SCRATCH/chaos-plan.json"
```

Copy `"$SCRATCH/chaos-plan.json"` over the example. `--out` is required here: the default would write beside the resilience example, inside `discover/`.
- [ ] **Step 9: Run** `uv run pytest tests/test_chaos_check.py tests/test_chaos_cli.py tests/test_chaos_contract.py tests/test_itest_contracts.py -q`; expect PASS. Run the per-task gate.
- [ ] **Step 10: Commit** `feat(test-integration): chaos-plan generator, checker and worked example (#51)`.

### Task 7: HTML renderer and `chaos_report.py`

**Files:**
- Create: `test-integration/scripts/chaoslib/markup.py`, `test-integration/scripts/chaoslib/render.py`, `test-integration/scripts/chaos_report.py`, `tests/test_chaos_report.py`
- Modify: `tests/chaos_fixtures.py` (add `saturated_plan()`)

**Interfaces:**
- Consumes: `check_plan`, `load_methods`, `cli.py`.
- Produces:
  - `saturated_plan() -> dict` in `tests/chaos_fixtures.py`: the example-derived plan with every nullable string and nullable object given a value (`ref`, `journey_ordering.reason`, `exposure_contract_version`, target `name` and `reason`, `do_not_touch[].reason`, `skipped_proposed[].reason`, signal `evidence`, a filled `result` with a `note`) and every empty array given one element, so that every string-typed schema path occurs at least once. It need not pass `check_plan`; it is rendered directly.
  - `markup.py`: `e(value: object) -> str` (`html.escape(str(value), quote=True)` with `\r` as `&#13;`), `plural(count: int, singular: str, plural_form: str | None = None) -> str` (`"1 scenario"`, `"2 scenarios"`, `"2 dependencies"` when given `"dependencies"`), `details(summary_html: str, body_html: str) -> str`, `page(*, title: str, intro: list[str], sections: list[tuple[str, str, str]], style: str) -> str`. The page has a Content-Security-Policy meta of `default-src 'none'; style-src 'sha256-<hash of style>'; base-uri 'none'; form-action 'none'`, one `<section id=key>` per (key, heading, body), and no `<script>` element: `<details>` needs none.
  - `render.py`: `render_plan(plan: dict, title: str | None = None) -> str`. Default title `"Chaos test plan: <last path segment of target>"`. Sections, in order: `summary`, `scenarios`, `protocol`, `proposed`, `assumptions`.
  - `chaos_report.py PLAN.json [--out FILE.html] [--title TEXT] [--force]`: reads the plan, refuses one that fails `check_plan` (error lists the first five problems and the count of the rest), `destination(... suffixes=(".html", ".htm"), target=plan target, inputs=[plan])`, default `chaos-plan.html` beside the plan, `write_text_exclusive`, prints `Report saved: <path>`, exit 0. Every failure is the one-line JSON error and exit 2.

Layout:
- `summary`: metric tiles Gap, Partial, Not assessable, Covered (scenarios with `proposed: false`), the scenario total, the accepted proposed count, the environment profile (or "not supplied; the executing agent asks for it"), and a banner (`class="notice"`) titled "Assumptions and limits".
- Banner items, each present only when it applies, except the first: "This plan was generated from static analysis. Nothing was executed." / journey ordering unavailable (the `reason`) / journeys are unconfirmed candidates / `<category>: <status>. No scenarios exist for this category; that is not a statement that nothing needs testing.` for each `failed` or `not-run` category / N limited (`not_assessable`) scenarios, which document behavior only / N scenarios with no injection method / N scenarios whose methods are all irreversible / N unresolved targets / N proposed findings skipped / N scenarios for dependencies outside the exposure analysis, treated as possibly exposed to every journey / the count of assumptions.
- `scenarios`: one `<details>` per scenario in array order; summary line shows rank, id, status label, criticality or "no journey ordering", and flags; the body holds the rationale, targets (descriptor pairs, evidence list, or the unresolved reason), injection methods (class, reversible or "NOT reversible: confirmation required", restore), exposed journeys with link status, expected signals (kind, source, description, check, evidence, conventions), the pass criterion with its basis, verify steps, the findings referenced, and the result when filled.
- `protocol`: the six steps as an ordered list. `proposed`: `skipped_proposed`, saying they were not accepted and produced no scenario. `assumptions`: claim, why unconfirmed, scenario ids.
- Every string from the plan reaches the page through `e()`. No plan-derived string is ever placed in an attribute: class names come from fixed lookup tables with a neutral fallback, and ids from the fixed section keys. Counts are phrased with `plural()`; `render.py` contains no `.replace(`.

- [ ] **Step 1: Write the failing tests** in `tests/test_chaos_report.py` (a small `HTMLParser`-based `Document` helper as in `tests/test_resilience_report.py`, defined locally):

```python
def test_summary_counts(plan):                       # tiles == {"Gap": "3", "Partial": "3", "Not assessable": "0", "Covered": "2"}; "8 scenarios" in the summary text
def test_scenarios_are_in_priority_order(plan):      # the ids read from the scenarios section equal [s["id"] for s in plan["scenarios"]]
def test_evidence_is_inside_details(plan):           # "docker-compose.yml:12" appears inside a <details> element of the scenarios section
def test_banner_without_exposure():                  # contains "No exposure contract was supplied; scenarios are ordered by status alone."
def test_banner_names_not_run_categories(plan):      # "config: not-run" and "not a statement that nothing needs testing"
def test_banner_counts_limited_and_no_method_scenarios():
def test_banner_for_candidate_journeys():
def test_banner_for_not_analyzed_dependencies(plan): # "possibly exposed to every journey"
def test_irreversible_method_is_marked():            # irreversible_table(): "NOT reversible" in the scenario body and the all-irreversible banner item present
def test_unresolved_target_shows_its_reason(plan):
def test_protocol_section_lists_six_steps_in_order(plan):
def test_skipped_proposed_are_listed(plan):          # "replica_lag" appears only in the proposed section
def test_filled_result_is_rendered(plan):
def test_profile_absent_says_the_agent_asks():
def test_no_findings_plan_renders_and_says_so():     # "0 scenarios" and the category banner items
@pytest.mark.parametrize("count, phrase", [(0, "0 scenarios"), (1, "1 scenario"), (2, "2 scenarios"), (11, "11 scenarios"), (21, "21 scenarios"), (101, "101 scenarios")])
def test_plural_helper(count, phrase):
def test_irregular_plurals():                        # plural(1, "dependency", "dependencies") == "1 dependency"; plural(2, ...) == "2 dependencies"; same for "category", "journey"
def test_render_source_has_no_replace_call():        # ".replace(" not in Path(render.py).read_text()

def test_hostile_strings_are_inert_in_every_free_text_field():
    # start from saturated_plan(); walk plan and schema together; replace EVERY string whose schema node has no "enum" with a unique marker
    # f"<script>alert('{n}')</script></pre><img src=x onerror=\"{n}\">'\"&amp;" (cross-references then no longer resolve, and the renderer must not assume they do);
    # render with title "<script>alert('title')</script>". Assert: zero <script> and zero <img> elements; "<script" not in html;
    # every marker occurs in the page text; no attribute of any element other than <meta> contains "alert(".
def test_the_walker_covers_every_free_text_field():
    # on saturated_plan(): the set of schema paths the walker mutated equals the set of all string-typed, non-enum schema paths
    # (computed from the schema), and has at least 40 members
def test_hostile_enum_values_do_not_reach_attributes():
    # on saturated_plan(): replace every string leaf, enums included; render_plan does not raise; no attribute contains "alert("

def test_cli_writes_the_report(tmp_path):            # exit 0; "Report saved: "; the file starts with "<!doctype html>"
def test_cli_refuses_existing_without_force(tmp_path):
def test_cli_refuses_out_inside_target(tmp_path):
def test_cli_refuses_an_invalid_plan(tmp_path):      # mutated basis -> one JSON error naming "basis"; nothing written
@pytest.mark.parametrize("content", [None, b"", b"{", b"[]", b"[" * 100000 + b"]" * 100000, b"{}"])
def test_cli_hostile_plan_is_one_json_error(tmp_path, content):
```

- [ ] **Step 2: Run; expect FAIL** (`uv run pytest tests/test_chaos_report.py -q`).
- [ ] **Step 3: Implement `markup.py`, `render.py` and `chaos_report.py`.** The style is a constant in `render.py`; no asset is fetched and nothing is imported from `discover`.
- [ ] **Step 4: Run; expect PASS. Run the per-task gate.**
- [ ] **Step 5: Commit** `feat(test-integration): chaos-plan HTML report (#51)`.

### Task 8: Skill, requirements and derived artifacts

**Files:**
- Create: `test-integration/skills/chaos-plan/SKILL.md`, `tests/test_chaos_skill.py`
- Modify: `test-integration/requirements.json`, `tests/test_itest_coupling.py:17-20`, `scripts/verify-marketplace.sh:49` and the `SCRIPTS` array at `:115`, `README.md` (test-integration section), `docs/ARCHITECTURE.md` (graph, line 162 sentence, catalog, entry points), `test-integration/.claude-plugin/plugin.json` and `.claude-plugin/marketplace.json` (description text only), then the generated `test-integration/.codex-plugin/plugin.json` and `.agents/plugins/marketplace.json`

**Interfaces:**
- Consumes: both CLIs exactly as defined in Tasks 6 and 7.

SKILL.md content (the implementer writes the prose; everything below must be in it):

- Frontmatter: `name: chaos-plan`; a `description` that is strict YAML (wrap it in double quotes, or avoid `": "`), says what it does, that it is read-only and runs nothing, when to use it, and that it emits the test-integration:chaos-plan contract and an HTML report. No `version` field.
- Header lines naming `${CLAUDE_PLUGIN_ROOT}/references/contracts/chaos-plan.schema.json`, the example, `${CLAUDE_PLUGIN_ROOT}/references/injection-methods.json`, and both scripts. "Run each script as `uv run --script <path> ...`; where `uv` is unavailable, `python3 <path> ...` runs the same file." Exit codes: any failure prints one `{"error": ...}` JSON object on stderr and exits 2 (fix the cause it names and re-run that step); `check` exits 1 with one error per line.
- Usage: `/test-integration:chaos-plan [path] [--ref <branch>] [--resilience <resilience.json>] [--synthesis <synthesis.json>] [--exposure <exposure.json>] [--profile <profile.json>] [--accept-proposed <mode>[,<mode>...]] [--out <chaos-plan.json>]`
- Procedure, numbered:
  1. Preflight. When `--resilience` and `--synthesis` are not both given, check that `discover:synthesize` and `discover:resilience` are available skills; if not, stop with the install message used by `integration-test-plan`. Never reach into another plugin's directory and never run another plugin's scripts.
  2. Work dir and inputs. First fix `<work_dir>`: when `--resilience` was given and its directory is outside the repository, that directory; in every other case a fresh one from `mktemp -d`, created before anything else and reported to the user. The scripts refuse an output whose parent directory does not exist, and nothing is ever written inside the repository. Then the inputs: use the files given. A missing synthesis file is looked for as `synthesis.json` beside the resilience file. When a file is still missing, invoke `discover:synthesize` by name (same path and `--ref`), write the emitted contract as exact JSON with the file-writing tool to `<work_dir>/synthesis.json`, then, when there is no resilience file, invoke `discover:resilience` by name with `--synthesis <work_dir>/synthesis.json` and take the `resilience.json` path it reports. The plan and report still go to `<work_dir>`.
  3. Exposure. `--exposure` is the exposure contract `exposure.json`, not `synthesis.exposure.json`. When none is given, ask the user once whether to run `discover:exposure` (by name; it needs `graphify`) or to continue without journey ordering. Without it, say in the summary that scenarios are ordered by status alone.
  4. Environment profile. Ask the user for: a name for the environment, the cloud, how it is addressed (for example account alias, region, cluster or context, namespace), and resources that must not be touched. Write `<work_dir>/profile.json` with exactly these keys, omitting what the user did not state: `name` (string), `cloud` (string), `addressing` (list of `{"name": ..., "value": ...}`), `do_not_touch` (list of `{"resource": ..., "reason": ...}`, `reason` may be null). Never fill a field from the repository and never write a secret value, only the name of the secret that holds it. With no answers, omit `--profile`; the executing agent asks at run time.
  5. Generate, as a full command in a code block:

         uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/chaos_plan.py generate --resilience <resilience.json> --synthesis <synthesis.json> [--exposure <exposure.json>] [--profile <work_dir>/profile.json] --out <work_dir>/chaos-plan.json

     It prints one JSON summary line. An existing output is refused: confirm with the user that it may be replaced (it can hold results an agent filled in), then add `--force`.
  6. Proposed modes. Show the summary's `skipped_proposed` to the user. Only for mode names the user explicitly accepts, re-run step 5 with `--accept-proposed <mode>[,<mode>...] --force`. Never accept one on the user's behalf. An accepted proposed mode has no injection method in the table and its scenario says so.
  7. Check: `uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/chaos_plan.py check <work_dir>/chaos-plan.json` must exit 0. The generator already ran these checks; never edit the plan by hand to make it pass, fix the inputs and re-run step 5.
  8. Report: `uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/chaos_report.py <work_dir>/chaos-plan.json --out <work_dir>/chaos-plan.html` (add `--force` after a re-run).
  9. Emit the contract (the contents of `chaos-plan.json`) and a short summary: scenario counts by status, whether journey ordering was available, skipped proposed modes, limited scenarios, scenarios with no injection method, unresolved targets, categories with no scenarios because discovery failed or did not run, whether a profile was supplied, and both paths.
- A "What the plan says" section stating, as enforced by the checker, in these words (the test matches them after whitespace normalization):
  - "One scenario per dependency and failure mode; its id is `<dependency-id>/<mode>` and its status is the worst of its findings: `gap`, then `partial`, then `not_assessable`, then `covered`."
  - "`covered` scenarios have `basis: target`: the handling exists today, so every expected signal must be observed."
  - "`partial`, `gap` and `not_assessable` scenarios have `basis: current`: record what is observed; signals whose `source` is `remediation` are target state, and the scenario is run again after remediation."
  - "Scenarios are ordered by journey criticality, then by status (`gap` first, `covered` last), then by whether a `reachable` link exists at that criticality (proven first), then id. A journey with no link for a dependency, a `not_reached` link and an `unresolved` link all count as possibly exposed and never lower a scenario's criticality, but none counts as proven, so at equal criticality and status a scenario with a `reachable` link ranks before one with only possible links; a dependency outside the exposure analysis counts as possibly exposed to every journey and is never proven."
  - "A target has `file:line` evidence, or `unresolved: true` with a reason and null evidence; every unresolved target is named in `assumptions[]`."
  - "Each injection method has a `reversible` flag; `false` means the action cannot be undone and needs the user's explicit confirmation."
  - "`result.outcome` is `pass` when every expected signal was observed, `not_observed` when at least one was not seen, and `fail` when behavior contradicted an expected signal."
- Rules: generates a plan and executes nothing; the run protocol embedded in the plan is what the executing agent follows (name the six steps); no secret values; a category whose discovery failed or did not run is reported as such, never as nothing to test; by name, never by path.

- [ ] **Step 1: Write the failing tests** in `tests/test_chaos_skill.py`:

```python
def test_frontmatter_is_strict_yaml_and_named():          # yaml.safe_load; name == "chaos-plan"; description is a non-empty str; no "version"
def test_the_word_is_absent():                            # re.search(r"sub-?agent", text, re.I) is None
def test_plugin_root_references_exist_and_stay_inside():  # every ${CLAUDE_PLUGIN_ROOT}/... path exists under test-integration; no ".."
def test_required_phrases():                              # the seven "What the plan says" sentences; "by name"; "never fill a field from the repository";
                                                          # "never write a secret value"; "exits 2"; "--force"; "synthesis.exposure.json"; "mktemp -d"; the six protocol step names
def test_profile_keys_in_the_skill_match_the_reader():    # the keys named in step 4 are exactly those read_profile accepts; a profile built from the documented shape reads without error
def test_semantics_in_the_skill_match_the_generator():
    # for each status, the basis the SKILL.md sentences state equals basis_for(status); the status order stated equals STATUSES;
    # the outcome sentence agrees with check_plan (a "pass" with an unobserved signal is rejected)
def test_commands_in_the_skill_run_end_to_end(tmp_path):
    # extract every indented or backticked command starting "uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/" from SKILL.md, in order;
    # replace "uv run --script" with sys.executable, ${CLAUDE_PLUGIN_ROOT} with the plugin dir, <resilience.json>/<synthesis.json>/<exposure.json>
    # with the published examples, <work_dir> with tmp_path (holding a profile.json written from the keys step 4 documents), and drop the square brackets; run each; all exit 0;
    # chaos-plan.json and chaos-plan.html exist afterward. A second pass of the generate and report commands with "--force" appended also exits 0.
def test_skill_is_registered():                           # "chaos-plan" in the test-integration entry of verify-marketplace.sh, first; both scripts in its SCRIPTS array
def test_requirements_declare_uv_as_optional():
def test_docs_mention_the_skill():                        # README test-integration section has "**chaos-plan**"; ARCHITECTURE.md has i_chaos, a catalog row, an entry-point row,
                                                          # and no longer says "is the only orchestrator in the marketplace that spans plugins"
def test_docs_claims_match_source():                      # every `--flag` the README and ARCHITECTURE rows name for chaos-plan is accepted by the parsers; every file path they name exists
```

- [ ] **Step 2: Run; expect FAIL** (`uv run pytest tests/test_chaos_skill.py -q`).
- [ ] **Step 3: Write `SKILL.md`.**
- [ ] **Step 4: `test-integration/requirements.json`**: add a `tools` array with one entry, `uv`, `required: false`, `why` naming `chaos-plan` and the `python3` fallback, `probe` `["uv", "--version"]`, and the same `install` block `discover/requirements.json` uses. `requirements_version` stays `1.0.0`.
- [ ] **Step 5: Pinned lists.** `tests/test_itest_coupling.py`: the expected list becomes `["chaos-plan", "conventions", "critique", "integration-test-plan", "state"]`. `scripts/verify-marketplace.sh`: the entry becomes `"test-integration:development:chaos-plan,conventions,critique,integration-test-plan,state"` and the `SCRIPTS` array gains `test-integration/scripts/chaos_plan.py` and `test-integration/scripts/chaos_report.py`.
- [ ] **Step 6: Descriptions (text only, no version change).** Add the chaos-plan clause to the `description` in `test-integration/.claude-plugin/plugin.json` and to the test-integration entry of `.claude-plugin/marketplace.json`, then run `uv run scripts/gen_codex_manifests.py`. Expected diff: `test-integration/.codex-plugin/plugin.json` and `.agents/plugins/marketplace.json`, descriptions only.
- [ ] **Step 7: README.** Under `### test-integration — integration test design` add a `**chaos-plan**` bullet (what it produces, that it runs nothing, its inputs) and extend the closing paragraph with the `chaos-plan.schema.json` contract. The plugin count in the opening paragraph does not change.
- [ ] **Step 8: `docs/ARCHITECTURE.md`.** Add `i_chaos["chaos-plan"]` to the `itest` subgraph and the edges `x_res -- "resilience" --> i_chaos`, `x_synth -- "synthesis" --> i_chaos`, `x_expo -. "exposure, optional" .-> i_chaos`. Rewrite the line 162 sentence so it names both skills that span plugins. Add a catalog row (value: a chaos test plan with one scenario per dependency and failure mode and an embedded run protocol; outputs: `chaos-plan` contract and `chaos-plan.html`, written beside the resilience file; consumes: `resilience` and `synthesis` contracts, optional `exposure` contract, a user-supplied environment profile). Add an entry-point row "Plan failure testing of dependencies". Then re-render the graph, do not eyeball it:

```bash
awk '/^```mermaid$/{f=1;next} /^```$/{f=0} f' docs/ARCHITECTURE.md > "$SCRATCH/arch.mmd"
export NVM_DIR=~/.nvm; . "$NVM_DIR/nvm.sh"; npx -y -p @mermaid-js/mermaid-cli mmdc -i "$SCRATCH/arch.mmd" -o "$SCRATCH/arch.svg"
```

Expected: exit 0 and `rg -c "chaos-plan" "$SCRATCH/arch.svg"` at least 1.
- [ ] **Step 9: Check every doc claim against source**: each flag, path, default and exit code written in SKILL.md, README and ARCHITECTURE.md is read back from `chaos_plan.py`, `chaos_report.py` or the schema, not from this plan.
- [ ] **Step 10: Run** `uv run pytest tests/test_chaos_skill.py tests/test_itest_coupling.py tests/test_plugin_structure.py tests/test_env_declarations.py tests/test_codex_manifests.py -q`, then `uv run pytest -q`; expect PASS. Run the per-task gate.
- [ ] **Step 11: Commit** `feat(test-integration): chaos-plan skill and derived artifacts (#51)`.

### Task 9: Final verification

**Files:** none created. Fixes found here are committed as `fix(test-integration): ... (#51)`.

- [ ] **Step 1: Run the five CI checks** from the repo root and keep each tail for the report:

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run scripts/gen_codex_manifests.py --check
REPO="$PWD" bash scripts/verify-marketplace.sh
```

Expected: all five exit 0.
- [ ] **Step 2: No version moved.** `git diff main -- '*/.claude-plugin/plugin.json' .claude-plugin/marketplace.json | rg '"version"'` prints nothing, and `rg -n '"contract_version"' test-integration/references/contracts/examples/chaos-plan.example.json` shows `1.0.0`.
- [ ] **Step 3: Boundary.** `rg -n "discover/|sys.path" test-integration/scripts` prints nothing, and `rg -n "CLAUDE_PLUGIN_ROOT" test-integration/skills/chaos-plan/SKILL.md` shows only paths under `scripts/` and `references/`.
- [ ] **Step 4: Nothing written into a repository.** Run the SKILL.md commands by hand against the three published examples with `--out` under the scratchpad; `git status --short` shows no untracked file outside the files this plan lists.
- [ ] **Step 5: Run `graphify update .`** when `graphify-out/` exists in the repo (it is git-ignored; no commit).
- [ ] **Step 6: Report and stop.** State the branch, the commits, the five results, and the Design Changes still awaiting Eric's approval. Do not merge, push or open a pull request.

## Self-review record

- **Spec coverage.** Placement, contract, example, own renderer: Tasks 1, 6, 7. Run protocol, all six steps: Task 5 (copy and test), enforced by rule `protocol` in Task 6. Scenario fields: Task 1 schema, Task 5 generation. Which scenarios, proposed modes: Tasks 5 and 6. Priority, with and without exposure: Task 5. Environment profile: Tasks 4, 5 and 8. Report with banner: Task 7. Input plumbing by file or by name: Task 8. Targets without evidence: Task 5, rule `targets`. Pass criterion and result record: Tasks 1, 5 and 6. Injection methods and flags: Tasks 2, 5 and 6. Constraints (read-only, no secrets, derived artifacts, no version bumps): Global Constraints, Tasks 4, 8 and 9.
- **Not built, by the spec's non-goals:** executing scenarios, production detection, combined faults, rendering result files beyond showing a filled `result` in the report.
- **Type consistency.** `build_plan`, `check_plan(plan, table)`, `render_plan(plan, title)`, `methods_for(table, mode)`, `read_json_object(path, label)`, `destination(out, suffixes=, target=, inputs=)` and `write_text_exclusive(path, text, force=)` are used with these signatures in every task that names them.

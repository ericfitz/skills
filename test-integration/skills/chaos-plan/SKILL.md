---
name: chaos-plan
description: "Plan chaos tests for a system's run-time dependencies: one scenario per dependency and failure mode, with targets, injection methods, expected signals, pass criteria, journey-based priority and an embedded run protocol. Read-only: it generates a plan and runs nothing. Use when failure testing needs to be planned from the resilience and synthesis contracts, optionally ordered by the exposure contract. Emits the test-integration:chaos-plan contract and an HTML report."
argument-hint: "[path] [--ref <branch>] [--run <id>] [--resilience <resilience.json>] [--synthesis <synthesis.json>] [--exposure <exposure.json>] [--profile <profile.json>] [--accept-proposed <mode>[,<mode>...]] [--out <chaos-plan.json>]"
---

# chaos-plan

Turn the `resilience` and `synthesis` contracts (and, optionally, the `exposure` contract) into a
chaos test plan: for every dependency and failure mode, what to break, how, what an operator should
see, and in what order to test. **This skill generates a plan and executes nothing.** No fault is
started, no environment is contacted, and nothing is written inside the repository. The run
protocol embedded in the plan is what a later, separate executing agent follows.

Contract: `${CLAUDE_PLUGIN_ROOT}/references/contracts/chaos-plan.schema.json`
Example: `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/chaos-plan.example.json`
Injection methods: `${CLAUDE_PLUGIN_ROOT}/references/injection-methods.json`
Scripts: `${CLAUDE_PLUGIN_ROOT}/scripts/chaos_plan.py`, `${CLAUDE_PLUGIN_ROOT}/scripts/chaos_report.py`

Run each script as `uv run --script <path> ...`; where `uv` is unavailable, `python3 <path> ...` runs the same file.
Any failure prints one `{"error": ...}` JSON object on stderr and exits 2: fix the cause it names and re-run that step.
`check` exits 1 with one error per line on stdout; exit 0 means the plan is valid.

## Usage

    /test-integration:chaos-plan [path] [--ref <branch>] [--run <id>] [--resilience <resilience.json>] [--synthesis <synthesis.json>] [--exposure <exposure.json>] [--profile <profile.json>] [--accept-proposed <mode>[,<mode>...]] [--out <chaos-plan.json>]

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory` and `scan_root` it prints;
otherwise run `runfiles.py open [path] [--ref <branch>] --skill test-integration:chaos-plan` and use the same.
`<work_dir>` below is that `directory`. `--ref` belongs to `open`, and a joined run keeps the ref it was opened with;
the scripts do not take it.
`--exposure` is the exposure contract `exposure.json`, not `synthesis.exposure.json`.
Define two names used below: `<plan_path>` is the `--out` value when given, else `<work_dir>/chaos-plan.json`;
`<plan_dir>` is the directory of `<plan_path>`. `<profile_file>` is the profile that step 4 ends with:
`<work_dir>/profile.json` when step 4 wrote one (a new profile, or the `--profile` file merged with the answers
collected), else the `--profile` value when given.

## Procedure

1. **Preflight.** When `--resilience` and `--synthesis` are not both given, check that `discover:synthesize`
   and `discover:resilience` are available skills. If either is missing, stop and tell the user:

   > This skill needs the `discover` plugin, which is not installed. Install it from the `estack`
   > marketplace and run `/test-integration:chaos-plan` again.

   Consume other plugins' output by contract file or by name. Never reach into another plugin's directory
   and never run another plugin's scripts.

2. **Work dir and inputs.** `<work_dir>` is the run's `directory`, which Usage fixed and which you report to the user.
   Nothing is ever written inside the repository.

   Then the inputs: use the files given, else those of the run. A missing synthesis file is looked for in the
   run as its sealed `synthesis.json`, the path `runfiles.py path [path] --run <run_id> synthesis.json` prints (that is
   what `<synthesis.json>` means below). The pair is checked by digest, not by location: `resilience.json`
   records the SHA-256 of the synthesis file it analyzed (`inputs.synthesis_sha256`), and step 5's `generate` exits 2
   when the synthesis file is not that file, the one found in the run included, or when the resilience
   file records no digest. Use the synthesis file `discover:resilience` analyzed, or invoke `discover:resilience` again
   with `--run <run_id>`, the target and `--synthesis <synthesis.json>`; never edit the digest.

   When `--resilience` was given and no synthesis file is given or found in the run, do not invoke `discover:synthesize`
   and use the fresh file: it can never match the recorded digest. Stop and ask the user for the synthesis.json that
   `discover:resilience` analyzed. Only if the user agrees, invoke `discover:synthesize` by name (with `--run <run_id>`
   and the same target, asking it for its schema path), take the path it reports as the synthesis file, then invoke
   `discover:resilience` again by name with `--run <run_id>`, the target and `--synthesis <synthesis.json>` and use both
   new files. If the user declines, stop without generating a plan and say why: the resilience file's synthesis file is
   not available.

   When no `--resilience` was given, first get the synthesis file: use the one given with `--synthesis`; when none was
   given, invoke `discover:synthesize` by name with `--run <run_id>` and the same target and ask it for its schema path:
   it seals its contract as `synthesis.json` in the run and replies with the run id, that path and a summary, so take
   the path it reports as the synthesis file and never rewrite the contract from the reply. Then invoke
   `discover:resilience` by name, asking it for its schema path, with `--run <run_id>`, the target and `--synthesis
   <synthesis.json>` and take the `resilience.json` path it reports. The plan and report still go to `<work_dir>`.

3. **Exposure.** `--exposure` is the exposure contract `exposure.json`, not `synthesis.exposure.json`. Use the file
   given. When none is given, ask the user once whether to run `discover:exposure` (by name with `--run <run_id>`,
   asking it for its schema path; it needs `graphify`) or to continue without journey ordering. If the user says to run
   it, first check that `discover:exposure` is an available skill; if it is not, omit `--exposure` and say journey
   ordering is unavailable. When it runs, hand it `--run <run_id>`: it reads that run's sealed `synthesis.json`,
   so that it does not run `discover:synthesize` again, then take the `exposure.json` path it reports and pass that
   file as `--exposure`. Without an exposure file,
   omit `--exposure` and say in the summary that scenarios are ordered by status alone.

4. **Environment profile.** When the user gave `--profile <file>`, start from that file, still ask
   the questions the file leaves empty, and, if any answer is added, write a new `<work_dir>/profile.json`
   holding the file's contents plus the answers (never change the user's file); `<profile_file>` is then that
   new file, and the user's original is not passed to the generator. With no answer added, `<profile_file>` is
   the user's file. A profile never replaces the
   user's explicit statement that this is a test environment, which the executing agent still obtains.
   Without `--profile`, ask the user (the dev owner) for: a name for the environment, the cloud, how it is
   addressed (for example account alias, region, cluster or context, namespace), and the resources that must
   not be touched. Write `<work_dir>/profile.json` with exactly these keys, omitting what the user did not
   state:
   - `name` (string)
   - `cloud` (string)
   - `addressing` (list of `{"name": ..., "value": ...}`)
   - `do_not_touch` (list of `{"resource": ..., "reason": ...}`; `reason` may be null)

   Do not guess: never fill a field from the repository, and never write a secret value; write only the name
   of the secret that holds it. With no file and no answers, omit `--profile`; the executing agent asks at run
   time.

5. **Generate.** Include `--exposure` only when step 3 produced an exposure file and `--profile` only when step 4
   produced `<profile_file>`. Run:

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/chaos_plan.py generate --resilience <resilience.json> --synthesis <synthesis.json> [--exposure <exposure.json>] [--profile <profile_file>] --out <plan_path>

   It prints one JSON summary line (`plan`, `scenarios`, `by_status`, `journey_ordering`, `skipped_proposed`,
   `unresolved_targets`, `no_injection_method`). An existing output is refused (exit 2, naming `--force`):
   confirm with the user that it may be replaced, because it can hold results an agent filled in, then add
   `--force`.

6. **Proposed modes.** Show the summary's `skipped_proposed` to the user. Only for mode names the user
   explicitly accepts, re-run step 5 with `--accept-proposed <mode>[,<mode>...] --force` added, so the plan is
   replaced:

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/chaos_plan.py generate --resilience <resilience.json> --synthesis <synthesis.json> [--exposure <exposure.json>] [--profile <profile_file>] --out <plan_path> --accept-proposed <mode>[,<mode>...] --force

   Never accept one on the user's behalf. An accepted proposed mode has no injection method in the table and its
   scenario says so. With nothing accepted, skip this step.

7. **Check.** Run:

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/chaos_plan.py check <plan_path>

   It must exit 0. The generator already ran these checks. Never edit the plan by hand to make it pass:
   fix the inputs and re-run step 5 with `--force`.

8. **Report.** Run (add `--force` after a re-run, or to refresh the report after results were filled in):

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/chaos_report.py <plan_path> --out <plan_dir>/chaos-plan.html

9. **Emit** the contract (the contents of `chaos-plan.json`) and a short summary: scenario counts by status,
   whether journey ordering was available, skipped proposed modes, limited scenarios, scenarios with no
   injection method, unresolved targets, categories with no scenarios because discovery failed or did not run
   (read `coverage.categories[*].status` in the plan: `failed` and `not-run` are reported as such, never as
   nothing to test), whether a profile was supplied, and both paths. Limited scenarios are the
   `by_status.not_assessable` count in the generator's summary line (step 5), not a field of the plan.

10. **Run report.** Optional. When `report:project` is an available skill, invoke it by name, handing it
    `--run <run_id>`, `<plan_path>` with
    `${CLAUDE_PLUGIN_ROOT}/references/contracts/chaos-plan.schema.json`, and the resilience, synthesis and
    exposure files this run used, each with the schema path its discover skill reported in this session, or
    without one when none was reported. Report the saved report path. When `report:project` is not an
    available skill, say:
    "The run report was skipped: the `report` plugin is not installed." and end as this skill does without it.

## What the plan says

The checker enforces the structural rules among these (identity, status, basis, ordering, targets, injection methods and
result consistency); the meaning of `fail` and of the exposure statuses is guidance for the executing agent, not a
checked rule. A plan that breaks a checked rule exits 1. The checker also compares each scenario's rationale, pass
criterion description and verify steps with the generator's text, and requires a limitation assumption for every
`failed` or `not-run` category, so edit a plan only to fill `restore_state` and `result`.

- One scenario per dependency and failure mode; its id is `<dependency-id>/<mode>`, and it carries the one finding it
  was generated from in `finding`, whose status is the scenario's status.
- `covered` scenarios have `basis: target`: the handling exists today, so every expected signal must be observed.
- `partial`, `gap` and `not_assessable` scenarios have `basis: current`: record what is observed; signals whose `source`
  is `remediation` are target state, and the scenario is run again after remediation.
- Scenarios are ordered by journey criticality, then by status (`gap` first, `covered` last), then by whether a
  `reachable` link exists at that criticality (proven first), then id. A journey with no link for a dependency, a
  `not_reached` link and an `unresolved` link all count as possibly exposed and never lower a scenario's criticality,
  but none counts as proven, so at equal criticality and status a scenario with a `reachable` link ranks before one with
  only possible links; a dependency outside the exposure analysis counts as possibly exposed to every journey and is
  never proven.
- A target has `file:line` evidence, or `unresolved: true` with a reason and null evidence; every unresolved target is
  named in `assumptions[]`.
- Each injection method has a `reversible` flag; `false` means the action cannot be undone and needs the user's explicit
  confirmation.
- `result.outcome` is `pass` when every expected signal was observed, `not_observed` when at least one was not seen, and
  `fail` when behavior contradicted an expected signal.

A plan generated before the `journey_baseline`, `restore_state` and `finding` fields were added fails `check` (exit 1,
naming `journey_baseline`, `restore_state` and `finding`) and is refused by the report (exit 2), because
`contract_version` is unchanged and nothing in a file tells an old plan from a new one. Regenerate it with
`generate ... --force`; a plan that already holds results cannot be regenerated without losing them, so keep it as a
record.

Exposure statuses: `reachable` means a path from the journey to the dependency was found. `not_reached` is never proof
of absence and `unresolved` means an end of the pair (the journey's entry or the dependency) could not be found in the
code graph, so both mean possibly exposed, never safe. Where the exposure contract carries a `review`, `corroborated`
means the reviewer read the code and agrees there is no route, and `uncorroborated` means that was not confirmed (the
code may show a route the graph missed). The plan does not demote a scenario for either value.

## The run protocol

The plan embeds `run_protocol`, six steps for the agent that later executes it. This skill does not follow them; it
hands them on. The executing agent does not start any fault until step 1 is complete.

1. **Identify the environment** (`identify_environment`). Read the names and metadata of the environment it is connected
   to (account id and alias, region, cluster or context, database endpoints) and show them to the user beside
   `environment_profile`. Ask for every profile field that is null or empty. The executing agent does not start any
   fault until the user has explicitly stated that this is a test environment and has seen that identification. The plan
   does not detect production; the user's statement is the only check.
2. **Baseline** (`baseline`). Before each injection, observe normal behavior: run the scenario's exposed journeys and
   confirm that they succeed and that its expected signals are currently quiet. A scenario whose
   `journey_baseline.skipped` is true lists no exposed journeys: skip the journey run, as its note says, and confirm
   only that the signals are quiet. If a journey fails or a signal is not quiet, do not inject; tell the user. Then
   choose the injection method (for a scenario with `no_injection_method`, the method the user confirms under step 3)
   and fill in the scenario's `restore_state` (see "Filling the restore record"). Do not inject until `restore_state` is
   filled in.
3. **One fault at a time** (`one_fault_at_a_time`). Inject the fault of one scenario only, using one of its
   `injection_methods` and preferring one whose `reversible` is true. Never touch a resource in
   `environment_profile.do_not_touch`. A scenario with `no_injection_method` lists none and has no restore procedure:
   the executing agent proposes a method (including how it will be restored) and gets the user's explicit confirmation
   before injecting, or skips the scenario.
4. **Observe and judge** (`observe_and_judge`). While the fault is active, run the scenario's exposed journeys and
   compare what is observed with `expected_signals`. A scenario whose `journey_baseline.skipped` is true lists no
   exposed journeys: skip the journey run and judge by `expected_signals` alone. Judge by `pass_criterion.basis` as
   stated above. Fill in the scenario's `result`.
5. **Restore and verify** (`restore_and_verify`). Reverse the fault with the method's `restore` step, using what the
   scenario's `restore_state` records, follow `verify_steps` and confirm recovery before the next scenario. If recovery
   cannot be verified, stop and tell the user.
6. **Irreversible actions need confirmation** (`confirm_irreversible`). Before any action that looks irreversible
   (dropping a table, deleting objects from a bucket, deleting a resource), and before using any method whose
   `reversible` is false, get the user's explicit confirmation for that action.

Filling the restore record: `restore_state` is null in a generated plan. During step 2, before any injection, the
executing agent sets it to `{"method": ..., "return_to_baseline": ...}`. `method` is the injection method class chosen
(for a scenario with `no_injection_method`, the method the user confirmed); `return_to_baseline` is how to return to
this baseline after the fault: the value, definition or state the method changes, or where that is recorded. Both are
required and neither may be empty; when the scenario lists injection methods, `method` is one of their `class` values.
Never a credential or secret value. Each method's `restore` text restores from this record; if it was not recorded, the
executing agent stops and asks the user.

Filling a result: set the scenario's `result` to `{"outcome": ..., "observed_signals": [...]}` with one
`{"signal": <zero-based index into expected_signals>, "observed": <true or false>, "note": <string or null>}` entry per
expected signal. A result needs the restore record: fill in `restore_state` first. A scenario that was never injected
(skipped, a signal not quiet, the user declined) keeps `result` null. `pass` needs every signal observed and one entry
for each; `not_observed` needs at least one `observed: false`. The result is filled in place in `chaos-plan.json`
(`<plan_path>`). Then run `check` again; it must exit 0, and the report needs `--force` to be refreshed. Never write a
secret value into a note.

## Rules

- Read-only: this skill generates a plan and executes nothing against any environment.
- Record names and locations, never a secret value: a secret is referenced by its name only.
- A category whose discovery failed or did not run is reported as such, never as nothing to test.
- Consume other skills' output by contract file or by name: obtain the contracts from `discover:synthesize`,
  `discover:resilience` and `discover:exposure` by name; never by path.
- Never accept a proposed failure mode on the user's behalf, and never edit a generated plan to satisfy the checker.

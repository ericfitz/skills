# test-integration — chaos test plan generation

Design spec for [#51](https://github.com/ericfitz/skills/issues/51), layer 4 of
[#46](https://github.com/ericfitz/skills/issues/46).

Date: 2026-11-30

Decisions labeled **(Eric)** were made by the user in the brainstorm. Everything else
is the author's call and is open to correction.

## Problem

#50 says, for each dependency and failure mode, what instrumentation and handling
should exist. #54 says which journeys reach which dependencies. Nothing yet turns that
into a way to check, in a real environment, that the system behaves as the analysis
says. This layer generates that plan. Generating the plan is in scope; running it is
not.

## Consumers

- **A chaos agent directed by the project's dev owner (Eric).** In practice a Claude
  Code session with administrator access to a cloud test environment (for example the
  AWS CLI or boto3 with admin credentials, including database admin passwords). It
  injects failures and checks that behavior matches the expected signals from #50.
  The cloud need not be AWS.
- **Humans.** An HTML report built from the raw plan, to build confidence in the system
  **(Eric)**.

## Goals

- One scenario per dependency and failure mode, derived from real dependency edges and
  #50 findings, not from generic chaos templates.
- Scenarios ordered by journey criticality and by resilience gap status.
- Every scenario states what to break, what to observe, how to tell it passed, and how
  to restore.

## Non-goals and anti-goals

- Does not execute anything; does not run chaos experiments.
- Does not detect whether an environment is production or test. The agent trusts the
  user's assertion **(Eric)**.
- Does not discover environment facts from the repository; the dev owner supplies an
  environment profile.
- v1 does not combine faults; the format does not rule it out.
- Anti-goal: heavy safety machinery beyond what is listed below **(Eric)**.

## Inputs

| Input | Source | Used for |
|---|---|---|
| Findings, expected signals | `discover:resilience` output (#50) | scenarios, pass criteria, status |
| Journey links, `business_criticality` | `discover:exposure` output (#54), optional | exposed journeys, priority |
| Dependency graph and target evidence | `discover:synthesize` output | target names with `file:line` evidence |
| Environment profile | supplied by the dev owner per run | how the environment is addressed |

When #54 output is absent, scenarios are ordered by gap status alone and the plan says
journey ordering was unavailable. Contracts are consumed by their published schema or by
invoking the producing skill, never by path into another plugin.

## Approaches considered

**A. Tool-neutral scenarios.** Injection methods named as action classes; the agent
translates to its own commands. Correct across clouds, but the agent re-derives targets
and commands each time.

**B. Concrete command catalogs per platform.** Reproducible, but a catalog to build and
maintain per platform, and wrong for uncatalogued environments.

**C. Tool-neutral scenarios with evidence-cited targets and an environment profile.
Chosen (Eric).** A scenario names exactly what to break, with `file:line` evidence of
the target (hostname and port, secret name, service id), plus how to tell it worked.
The executor picks commands. The dev owner supplies how the environment is addressed.

## Design

**Placement (Eric).** New skill `test-integration:chaos-plan` in the
`test-integration` plugin, which already holds test-plan skills and already depends on
`discover` contracts. A contract `chaos-plan.schema.json` with a worked example, and its
own small HTML renderer inside `test-integration`: discover's `reportlib` is internal to
that plugin and has no published interface, so it is not reused. The `requirements.json`
and architecture documents are updated as for any new skill.

**Run protocol (embedded in every plan).** The plan carries these steps so the
executing agent follows them without the skill:

1. **Identify the environment.** Pull names and metadata of the target (account id and
   alias, region, cluster or context, database endpoints) and present them to the
   user. Require the user's explicit statement that this is a test environment. No
   production-versus-test detection **(Eric)**.
2. **Baseline.** Before each injection, observe normal behavior and confirm the
   expected signals are currently quiet **(Eric)**.
3. **One fault at a time.** Inject one scenario's fault.
4. **Observe and judge.** Compare observations to the scenario's expected signals while
   running the exposed journeys.
5. **Restore and verify.** Reverse the fault and confirm recovery before the next
   scenario **(Eric)**. If recovery cannot be verified, stop and tell the user.
6. **Irreversible actions need confirmation.** Before any action that looks
   irreversible (dropping a table, deleting objects from a bucket, deleting a
   resource), get the user's explicit confirmation **(Eric)**.

**Scenario.** Id; dependency id; failure mode (the #50 vocabulary); referenced finding
ids and their status; targets with `file:line` evidence; injection methods, each an
action class with a `reversible` flag (the plan prefers reversible methods, such as
blocking traffic, stopping a service, or revoking and reissuing a credential, and flags
any method that is not); exposed journeys (id, `business_criticality`, link status);
expected signals (from #50: kind `metric | alarm | log | behavior`, description, cited
conventions); pass criteria; restore and verify steps; priority rank and rationale.

**Which scenarios exist (author's call).** One per non-package dependency and mode from
#50's vocabulary. Purpose depends on finding status: `covered` means verify the existing
handling; `partial` or `gap` means the expected signals are target state, so the
scenario documents current behavior and is meant to be run again after remediation.
`not_assessable` findings produce scenarios flagged as limited. Findings with
`proposed: true` modes produce no scenarios unless the dev owner accepts them.

**Priority.** Journey `business_criticality` first, then status (`gap`, then `partial`,
then `covered`). Links #54 reports as `unresolved` or `not_reached` count as possibly
exposed, so they are never used to rank a scenario lower.

**Environment profile (supplied per run).** Cloud and how the environment is addressed,
and resources that must not be touched. Unspecified fields are asked for by the agent
at run time; nothing is guessed from the repository.

**Report.** HTML with the plan summary, scenarios in priority order with expandable
evidence, and a banner for assumptions and limits (missing journey ordering,
`not_assessable` scenarios).

## Builder-check resolutions (author's calls)

- **Input plumbing.** Like `discover:dependency-report`, the skill takes saved contract
  files (resilience, exposure, synthesis) or invokes the producing skills by name. The
  `resilience` and `exposure` schemas do not exist yet; implementation starts after both
  contracts land, and until then the sibling specs' prose is the reference.
- **Scenario unit.** One scenario per (dependency, failure mode), id
  `<dependency-id>/<mode>`, referencing every finding for that pair. Status rolls up as
  worst wins (`gap`, then `partial`, then `not_assessable`, then `covered`).
- **Which scenarios.** Generated from #50 findings only, which already cover every
  applicable mode of every run-lifecycle, non-package dependency; build- or test-only
  dependencies get none.
- **Targets without evidence.** A target with no `file:line` (for example an environment
  variable with no default) is emitted with `unresolved: true` and a reason, noted in
  `assumptions[]`, and the scenario is kept. Evidence may be null only on an unresolved
  target.
- **Pass criteria.** Each scenario has one criterion with `basis: target | current`.
  `covered` findings use `target`; `partial` and `gap` use `current` (record observed
  behavior, re-run after remediation). The contract includes a minimal result record per
  scenario (outcome `pass | fail | not_observed`, observed signals) for the agent to fill
  in; rendering result files is out of scope for v1.
- **Injection methods.** The mapping from mode to method classes is the builder's. A
  mode with no injectable method keeps its scenario, flagged `no_injection_method`. A
  scenario whose methods are all irreversible is kept and flagged, and run protocol
  step 6 applies.
- **Proposed modes.** Accepted at generation time with `--accept-proposed <mode ids>`.

## Constraints

- The skill that generates the plan is read-only and records no secret values;
  database and cloud credentials are never in the plan, only the names of the secrets
  they live in.
- Factual claims carry `file:line`; inferred but unconfirmed claims go in
  `assumptions[]`.
- Derived artifacts follow CLAUDE.md: `requirements.json`, the skills list in
  `verify-marketplace.sh`, Codex manifests, README section, `docs/ARCHITECTURE.md`
  node and catalog row.
- No version bumps without the user declaring the feature productionized.

## Left to the builder

The set of injection-method classes and their mapping to each failure mode (delay for
`high_latency`, bandwidth or rate throttling for `low_throughput`); the exact
schema; how pass criteria are phrased for each signal kind; the environment-profile
format; report layout; fixtures.

## Dependencies

Depends on #50 and #54 (optional) for inputs; their contracts must exist before the
plan can be written, though design of this layer does not wait for them.

## Amendments (controller-accepted during planning; approved by Eric 2026-12-01)

These deviate from the text above and were accepted by the controller under autonomous mode. See `docs/superpowers/plans/2026-12-01-chaos-test-plan.md` ("Design changes and resolved gaps").

- **Signals for `covered` findings.** `discover:resilience` carries `expected_signal` only under `remediation[]`, which is empty for `covered` findings. A scenario's expected signals are therefore derived from the finding's `handling[]` (source `handling`) plus any remediation signals (source `remediation`).
- **Ordering when criticality ties.** With the literal rule every scenario can tie at the top criticality, because unproven links count as exposed, journeys with no link for a dependency count as possibly exposed to it, and dependencies with no links count as possibly exposed to every journey. The sort key is (criticality, null last; status, in the order `gap`, `partial`, `not_assessable`, `covered`; proven; id), where a scenario is proven when at least one of its exposed journeys at its top criticality has link status `reachable`. This supersedes the first tie-break choice (proven before status), which ranked covered service scenarios above gap network scenarios of equal criticality, the opposite of what chaos priority needs; the new key stays closest to the spec's rule (criticality, then status) and uses proof only to break ties after status. Alternatives not taken: inherit links through `related_ids`; criticality-only ordering.
- **`not_assessable` priority.** It sits between `partial` and `covered`; its pass-criterion basis is `current` and the scenario is flagged limited.
- **Restore text.** Restore steps live on each injection method; the scenario carries `verify_steps`. A restore text that depends on prior state says to record the original value, definition or state immediately before injecting and to restore from that record, and to stop and ask the user if it was not recorded; the six-step run protocol is unchanged (superseded by the owner rulings of 2026-12-01 at the end of this section). A scenario with no injection method has no restore procedure: the executing agent proposes a method and gets the user's explicit confirmation before injecting.
- **Irreversible credential revocation.** `revoke_and_reissue_credential` is irreversible (`reversible: false`): not every issuer can reissue a credential, so the original may not come back, and the executing agent must get the user's explicit confirmation before using it. The spec's example of revoking and reissuing as a reversible method no longer holds. A reversible class `supply_invalid_credential` (substitute an invalid credential in the dependent component's configuration, then restore the original value without printing or recording it) was added for `authentication_failed`, so the mode keeps a reversible method. `invalidate_credential` was removed as a duplicate of `supply_invalid_credential` (Eric's decision, 2026-12-01, issue #135).
- **Partial exposure links.** A journey with no link for a dependency counts as possibly exposed to it, so a scenario's criticality is the highest criticality among all journeys whenever the exposure contract has journeys; input with incomplete (journey, dependency) pairs is accepted, not rejected.
- **Not-applicable categories.** A finding in a category whose coverage state is `not-applicable` makes the resilience contract inconsistent; the generator rejects it with a named input error.
- **Consumption.** Scripts consume the saved resilience and exposure contract files (never another plugin's directory); `--exposure` takes the exposure contract, not `synthesis.exposure.json`.

**Owner rulings (Eric, 2026-12-01, issue #135).** These change the contract shape; no version is bumped.

- Eric's decision: step 3 of the run protocol uses the propose-and-confirm wording for a scenario with no injection method (propose a method, including how it will be restored, and get the user's explicit confirmation before injecting, or skip the scenario).
- Eric's decision: a scenario with no exposed journeys skips the journey run at baseline and under the fault, and the plan says so per scenario in `journey_baseline` (`skipped`, `note`).
- Eric's decision: each scenario carries `restore_state` (null when generated), filled by the executing agent at the baseline step before any injection, with the injection method chosen and how to return to baseline; the quiet-signal check at baseline stays (rulings 2 and 5).
- Eric's decision: `invalidate_credential` is dropped in favor of `supply_invalid_credential` (ruling 6).
- Eric's decision: a scenario's `findings` array is replaced by one `finding` object (`id`, `status`, `confidence`) and `rollup` is deleted. This supersedes "referencing every finding for that pair. Status rolls up as worst wins" under "Scenario unit" above (ruling 7).

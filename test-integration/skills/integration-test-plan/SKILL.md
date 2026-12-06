---
name: integration-test-plan
description: Design an integration test suite for a project — discovering its stack, its documented requirements, deployment shape, customer journeys, test conventions, existing-test quality, and state affordances, then synthesizing a prioritized scenario plan. Use when asked to design, plan, or scope integration tests, or to find gaps in an existing integration suite. Requires the discover plugin.
argument-hint: "[path] [--run <id>]"
---

# integration-test-plan

Design integration tests for a project: discover, confirm the journeys and requirements
with the user, then synthesize a plan.

Doctrine: `${CLAUDE_PLUGIN_ROOT}/references/test-design.md`
Handoff contract: `${CLAUDE_PLUGIN_ROOT}/references/contracts/scenario.schema.json`
Worked example: `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/scenario.example.json`

## Usage

    /test-integration:integration-test-plan [path] [--run <id>]

## Phase 0 — Preflight

Check your available skills for `discover:stack`, `discover:docs`, `discover:topology`,
`discover:personas`, and `discover:journeys`. If any is missing, stop and tell the user:

> This skill needs the `discover` plugin, which is not installed. Install it from the
> `estack` marketplace and run `/test-integration:integration-test-plan` again.

Do not attempt to reach `discover`'s files by path, and do not proceed with partial
discovery. Failing here costs nothing; failing three subagents deep wastes the run.

Then ask the user one question, and accept "none":

> Are there requirements documents, PRDs, specifications, or wiki pages for this project
> that do not live in the repository? Paste links or paths, or say none.

Ask it here rather than later, because the phases after it run unattended: the
documentation phase's batch readers and the Phase 3 subagents cannot ask anything.

## Phase 1 — Stack gate

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory`
and `scan_root` it prints; otherwise run
`runfiles.py open [path] --skill test-integration:integration-test-plan` and use the same.
The run's files live outside the repository. The run is the run of this
phase and of every discovery phase below.

Invoke `discover:stack` for the target path, and ask it for its schema path. Hand it
`--run <run_id>`: it seals its contract as `stack.json` in the run; the path
`runfiles.py path [path] --run <run_id> stack.json` prints is what the Run report step
hands on. Every other phase depends on knowing the ecosystem, and its contract
carries the repo inventory that all later phases use.

If its `confidence` is `low`, say so before continuing — everything downstream inherits
that uncertainty.

## Phase 2 — Documentation gate

Invoke `discover:docs` here, in the main session, handing it the `stack` contract, `--run
<run_id>`, the target and any external pointers the user gave in Phase 0, and ask it for its
schema path. It runs in the main session because it dispatches its own batch readers, which
a subagent cannot do. It returns the path of the saved `docs` contract and a summary rather
than the contract itself.

This is a gate rather than a parallel peer because all five phases below read from it,
and one shared reading of the documentary record beats five private ones. It is the
slowest step in discovery; say so if the corpus is large rather than going quiet.

When it returns, surface two things immediately:

- `unavailable_sources[]` — named documents it could not reach, each with a remedy. Ask
  whether to proceed without them or stop so the user can supply them. **Do not try to
  reach them another way.**
- how many documents it read out of how many it found, straight from its summary.

## Phase 3 — Parallel discovery

**No-subagent fallback:** If your harness cannot dispatch subagents (no Task
tool), run the five phase discoveries yourself, sequentially, following the
same instructions and saving the same files in the run dir.

Dispatch five subagents concurrently, one per phase, each handed the `stack` contract,
the path of the saved `docs` contract, and `--run <run_id>`:

| Subagent | Invokes | Saved in the run dir |
|---|---|---|
| topology | `discover:topology` | `topology.json` |
| journeys | invokes `discover:personas`, then `discover:journeys`, both with `--run <run_id>` | `personas.json` and `journeys.json` |
| conventions | `test-integration:conventions` | `conventions.json` |
| critique | `test-integration:critique` | `critique.json` |
| state | `test-integration:state` | `state.json` |

Instruct each to invoke its skill **by name**, with `--run <run_id>` and the target, and to
ask each discover skill it invokes for its schema path. Each skill saves its contract in the
run under the file name in the table, and the subagent replies with the run id, each saved
file's path and a short summary (the journeys subagent saves two files), never the contract
text: the contracts are too large to pass through a conversation. The reply also carries the
schema path each discover skill reported, and the main session keeps it for the Run report
step. Phase 5 reads the saved `personas.json` and `journeys.json`, and Phase 6 reads the
saved `topology.json`, `conventions.json`, `critique.json` and `state.json`: every one of
these six from the path `runfiles.py path [path] --run <run_id> personas.json` prints for
that file, and likewise `journeys.json` and the four Phase 6 files by their own names,
with the file tools, in the main session. If `personas.json` or `journeys.json` is
absent, name the missing file and re-run the journeys discovery, with `--run <run_id>`,
before going on: never rebuild a contract from a subagent's summary.

If `conventions` and `critique` disagree about which tests are integration tests,
report the disagreement in the plan. Do not silently pick a side.

## Phase 4 — Gate prep

Before asking the user anything, map each requirement in the saved `docs` contract onto the
kept journey candidates it plausibly belongs to. A requirement that maps to none is
**cross-cutting** — "every response carries a request id", "all writes are audited",
"tenant data never crosses tenants". These are real integration-tier concerns that no
single journey owns, and they would otherwise vanish.

This mapping happens here, not inside `discover:docs`, because cross-cutting-ness is a
judgment about the journey set, which does not exist when that phase runs.

## Phase 5 — Human gate

**Subagents cannot ask the user anything, so this gate runs here, in the main
conversation.** Present five things, tightest first, as short default-approve lists —
not five separate interrogations:

1. **Personas**, human and automation, with evidence. Approve, edit, remove, add.
   Removing a persona means reassigning or removing its journeys. A persona added here
   carries `"evidence": []` and `"user_supplied": true`.
2. **Kept journeys grouped by cluster**, with evidence and dependency edges, followed by the
   **trimmed journeys** with their reasons and an offer to restore any of them. Approve,
   edit, remove, add, restore. A restored journey is written with `status: "kept"` and no
   `trim_reason` (remove the field or set it to null). Confirm the `depends_on` edges
   explicitly: users usually know the prerequisite relationships faster than they can be
   inferred, and those edges drive precondition design. A journey added here carries
   `"evidence": []` and `"user_supplied": true`.
3. **Unmapped requirements** from Phase 4, ordered by `modality` (must first) then
   `authority`. Approve, drop, or attach to a journey.
4. **Unavailable sources**, if the user chose to continue past them — restated once so
   the gap is a decision rather than an oversight.
5. **Deferred documents** — offer to pull one in if journey coverage looks thin.

Do not proceed until the user has responded.

**Self-check before writing.** Verify the confirmed set, and fix any violation with the
user before writing:

- every journey names a confirmed persona, sits in exactly one cluster, and depends only
  on confirmed journeys;
- remove every left-trimmed journey id from `clusters[].journey_ids`, then drop any
  cluster that is left empty;
- when a persona was removed, drop its id from every `assumptions[].persona_ids`;
- a persona with empty `evidence` needs `user_supplied` or an assumption naming it
  (`"user_supplied": true`);
- `clusters` must be present whenever `personas` is, and every journey in the block has
  `status: "kept"`.

**Persist the confirmed journeys and personas.** Once the user has confirmed the set,
write the document from the main conversation (not a subagent). Claim the draft with
`runfiles.py draft [path] --run <run_id> journeys.md`, which prints its path, and write
the document there. Seal it with
`runfiles.py seal [path] --run <run_id> journeys.md`, then publish it with
`runfiles.py publish [path] --run <run_id> journeys.md`, which copies it to
`docs/journeys.md` in the target repo. When `docs/journeys.md` already exists and the new
document differs from it by more than the run id, summarize what would change and ask
before publishing; publishing replaces the file (an older file is upgraded by that
overwrite, never edited in place), and leaves it alone when only the run id differs. The
document contains:

- a generation header: date, repo, the commit sha discovery ran against, and `Run <run_id>`;
- a "Personas" section: one entry per confirmed persona with its kind, description and
  use cases — personas added at the gate without code evidence are marked
  "(user-supplied)";
- one section per cluster holding its confirmed journeys: name, persona, actor,
  narrative (intention and observable outcome), rank, `depends_on` edges, and evidence
  anchors — journeys the user added at the gate without code evidence are marked
  "(user-supplied)";
- a "Trimmed journeys" section listing each journey left trimmed (id, name, reason);
- the only fenced ```json block in the file, at the end, in the `discover:journeys`
  contract shape with user edits applied. It holds the confirmed journeys (all
  `status: "kept"`), `clusters`, and the confirmed personas contract under `personas`.
  Journeys left trimmed are in the "Trimmed journeys" section and are not in the block.
  A persona or journey added at the gate carries `"evidence": []` and
  `"user_supplied": true`.

This doc is the durable output of the gate — downstream consumers (workflow-spec
generation, wiki tooling) read it from this well-known path rather than re-running
discovery.

## Phase 6 — Synthesis

Before step 1, read `topology.json` (the path `runfiles.py path [path] --run <run_id>
topology.json` prints), `conventions.json`, `critique.json` and `state.json` (the paths
`runfiles.py path [path] --run <run_id> conventions.json` prints, and likewise for the
other two) with the file tools, in the main session. If one of the four is absent, name
the missing file and re-run that Phase 3 discovery, with `--run <run_id>`, before going
on: never rebuild a contract from a subagent's summary, and never start step 1 without
all four. `standup_notes` is in the topology contract, `integration_separation`
in the conventions contract, the state affordances in the state contract, and the verdicts
the gap map uses in the critique contract.

Work through these nine steps in order, presenting each and checking before moving on.

1. **Boundary selection.** Combine `standup_notes`, `integration_separation`, and the
   state affordances into one chosen boundary. State it explicitly with its rationale,
   and name what is real and what is stubbed. This is the most important sentence in
   the plan; write it down rather than assuming it.
2. **Scenario expansion.** Expand each kept, confirmed journey into one happy path plus the
   failure scenarios that qualify under the doctrine's tier rule. Attach the
   `requirement_ids` each scenario satisfies, and set `provenance` to `journey` or
   `both`. Documented acceptance criteria are a rich source of failure cases that
   code-mining alone will not reveal — but the tier rule still applies to them: a
   documented input-validation rule is still a unit test. Push everything disqualified
   down and say that you did.
2b. **Cross-cutting expansion.** Turn each *approved* unmapped requirement into a
   scenario with `provenance: requirement` and `journey_id: null`. Only approved ones;
   the gate is where scope was set.
3. **Precondition design.** Build the DAG from the confirmed `depends_on` edges, plus
   any `preconditions_stated` the requirements name. Resolve each edge to compose or
   inject against the doctrine's composition rules, and choose isolation and cleanup
   from the discovered teardown affordances.
4. **Assertion design.** For each scenario, what is observable at the chosen boundary,
   what to assert, which negative assertions matter, and which determinism controls are
   required. Use documented `acceptance_criteria` verbatim wherever they are observable
   at the boundary, turn `domain_invariants` into negative assertions, and name things
   using the `glossary` — a plan written in the project's own vocabulary reads as though
   someone who knows the domain wrote it.
5. **Gap map.** Two axes.
   - *Journey coverage*: confirmed journeys crossed with critique verdicts —
     covered, weak, missing, misleading.
   - *Requirements coverage*: each requirement — covered, weak, untested,
     contradicted, unobservable. `contradicted` means the code appears to do something
     else. `unobservable` means the requirement is real but cannot be checked at the
     chosen boundary; say so rather than dropping it, because it is a finding about the
     boundary.

   Record the map as `coverage_gaps[]`, one entry per journey or requirement:
   `{ id, axis: journey | requirement, verdict }`.

   Priority order: **contradicted > misleading > untested > missing > weak.**
   Contradicted leads because a normative document disagreeing with the code is either
   a live defect or a specification nobody maintained. Misleading still outranks
   absence: a test that passes while the journey is broken is worse than no test.
6. **Risks and assumptions.** Collect every `assumptions[]` entry from `topology` and
   `state`. Discovery was read-only, so none of them were proven. They ride into each
   scenario's `open_assumptions`, to be confirmed on the build phase's first run.

   Then record `doc_code_conflicts[]`, a top-level array of the scenario set, one entry
   per conflict that touches a scenario:

       { requirement_id, doc_claim, code_evidence, authority,
         verdict: likely_stale_doc | likely_code_defect | undetermined }

   State the conflict and both readings. **Do not adjudicate** — you did not run
   anything, and `authority` is what tells the reader how much the document's claim is
   worth. Only conflicts touching a scenario go here; this is not a documentation audit.
7. **Emission.** Produce the scenario set conforming to the handoff contract. The set
   carries `contract_version` `"1.1.0"`, `doc_code_conflicts[]` and `coverage_gaps[]`,
   and is always saved before the plan is printed: claim the draft with
   `runfiles.py draft [path] --run <run_id> scenarios.json`, write the set there with
   `run_id` set to the run's id, and seal it with
   `runfiles.py seal [path] --run <run_id> scenarios.json`. Print
   the whole plan as one markdown document, then ask whether to save it and where; that
   question covers only the markdown plan.
8. **Conflict disposition.** If `doc_code_conflicts[]` is non-empty, offer — never
   assume — one of:
   - **Create tracking issues**, one per conflict or one grouped issue, using a
     capability already available in this session: the `issues:create-issue` skill, an
     issue-tracking MCP, or `gh`. **No new issue-creation mechanism is built.** If none
     is available, say so and offer the next option instead.
   - **Save a findings document** at a path the user names, listing each conflict, its
     document anchor, its code evidence, and both readings.
   - **Neither** — the conflicts stay in the emitted plan and nowhere else.

   This exists so an inconsistency found in passing is not lost when the session ends.
9. **Run report.** Optional. When `report:project` is an available skill, invoke it by name,
   handing it `--run <run_id>` and these files, each with its producer's schema path:
   `stack.json` and `topology.json` (the paths `runfiles.py path [path] --run <run_id>
   stack.json` and `runfiles.py path [path] --run <run_id> topology.json` print),
   `docs.json`, `personas.json` and `journeys.json` (the paths
   `runfiles.py path [path] --run <run_id> docs.json` prints, and likewise for the other
   two), each with the schema path its discover skill reported in Phases 1 to 3 (a
   file whose schema path was not reported is handed without one);
   `scenarios.json` (the path `runfiles.py path [path] --run <run_id> scenarios.json`
   prints) with
   `${CLAUDE_PLUGIN_ROOT}/references/contracts/scenario.schema.json`; and the target
   run's sealed `journeys.md` (its path from `runfiles.py path [path] --run <run_id>
   journeys.md`) with the journeys schema path when Phase 5 sealed one. If `stack.json`,
   `docs.json` or `topology.json` is absent, name the missing file and re-run its phase
   (Phase 1, 2 or 3), with `--run <run_id>`, before invoking the report: never rebuild a
   contract from a summary. Report the saved report path. When `report:project` is not an
   available skill, say:
   "The run report was skipped: the `report` plugin is not installed." and end as this
   skill does without it.

## Rules

- Nothing in this workflow executes anything. No builds, no test runs, no containers.
- Never invoke `discover`'s inventory script by path. Inventory reaches this plugin only
  inside the `stack` contract.
- Never work around an unreachable document. Report it with its remedy and move on.
- Every scenario must carry `placement` and `runner_invocation`. A scenario the runner
  would not pick up is not finished.
- Every scenario must carry `provenance`, and `requirement_ids` for every requirement it
  covers. A reader asking "why does this test exist" should get an answer with a
  document anchor attached.
- If the user's confirmed journeys have no failure scenarios that qualify under the tier
  rule, say so — a short honest plan beats a padded one.

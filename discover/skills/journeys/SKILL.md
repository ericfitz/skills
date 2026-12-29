---
name: journeys
description: Identify the key workflows users actually perform with a system, mined from documentation evidence, routes, CLI commands, and UI entry points, ranked by business criticality with dependency edges between them. Use when profiling an unfamiliar project for test design, documentation, or product understanding. Emits the discover:journeys contract.
argument-hint: "[path] [--run <id>]"
---

# journeys

Mine a repository for the workflows its users actually perform, and emit the
`journeys` contract as **ranked candidates for a human to confirm**.

This phase proposes. It does not decide. The caller runs the confirmation gate.

Reference: `${CLAUDE_PLUGIN_ROOT}/references/journey-sources.md`
Contract: `${CLAUDE_PLUGIN_ROOT}/references/contracts/journeys.schema.json`
Example: `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/journeys.example.json`

When the invoking skill asks for this contract's schema, also reply with the absolute path of `${CLAUDE_PLUGIN_ROOT}/references/contracts/journeys.schema.json`.

## Usage

    /discover:journeys [path] [--run <id>]

In this file `runfiles.py` is short for `${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py`, where
`${CLAUDE_PLUGIN_ROOT}` is this plugin's install root (if it is not substituted, resolve it
from the directory holding this SKILL.md, two levels up).

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory`
and `scan_root` it prints; otherwise run `runfiles.py open [path] --skill discover:journeys` and use
the same. `<run_dir>` below is that `directory`; read the target at `scan_root`.

## Input

You are normally handed a `discover:stack` contract, a `discover:docs` contract and a
`discover:personas` contract; read each from the path
`runfiles.py path [path] --run <run_id> docs.json` prints (likewise for `stack.json` and
`personas.json`). The `docs` contract's `journey_evidence[]` is your
strongest source: it is what the project's own documentation says people do with the
system, already extracted with anchors. Its `glossary[]` gives you the project's
vocabulary; name candidates in it. The `personas` contract names who performs a journey,
and each persona's `use_cases[]` are candidate journeys.

**Standalone invocation:** if you were not handed them, invoke `discover:stack`, then
`discover:docs`, then `discover:personas`, each handed `--run <run_id>` and the target,
and use their output.

## Output location

Claim the draft with `runfiles.py draft [path] --run <run_id> journeys.json`, which prints
its path, and write the contract there with `run_id` set to the run's id. Then run
`validate.py journeys --run <run_id>`: it seals a valid draft as `journeys.<run_id>.json` in the
run dir and prints that path, and leaves an invalid one a draft. Reply with the run id, the
sealed path and the summary, not the JSON. Never write into the target repo yourself; storing
the contract writes only the run database. A run holds one `journeys.json`; a second pass needs
a new run.

## Procedure

1. **Draft.** Start from the `docs` contract's `journey_evidence[]` and each persona's
   `use_cases[]`, then work down the remaining priority order in
   `${CLAUDE_PLUGIN_ROOT}/references/journey-sources.md`. Record every source you used in `sources_read`,
   including `corpus_id` references from the `docs` contract. Do not re-read documents
   `discover:docs` already read. Each candidate needs an actor, an intention, and an
   observable outcome; apply the "What is not a journey" filter. Give every candidate a
   `persona_id` and an `actor` that is that persona's name. When a journey's actor
   matches no persona, add that persona to the personas you were handed (an inferred one
   also gets an `assumptions[]` entry) so every candidate still has a `persona_id`. To
   change the run's sealed `personas.json`, run `runfiles.py revise [path] --run <run_id>
   personas.json`, edit the draft it prints, and seal it with `validate.py personas --run
   <run_id>` before you validate the journeys. Never leave `persona_id` unset and never invent an id that is not in the
   personas.
2. **Evidence.** Attach `evidence` as `file:line` references to every candidate. A
   candidate with no evidence does not ship.
3. **Rank.** Rank by the criticality rubric, then assign `rank` as a dense ordering from
   1 over every candidate, kept and trimmed alike. Every qualifying journey is emitted;
   there is no cap.
4. **Dependencies.** Add `depends_on` edges per "Finding dependency edges". These matter
   downstream: consumers use them to order work and to establish prerequisite state.
5. **Cluster.** Group all candidates into `clusters` (each lists its members in
   `clusters[].journey_ids`) per the "Clustering" section of the reference. Every
   candidate is in exactly one cluster; each cluster carries its rationale and
   evidence.
6. **Review pass.** Re-read the draft list and mark candidates `trimmed` with a
   `trim_reason` (valid only on a trimmed journey) per the "Review pass" section of the
   reference. Trimming marks and never deletes. Everything else is `kept` (an absent
   `status` means `kept`).
7. **Coverage.** Estimate `surface_coverage` over the kept journeys: what fraction of
   the public entry points they touch. An honest low number is useful information.
8. **Validate.** Draft the contract as Output location says and validate it:

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py journeys --run <run_id>

   It reads the run's sealed `personas.json`. A journeys document may embed `personas`,
   but a run has one source of truth: embedded personas that differ from the sealed
   `personas.json` are refused (exit 2, naming the difference). Exit 0 means valid and sealed; use `python3` in place of `uv run --script`
   when `uv` is unavailable. Fix the draft and re-run until it exits 0.
9. **Summary.** Reply with a short prose summary: kept and trimmed counts, the clusters,
   and the candidates you were least certain about.

## Rules

- Prefer what the documentation says users do over what the code makes possible.
- Do not report anything about existing tests or test coverage. That is a consumer's
  concern, not this phase's.
- If the repository has no usable documentation, say so in the summary and rank
  purely from the public surface — and say that too.

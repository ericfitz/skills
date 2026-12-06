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

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory`
and `scan_root` it prints; otherwise run `runfiles.py open [path] --skill discover:journeys` and use
the same. `<run_dir>` below is that `directory`; read the target at `scan_root`.

## Input

You are normally handed a `discover:stack` contract, a `discover:docs` contract and a
`discover:personas` contract. The `docs` contract's `journey_evidence[]` is your
strongest source: it is what the project's own documentation says people do with the
system, already extracted with anchors. Its `glossary[]` gives you the project's
vocabulary; name candidates in it. The `personas` contract names who performs a journey,
and each persona's `use_cases[]` are candidate journeys.

**Standalone invocation:** if you were not handed them, invoke `discover:stack`, then
`discover:docs`, then `discover:personas`, each handed `--run <run_id>` and the target,
and use their output.

## Output location

Save the contract as `<run_dir>/journeys.json` and reply with the run id, the path and the
summary. Never write into the target repo. A second run replaces the file.

## Procedure

1. **Draft.** Start from the `docs` contract's `journey_evidence[]` and each persona's
   `use_cases[]`, then work down the remaining priority order in
   `references/journey-sources.md`. Record every source you used in `sources_read`,
   including `corpus_id` references from the `docs` contract. Do not re-read documents
   `discover:docs` already read. Each candidate needs an actor, an intention, and an
   observable outcome; apply the "What is not a journey" filter. Give every candidate a
   `persona_id` and an `actor` that is that persona's name. When a journey's actor
   matches no persona, add that persona to the personas you were handed (an inferred one
   also gets an `assumptions[]` entry) so every candidate still has a `persona_id`. Save
   the amended personas back to `<run_dir>/personas.json` (the file in this run) and
   re-validate it with `validate.py personas <personas.json>` before you validate the
   journeys. Never leave `persona_id` unset and never invent an id that is not in the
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
8. **Validate.** Save the contract and validate it:

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py journeys <file.json> --personas <personas.json>

   Exit 0 means valid; use `python3` in place of `uv run --script` when `uv` is
   unavailable. When the `personas` contract was handed to you as JSON rather than a
   path, save it to a scratch file outside the target repo first. Fix and re-run until
   it exits 0.
9. **Summary.** Reply with a short prose summary: kept and trimmed counts, the clusters,
   and the candidates you were least certain about.

## Rules

- Prefer what the documentation says users do over what the code makes possible.
- Do not report anything about existing tests or test coverage. That is a consumer's
  concern, not this phase's.
- If the repository has no usable documentation, say so in the summary and rank
  purely from the public surface — and say that too.

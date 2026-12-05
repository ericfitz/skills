---
name: personas
description: Identify the kinds of users a system has, human (end user, admin, operator, auditor) and automation (CI pipelines, service accounts, integrations, scheduled jobs, API clients, agents), each with its use cases and file:line evidence. Read-only. Use when profiling an unfamiliar project, before journey discovery or an access-control review. Emits the discover:personas contract.
---

# personas

Mine a repository for the kinds of users it has, human and automation, and emit the
`personas` contract as **candidates for a human to confirm**.

This phase proposes. It does not decide. The caller runs the confirmation gate.

Reference: `${CLAUDE_PLUGIN_ROOT}/references/persona-sources.md`
Contract: `${CLAUDE_PLUGIN_ROOT}/references/contracts/personas.schema.json`
Example: `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/personas.example.json`

When the invoking skill asks for this contract's schema, also reply with the absolute path of `${CLAUDE_PLUGIN_ROOT}/references/contracts/personas.schema.json`.

## Usage

    /discover:personas [path]

## Input

You are normally handed a `discover:stack` contract and a `discover:docs` contract.
The `docs` contract names actors in `requirements[].actors` and
`journey_evidence[].actor`, and its `glossary[]` holds the project's vocabulary.

**Standalone invocation:** if you were not handed them, invoke `discover:stack`, then
`discover:docs`, and use their output.

## Output location

Handed a run dir, save the contract as `<run_dir>/personas.json` and reply with the
path and the summary. Otherwise emit the contract as your reply (or save it to the
session scratchpad when it is large). Never write into the target repo.

## Procedure

1. Collect named actors from the `docs` contract: `requirements[].actors`,
   `journey_evidence[].actor`, and `glossary[]`.
2. Mine the code for human personas: role and permission definitions, authorization
   middleware and guards, route groups, UI areas, CLI commands.
3. Mine for automation personas, as a separate pass that may not be skipped: CI
   workflows, service accounts and workload identities, webhook and integration
   handlers, scheduled jobs, API client and SDK credentials (API keys,
   client-credential grants), agents and bots. Where to look is in
   `references/persona-sources.md`.
4. Merge names that mean one persona, name each in the project's own vocabulary, and
   assign ids `P1`, `P2`, and so on.
5. Attach `file:line` evidence and use cases to each persona. A persona inferred without
   direct evidence stays in `personas[]` with an `assumptions[]` entry naming it (list its
   id in `assumptions[].persona_ids`).
   Record every source you used in `sources_read`.
6. Save the contract and validate it:

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py personas <file.json>

   Exit 0 means valid; use `python3` in place of `uv run --script` when `uv` is
   unavailable. Fix and re-run until it exits 0. Then reply with the summary: counts by
   kind, and the personas you are least sure of.

## Rules

- Read-only: execute nothing and modify nothing in the target repo.
- Never record a credential value. Record only that a credential is referenced, its
  name, and where it is read.
- The output is for a human to confirm. The caller runs the confirmation gate.

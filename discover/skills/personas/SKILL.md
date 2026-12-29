---
name: personas
description: Identify the kinds of users a system has, human (end user, admin, operator, auditor) and automation (CI pipelines, service accounts, integrations, scheduled jobs, API clients, agents), each with its use cases and file:line evidence. Read-only. Use when profiling an unfamiliar project, before journey discovery or an access-control review. Emits the discover:personas contract.
argument-hint: "[path] [--run <id>]"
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

    /discover:personas [path] [--run <id>]

In this file `runfiles.py` is short for `${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py`, where
`${CLAUDE_PLUGIN_ROOT}` is this plugin's install root (if it is not substituted, resolve it
from the directory holding this SKILL.md, two levels up).

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory`
and `scan_root` it prints; otherwise run `runfiles.py open [path] --skill discover:personas` and use
the same. `<run_dir>` below is that `directory`; read the target at `scan_root`.

## Input

You are normally handed a `discover:stack` contract and a `discover:docs` contract; read
each from the path `runfiles.py path [path] --run <run_id> stack.json` prints (likewise
for `docs.json`).
The `docs` contract names actors in `requirements[].actors` and
`journey_evidence[].actor`, and its `glossary[]` holds the project's vocabulary.

**Standalone invocation:** if you were not handed them, invoke `discover:stack`, then
`discover:docs`, each handed `--run <run_id>` and the target, and use their output.

## Output location

Claim the draft with `runfiles.py draft [path] --run <run_id> personas.json`, which prints
its path, and write the contract there with `run_id` set to the run's id. Then run
`validate.py personas --run <run_id>`: it seals a valid draft as `personas.<run_id>.json` in the
run dir and prints that path, and leaves an invalid one a draft. Reply with the run id, the
sealed path and the summary, not the JSON. Never write into the target repo yourself; storing
the contract writes only the run database. A run holds one `personas.json`; a second pass needs
a new run.

## Procedure

1. Collect named actors from the `docs` contract: `requirements[].actors`,
   `journey_evidence[].actor`, and `glossary[]`.
2. Mine the code for human personas: role and permission definitions, authorization
   middleware and guards, route groups, UI areas, CLI commands.
3. Mine for automation personas, as a separate pass that may not be skipped: CI
   workflows, service accounts and workload identities, webhook and integration
   handlers, scheduled jobs, API client and SDK credentials (API keys,
   client-credential grants), agents and bots. Where to look is in
   `${CLAUDE_PLUGIN_ROOT}/references/persona-sources.md`.
4. Merge names that mean one persona, name each in the project's own vocabulary, and
   assign ids `P1`, `P2`, and so on.
5. Attach `file:line` evidence and use cases to each persona. A persona inferred without
   direct evidence stays in `personas[]` with an `assumptions[]` entry naming it (list its
   id in `assumptions[].persona_ids`).
   Record every source you used in `sources_read`.
6. Draft the contract as Output location says and validate it:

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py personas --run <run_id>

   Exit 0 means valid and sealed; use `python3` in place of `uv run --script` when `uv` is
   unavailable. Fix the draft and re-run until it exits 0. Then reply with the summary:
   counts by kind, and the personas you are least sure of.

## Rules

- Read-only: execute nothing and modify nothing in the target repo; saving the contract writes only the
  run's database under `.local/runs/` (at the git top level; the main checkout's in a linked
  worktree that has none).
- Never record a credential value. Record only that a credential is referenced, its
  name, and where it is read.
- The output is for a human to confirm. The caller runs the confirmation gate.
